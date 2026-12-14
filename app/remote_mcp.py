"""「工具与 MCP」 project-scope changes for a remote project, applied to the server file.

The existing Pi checks (``bridge.mjs --mcp-check-add/--mcp-commit-add/--mcp-remove``)
work on ``<cwd>/.pi/mcp.json``. For a remote project they run on a temporary
local copy of the server's ``.pi/mcp.json``; a change is written back only when
the server file still has the content the copy was made from. Nothing is started
on this computer. Runs on the Pi management worker thread.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path


def run_on_server_copy(controller, context, remote, action, run_local):
    config = controller.remoteProjectConfig
    original = (config.resources(remote, force=True).get('mcp') or {}).get('text')
    staged = Path(tempfile.mkdtemp(prefix='umeko-remote-mcp-'))
    try:
        target = staged / '.pi' / 'mcp.json'
        if original is not None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(original, encoding='utf-8', newline='')
        result = run_local(staged)
        if action == 'mcp-check' or not result.get('ok'):
            return result
        updated = target.read_text(encoding='utf-8') if target.is_file() else None
        if updated == original:
            return {**result, 'remoteText': original}
        current = (config.resources(remote, force=True).get('mcp') or {}).get('text')
        if current != original:
            return {'ok': False, 'issue': {'code': 'changed'}}
        written = controller._workspace_executor.execute({'workspace': context['workspace']}, 'workspace.writeFile',
                                                          {'path': '.pi/mcp.json', 'content': updated or ''})
        if not written.get('ok'):
            config.invalidate(remote)
            return {'ok': False, 'issue': {'code': 'unavailable'}}
        config.remember_mcp(remote, updated or '')
        return {**result, 'remoteText': updated or ''}
    finally:
        shutil.rmtree(staged, ignore_errors=True)
