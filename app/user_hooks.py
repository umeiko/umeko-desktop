"""User-configurable event hooks and their approval ledger.

The native command host validates and executes hook commands.  This module owns
the source policy, user approval state, and the small backend API consumed by
Settings and the Pi bridge.  Hook files are deliberately kept separate from
settings.json so a workspace can be copied without changing global settings.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .hook_sources import plugin_sources
from .pi_runtime import CREATE_NO_WINDOW
from .storage import protect

_WRITABLE = ("user", "workspace")
_MAX_FILE = 2 * 1024 * 1024


def _write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(text.encode("utf-8"))
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _read(path: Path):
    if not path.exists():
        return {"version": 1, "hooks": []}
    if not path.is_file() or path.stat().st_size > _MAX_FILE:
        raise ValueError("Expected a hook configuration file of at most 2 MiB")
    return json.loads(path.read_text(encoding="utf-8"))


class UserHooks:
    """Keep approvals outside model-editable configuration and settings."""

    def __init__(self, backend):
        self.backend = backend
        self._last_runs = {}
        self._approvals = {}
        self._ledger = backend.store.directory / "hook-approvals"
        if self._ledger.is_file():
            try:
                encrypted = self._ledger.read_text(encoding="utf-8")
                rows = json.loads(protect(encrypted, decrypt=True))
                self._approvals = {(source, Path(root), identifier): digest
                                   for source, root, identifier, digest in rows}
            except (OSError, TypeError, RuntimeError, ValueError):
                self._approvals = {}

    @property
    def has_approvals(self):
        return bool(self._approvals)

    @property
    def executable(self):
        bundle = getattr(sys, "_MEIPASS", None)
        root = Path(bundle) if bundle else Path(self.backend.root) / "build"
        return root / "command-host" / ("umeko-command-host.exe" if os.name == "nt" else "umeko-command-host")

    def _save(self):
        rows = [[source, str(root), identifier, digest]
                for (source, root, identifier), digest in self._approvals.items()]
        try:
            if rows:
                _write(self._ledger, protect(json.dumps(rows)))
            else:
                self._ledger.unlink(missing_ok=True)
        except (OSError, ValueError, RuntimeError):
            # A failed write must never enable an unpersisted approval or
            # prevent an emergency disable from reaching active sessions.
            self._approvals.clear()
            self._ledger.unlink(missing_ok=True)
            raise
        finally:
            self.backend._refresh_user_hooks()

    def _paths(self, root):
        return {"user": self.backend.store.directory / "hooks.json",
                "workspace": root / ".umeko" / "hooks.json", **dict(plugin_sources(self.backend, root))}

    def _inspect(self, source, path, root, config=None):
        if config is None and not path.exists():
            return []
        request = {"action": "inspect", "source": source, "path": str(path), "workspace": str(root)}
        if config is not None:
            request["config"] = config
        try:
            response = subprocess.run([str(self.executable), "--hooks"], input=json.dumps(request),
                                      text=True, encoding="utf-8", capture_output=True, timeout=5,
                                      check=True, creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("Hook command host unavailable: " + str(error)) from error
        result = json.loads(response.stdout)
        if "error" in result:
            raise ValueError(result["error"])
        return result["hooks"]

    def inspect(self, workspace, *, widget=None):
        root = Path(workspace).resolve()
        view = {"hooks": [], "files": []}
        for source, path in self._paths(root).items():
            if widget and not source.startswith(f"widget:{widget}@"):
                continue
            file = {"source": source, "path": str(path)}
            view["files"].append(file)
            try:
                hooks = self._inspect(source, path, root)
            except (OSError, ValueError) as error:
                file["error"] = str(error)
                continue
            for hook in hooks:
                key = (source, root, hook["id"])
                hook.update(source=source, workspace=str(root), enabled=self._approvals.get(key) == hook["digest"])
                if key in self._last_runs:
                    hook["lastRun"] = self._last_runs[key]
                view["hooks"].append(hook)
        return view

    def widget_view(self, identifier, operation):
        if not identifier or operation not in ("hooks.list", "hooks.lastRuns"):
            raise ValueError("Invalid Widget hook query")
        view = self.inspect(self.backend._hooks_workspace(), widget=identifier)
        rows = []
        for hook in view["hooks"]:
            row = {field: hook[field] for field in ("id", "event", "enabled")}
            if "lastRun" in hook:
                row["lastRun"] = {"status": hook["lastRun"]["status"]}
            elif operation == "hooks.lastRuns":
                continue
            rows.append(row)
        return {"hooks": rows}

    def sources(self, workspace):
        # No filesystem discovery on the common session startup path.
        root = Path(workspace).resolve()
        active = {}
        for (source, folder, identifier), digest in self._approvals.items():
            if root == folder:
                active.setdefault(source, {})[identifier] = digest
        if not active:
            return []
        return [{"source": source, "path": str(path), "approved": active[source]}
                for source, path in self._paths(root).items() if source in active]

    def record(self, workspace, rows):
        root = Path(workspace).resolve()
        for row in rows:
            key = (row["source"], root, row["id"])
            if key in self._approvals:
                self._last_runs[key] = {"status": row["status"], "message": row["message"][:2000]}

    def _writable(self, root, source):
        if source not in _WRITABLE or not root.is_dir():
            raise ValueError("An existing local workspace and user or workspace scope are required")
        path = self._paths(root)[source]
        if path.is_symlink() or path.parent.is_symlink() or getattr(os.path, 'isjunction', lambda _: False)(path.parent):
            raise ValueError("Cannot edit linked hook files or directories")
        return path

    def file_to_open(self, source, workspace):
        root = Path(workspace).resolve()
        path = self._paths(root).get(source)
        if not path or path.is_symlink():
            raise ValueError("Invalid hook source")
        if not path.is_file():
            _write(self._writable(root, source), '{"version":1,"hooks":[]}\n')
        return path

    def _edit(self, source, root, action, identifier, proposal=None, *, from_model=False):
        path = self._writable(root, source)
        current = _read(path)
        if not isinstance(current, dict) or not isinstance(current.get("hooks"), list):
            raise ValueError("Invalid hooks configuration")
        rows = current["hooks"]
        position = next((i for i, row in enumerate(rows) if isinstance(row, dict) and row.get("id") == identifier), None)
        if action != "add" and position is None:
            raise ValueError("Hook does not exist")
        if from_model and any(key[0] == source and key[2] == identifier and
                              (source == "user" or key[1] == root) for key in self._approvals):
            raise ValueError("Disable the approved hook before editing or removing it")
        if action == "remove":
            rows.pop(position)
        elif action == "update":
            if proposal.get("id") != identifier:
                raise ValueError("The hook ID cannot be changed")
            rows[position] = proposal
        else:
            rows.append(proposal)
        text = json.dumps(current, ensure_ascii=False, indent=2) + "\n"
        if len(text.encode("utf-8")) > _MAX_FILE:
            raise ValueError("Hook configuration exceeds 2 MiB")
        self._inspect(source, path, root, current)
        _write(path, text)
        revoked = False
        for key in list(self._approvals):
            if key[0] == source and key[2] == identifier and (source == "user" or key[1] == root):
                self._approvals.pop(key)
                revoked = True
        self._last_runs.pop((source, root, identifier), None)
        if revoked:
            self._save()

    def manage(self, action, source, identifier="", digest="", workspace=None):
        """Settings-only approval boundary. Require the exact reviewed identity."""
        try:
            root = Path(workspace).resolve()
            key = (source, root, identifier)
            if action == "disableAll":
                self._approvals.clear()
            elif action == "disable":
                self._approvals.pop(key, None)
            elif action in ("enable", "remove"):
                path = self._paths(root).get(source)
                if not path or not digest or not any(row["id"] == identifier and row["digest"] == digest
                                                     for row in self._inspect(source, path, root)):
                    raise ValueError("Hook changed. Review it again before continuing.")
                if action == "remove":
                    self._edit(source, root, action, identifier)
                    return ""
                self._approvals[key] = digest
            else:
                raise ValueError("Unknown hook action")
            self._save()
        except (OSError, RuntimeError, ValueError) as error:
            return str(error)
        return ""

    def operation(self, operation, args, workspace):
        root = Path(workspace).resolve()
        if operation in ("hooks.list", "hooks.lastRuns"):
            result = self.inspect(root)
            if operation == "hooks.lastRuns":
                result["hooks"] = [row for row in result["hooks"] if "lastRun" in row]
            return result
        source = args["source"]
        identifier = args.get("id")
        proposal = args.get("config")
        if operation == "hooks.test":
            path = self._writable(root, source)
            config = proposal if "version" in proposal else {"version": 1, "hooks": [proposal]}
            return {"dryRun": True, "hooks": self._inspect(source, path, root, config)}
        if operation == "hooks.toggle":
            if args["enabled"] is not False:
                raise ValueError("Only the user can approve executable hooks in Settings")
            if (source, root, identifier) not in self._approvals:
                raise ValueError("No active approval for this hook")
            self._approvals.pop((source, root, identifier))
            self._save()
            return {"status": "disabled", "id": identifier}
        if operation == "hooks.add":
            identifier = proposal.get("id")
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("A hook ID is required")
        self._edit(source, root, operation.split(".")[1], identifier, proposal, from_model=True)
        return {"status": "removed" if operation == "hooks.remove" else "pending_user_review", "id": identifier}
