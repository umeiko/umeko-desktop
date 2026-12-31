"""Read-only presentation of the active branch in Pi's native JSONL files.

Pi remains the sole owner of transcript writes, context assembly and branching.
"""
import json
import math
import threading
from collections import OrderedDict
import os
import re
import stat
from pathlib import Path
from uuid import UUID
from .text_limits import clip_text, display_text
from .chatbox import result_media
from . import remote_paths

_PATH_CACHE_LIMIT = 256

# Set by the desktop controller: maps a session cwd (a remote project's local
# mirror folder) to its remote project ``{environment, host, platform,
# remotePath[, home]}``, or ``None`` for a local folder. Tool rows of remote
# sessions then carry the server path and explicit source fields.
_remote_lookup = None


def set_remote_lookup(lookup):
    global _remote_lookup
    _remote_lookup = lookup


def _remote_for(cwd):
    if _remote_lookup is None or not cwd:
        return None
    try:
        return _remote_lookup(str(cwd))
    except Exception:  # A lookup failure must never break transcript display.
        return None


def remote_tool_path(remote, raw, cwd):
    """Server path, display text and source fields of a tool path in a remote session."""
    server = remote_paths.server_path_for(remote, raw, mirror_dir=str(cwd or ''), home_dir=remote.get('home') or '')
    return {'path': server, 'display': remote_paths.display(remote, server), **remote_paths.source_fields(remote, server)}


def patch_files(value):
    if not isinstance(value, list):
        return []
    return [item['path'] for item in value if isinstance(item, dict) and isinstance(item.get('path'), str)]


def _still_direct(path):
    """A file or any parent may have become a link since the last group."""
    while path:
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            # resolve(strict=False) also permits a missing suffix.
            pass
        except (OSError, ValueError):
            return False
        else:
            if (stat.S_ISLNK(info.st_mode)
                    or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                return False
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return True


def _local_tool_path(raw, cwd, cache):
    key = (str(cwd), raw)
    cached = cache.get(key) if cache is not None else None
    if cached is not None:
        if _still_direct(cached):
            return cached
        del cache[key]
    try:
        value = Path(raw).expanduser()
        candidate = value if value.is_absolute() else Path(cwd) / value
        resolved = str(candidate.resolve())
    except (OSError, ValueError, RuntimeError):
        return ""
    # Only memoize direct, absolute spellings. Never retain a link target,
    # network path, home expansion or process-relative resolution.
    if (cache is not None and len(cache) < _PATH_CACHE_LIMIT and candidate.is_absolute()
            and not raw.startswith('~') and not resolved.startswith(('\\\\', '//'))
            and resolved == str(candidate)):
        cache[key] = resolved
    return resolved


_CSP_ORIGIN = re.compile(r'(?:https?|wss?)://(?:\*\.)?[\w.-]+(?::\d+)?/?', re.ASCII | re.I)


def _desktop_json(value, depth=0):
    if depth > 24:
        raise ValueError('MCP nesting limit')
    if isinstance(value, str):
        return display_text(value)
    if isinstance(value, int) and abs(value) >= 2**53:
        return str(value)
    if isinstance(value, list):
        return [_desktop_json(v, depth + 1) for v in value]
    if isinstance(value, dict):
        return {display_text(k): _desktop_json(v, depth + 1) for k, v in value.items()}
    return value


def desktop_mcp(metadata):
    """Project legacy JSONL and live results through the same UI allowlist."""
    if not isinstance(metadata, dict):
        return {}
    result = {}
    meta = metadata.get('_meta')
    ui = meta.get('ui') if isinstance(meta, dict) else None
    if isinstance(ui, dict):
        safe = {}
        uri = ui.get('resourceUri')
        if (isinstance(uri, str) and re.fullmatch(r'ui://[^\s@/?#]+(?:/[^\s?#]*)?', uri)
                and display_text(uri) == uri):
            safe['resourceUri'] = uri
        visibility = ui.get('visibility')
        if isinstance(visibility, list) and len(visibility) <= 2 and all(v in ('model', 'app') for v in visibility):
            safe['visibility'] = visibility
        if isinstance(ui.get('prefersBorder'), bool):
            safe['prefersBorder'] = ui['prefersBorder']
        if isinstance(ui.get('csp'), dict):
            for key in ('connectDomains', 'resourceDomains', 'frameDomains', 'baseUriDomains'):
                origins = ui['csp'].get(key)
                if isinstance(origins, list) and all(isinstance(v, str) and _CSP_ORIGIN.fullmatch(v) for v in origins):
                    safe.setdefault('csp', {})[key] = origins
        if safe and len(json.dumps(safe, ensure_ascii=False, separators=(',', ':')).encode()) <= 8192:
            result['_meta'] = {'ui': safe}
    if 'structuredContent' in metadata:
        try:
            data = _desktop_json(metadata['structuredContent'])
            if len(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()) <= 65536:
                result['structuredContent'] = data
        except ValueError:
            pass
    return result


def tool_view(tool_id, name, arguments, cwd, result=None, *, _path_cache=None):
    arguments = arguments if isinstance(arguments, dict) else {}
    result = result if isinstance(result, dict) else None
    details = result.get('details') if result is not None else None
    if name == 'analyze_image' and isinstance(details, dict) and details.get('model'):
        arguments = {**arguments, 'model':details.get('modelName') or details['model'], 'provider':details.get('providerName') or details.get('providerId')}
    path = arguments.get("path") or arguments.get("file_path") or arguments.get("filePath") or ""
    if not isinstance(path, str) or "://" in path or "\0" in path:
        path = ""
    # A local alias resolves relative paths against the desktop grant, never
    # the project's SSH mirror. Don't synthesize links to the wrong machine.
    if name == 'local_files' and path and not os.path.isabs(path):
        path = ""
    remote = _remote_for(cwd) if path and name != 'local_files' else None
    location = {"source": "local"} if name == "local_files" else {}
    if remote:
        # The tool ran on the server: never resolve its path on this PC.
        try:
            location = remote_tool_path(remote, path, cwd)
            path = location.pop('path')
        except (ValueError, KeyError):
            path, location = "", {}
    elif path:
        path = _local_tool_path(path, cwd, _path_cache)
    row = {"id": tool_id, "name": name, "arguments": arguments, "path": path, **location,
        "state": "running" if result is None else "error" if result.get("isError") else "done",
        "result": clip_text(content_text(result.get("content", [])), 8192) if result else ""}
    if isinstance(name, str) and name.startswith('mcp__') and isinstance(details, dict) and isinstance(details.get('umekoMcp'), dict):
        if mcp := desktop_mcp(details['umekoMcp']):
            row['mcp'] = mcp
    media = result_media(name, result)
    if media: row["media"] = media
    if name == 'apply_patch' and row['state'] == 'done' and isinstance(details, dict):
        row['patchFiles'] = patch_files(details.get('patchFiles'))
    return row


def content_text(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text" and block.get("umekoHookFeedback") is not True:
            value = block.get("text", "")
            if isinstance(value, str):
                parts.append(value)
    return "\n".join(parts)


def content_thinking(content):
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "thinking":
            value = block.get("thinking", "")
            if isinstance(value, str):
                parts.append(value)
    return "\n".join(parts)


def automatic_vision_view(entry):
    if entry.get('type') != 'custom' or entry.get('customType') != 'umeko-auto-vision':
        return None
    data = entry.get('data')
    tool = data.get('tool') if isinstance(data, dict) else None
    if not isinstance(tool, dict) or data.get('version') != 1 or tool.get('name') not in ('analyze_image', 'ocr_image') or not isinstance(tool.get('id'), str) or tool.get('state') not in ('done', 'error', 'interrupted'):
        return None
    target = data.get('target') if isinstance(data.get('target'), dict) else {}
    arguments = {**tool.get('arguments', {}), 'model':target.get('modelName') or target.get('model') or tool.get('arguments', {}).get('model'),
                 'provider':target.get('providerName') or target.get('providerId') or tool.get('arguments', {}).get('provider')}
    return {'role':'assistant', 'text':'', 'entryId':entry.get('id'), 'timestamp':data.get('startedAt') or entry.get('timestamp'),
            'tools':[{**tool, 'arguments':arguments, 'path':'', 'result':clip_text(str(tool.get('result', '')), 8192)}]}


def widget_message_view(entry):
    """Match widgetMessageView in the bridge when replaying Pi JSONL without Node."""
    if entry.get('type') != 'custom_message' or entry.get('customType') != 'umeko-widget-update':
        return None
    details = entry.get('details')
    if not isinstance(details, dict):
        return None
    base = {'role': 'user', 'entryId': entry['id'], 'timestamp': entry.get('timestamp')}
    prompt = details.get('scheduledWakePrompt')
    if isinstance(prompt, str) and prompt.strip():
        return {**base, 'text': prompt, 'scheduledWake': True}
    widget, data = details.get('widgetId'), details.get('data')
    if not isinstance(data, dict) or widget not in ('session-group', 'global-agents', 'session-message'):
        return None
    group = data.get('groupChat') is True
    agent_message = widget == 'global-agents' and (data.get('requestId') or data.get('bridgeRequestId'))
    if not group and widget != 'session-message' and not agent_message:
        return None
    reply = not group and data.get('status') in ('running', 'completed', 'failed', 'cancelled', 'interrupted', 'paused')
    sender = data.get('senderId') or (group and data.get('author')) or data.get('target' if reply else 'source')
    identifier = clip_text(sender, 128) if isinstance(sender, str) and sender != 'user' else ''
    name = data.get('sender')
    if agent_message and not group and not name:
        # Older agent deliveries stored the sender only in the Widget preamble.
        name = data.get('senderName')
        if not name and not reply and identifier.startswith('agent:') and isinstance(entry.get('content'), str):
            header = clip_text(entry['content'], 1024).partition('\nStructured data:')[0]
            if legacy := re.search(r'\nIncoming message from ([^\r\n]{1,60})\. Read data\.task\.', header):
                name = legacy[1]
    origin = {'kind': 'group' if group else 'agent' if identifier.startswith('agent:') else 'session',
              'id': identifier, 'name': clip_text(name, 128) if isinstance(name, str) else ''}
    body = data.get('text' if group or widget == 'session-message' else 'result' if reply else 'task')
    parts = [body] if isinstance(body, str) and body else []
    if group and isinstance(data.get('files'), list):
        parts.extend(f['name'] for f in data['files'] if isinstance(f, dict) and isinstance(f.get('name'), str) and f['name'])
    text = '\n'.join(parts)
    return {**base, 'text': text, 'origin': origin} if text.strip() else None


def background_job_view(entry):
    if entry.get('type') not in ('custom', 'custom_message') or entry.get('customType') != 'umeko-background-job-result':
        return None
    details = entry.get('data' if entry['type'] == 'custom' else 'details')
    if not isinstance(details, dict) or details.get('version') != 1 or not isinstance(details.get('jobs'), list):
        return None
    jobs = [job for job in details['jobs'] if isinstance(job, dict) and isinstance(job.get('id'), str)
            and isinstance(job.get('command'), str) and job.get('status') in ('completed', 'failed', 'killed')]
    if not jobs:
        return None
    return {'role': 'notice', 'text': '', 'customType': entry['customType'], 'backgroundJobs': jobs,
            'entryId': entry['id'], 'timestamp': entry.get('timestamp')}


def compaction_view(entry):
    """Read legacy receipts and typed transitions without changing native data."""
    if entry.get("type") != "custom" or entry.get("customType") != "umeko-compaction":
        return None
    details = entry.get("data")
    if not isinstance(details, dict):
        return None
    before, after = details.get("before"), details.get("after")
    if details.get("version") == 1:
        if any(type(number) is not int or number < 0 for number in (before, after)):
            return None
        text = f"已压缩：{before} → {after} tokens"
    elif details.get("version") == 2:
        event_id = details.get("eventId")
        try:
            if not isinstance(event_id, str):
                return None
            UUID(event_id)
        except (ValueError, AttributeError):
            return None
        if (details.get("state") not in ("running", "success", "failure")
                or details.get("mode") not in ("manual", "auto")
                or details.get("afterEstimated") is not True
                or details.get("async") not in (None, True, False)
                or any(number is not None and (type(number) not in (int, float)
                       or not math.isfinite(number) or number < 0) for number in (before, after))
                or not isinstance(details.get("summary"), str)
                or not isinstance(details.get("error"), str)):
            return None
        text = ""
    else:
        return None
    return {"role": "assistant", "text": text, "error": False,
            "customType": "umeko-compaction", "compaction": dict(details),
            "entryId": entry["id"], "timestamp": entry.get("timestamp")}


def compaction_status(row, active_compactions=()):
    """Resolve unfinished history against this session's live event identities.

    None preserves native states for the shared disposable index/cache. Returned
    history failures are copies, so a live snapshot can read the same raw row.
    """
    if row is None or active_compactions is None:
        return row
    details = row.get("compaction")
    if (row.get("customType") != "umeko-compaction" or not isinstance(details, dict)
            or details.get("version") != 2 or details.get("state") != "running"
            or details.get("eventId") in active_compactions):
        return row
    return {**row, "compaction": {**details, "state": "failure", "error": "Compaction interrupted"}}


# Child transcripts are read by the page, preview and history threads.
CHILD_COUNT_CACHE = 256
MISSING = object()
_child_tool_counts = OrderedDict()
_child_tool_counts_lock = threading.Lock()


def child_tool_uses(file, *, cached_only=False):
    """Finished tool results on a child transcript's active branch, or None.

    Compaction keeps earlier entries as ancestors, so the count matches the
    package's lifetime counter. Results are reused while the file is unchanged.
    With cached_only, an uncounted file returns MISSING without being read.
    """
    try:
        path = Path(file)
        stat = path.stat()
    except (OSError, TypeError, ValueError):
        return None
    key = str(path), stat.st_size, stat.st_mtime_ns
    with _child_tool_counts_lock:
        value = _child_tool_counts.get(key, MISSING)
        if value is not MISSING:
            _child_tool_counts.move_to_end(key)
            return value
    if cached_only:
        return MISSING
    parents, results, leaf = {}, set(), None
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue  # A kill during a write can leave an incomplete final line.
                if not isinstance(entry, dict) or entry.get("type") == "session" or not isinstance(entry.get("id"), str):
                    continue
                parents[entry["id"]], leaf = entry.get("parentId"), entry["id"]
                if entry.get("type") == "message" and isinstance(entry.get("message"), dict) and entry["message"].get("role") == "toolResult":
                    results.add(entry["id"])
    except OSError:
        return None
    count, seen = 0, set()
    while isinstance(leaf, str) and leaf not in seen:
        seen.add(leaf)
        count += leaf in results
        leaf = parents.get(leaf)
    with _child_tool_counts_lock:
        _child_tool_counts[key] = count
        _child_tool_counts.move_to_end(key)
        while len(_child_tool_counts) > CHILD_COUNT_CACHE:
            _child_tool_counts.popitem(last=False)
    return count


class CachedChildCounts:
    """Child counts for the UI thread: cache hits only, misses are collected.

    The caller counts the missed files on another thread and applies them
    with apply_child_counts().
    """

    def __init__(self):
        self.misses = set()

    def __call__(self, file):
        value = child_tool_uses(file, cached_only=True)
        if value is MISSING:
            self.misses.add(file)
            return None
        return value


def resolve_cached(rows, resolve):
    """Resolve rows on the UI thread without reading child transcripts.

    resolve(row, counts) returns the resolved row. Returns the rows and the
    child files to count on another thread.
    """
    counts = CachedChildCounts()
    return [resolve(row, counts) for row in rows], counts.misses


def _stopped_child(child, live_subagents, counts):
    if (not isinstance(child, dict) or child.get("resumeCall") or child.get("status") not in ("queued", "running")
            or child.get("id") in live_subagents):
        return None
    saved = child.get("toolUses") if type(child.get("toolUses")) is int else 0
    # A child killed before its transcript path was saved keeps its saved count.
    counted = counts(child["outputFile"]) if child.get("outputFile") else 0
    return {**child, "status": "stopped", "toolUses": max(saved, counted or 0)}


def counted_child(child, counts, live_subagents):
    """A still stopped child with its counted calls, or None when it keeps its value."""
    if (not isinstance(child, dict) or child.get("resumeCall") or child.get("status") != "stopped"
            or child.get("id") in live_subagents or not child.get("outputFile")):
        return None
    counted = counts.get(child["outputFile"])
    if counted is None:
        return None
    saved = child.get("toolUses") if type(child.get("toolUses")) is int else 0
    value = max(saved, counted)
    return None if value == child.get("toolUses") else {**child, "toolUses": value}


def apply_child_counts(row, counts, live_subagents=()):
    """Apply counts read later ({file: count}) to the row as it is now.

    Only children that still read as stopped and are not live take
    max(saved, counted); resume link cards, children that started running or
    finished meanwhile, and every other field of the row keep their current
    values. Returns the same row when nothing changes.
    """
    if not isinstance(row, dict):
        return row
    changes = {}
    tools = row.get("tools")
    if isinstance(tools, list):
        updated = [{**tool, "subagent": child}
                   if isinstance(tool, dict) and (child := counted_child(tool.get("subagent"), counts, live_subagents)) else tool
                   for tool in tools]
        if any(new is not old for new, old in zip(updated, tools)):
            changes["tools"] = updated
    activity = row.get("activity")
    if isinstance(activity, list):
        steps = []
        for step in activity:
            agents = step.get("agents") if isinstance(step, dict) and step.get("kind") == "subagents" else None
            if isinstance(agents, list):
                counted = [counted_child(agent, counts, live_subagents) or agent for agent in agents]
                if any(new is not old for new, old in zip(counted, agents)):
                    step = {**step, "agents": counted}
            steps.append(step)
        if any(new is not old for new, old in zip(steps, activity)):
            changes["activity"] = steps
    return {**row, **changes} if changes else row


def subagent_status(row, live_subagents=(), counts=child_tool_uses):
    """Resolve unfinished child snapshots against this session's live sub-agents.

    None preserves stored states for the shared index/cache. A child left running
    by a closed or killed process reads as stopped, with the calls its own
    transcript recorded. Rows carry children as tools before projection and as
    activity steps after it.
    """
    if row is None or live_subagents is None:
        return row
    changes = {}
    tools = row.get("tools")
    if isinstance(tools, list):
        resolved = [{**tool, "state": "interrupted", "subagent": child}
                    if isinstance(tool, dict) and (child := _stopped_child(tool.get("subagent"), live_subagents, counts)) else tool
                    for tool in tools]
        if any(new is not old for new, old in zip(resolved, tools)):
            changes["tools"] = resolved
    activity = row.get("activity")
    if isinstance(activity, list):
        steps = []
        for step in activity:
            agents = step.get("agents") if isinstance(step, dict) and step.get("kind") == "subagents" else None
            if isinstance(agents, list):
                stopped = [_stopped_child(agent, live_subagents, counts) or agent for agent in agents]
                if any(new is not old for new, old in zip(stopped, agents)):
                    step = {**step, "agents": stopped}
            steps.append(step)
        if any(new is not old for new, old in zip(steps, activity)):
            changes["activity"] = steps
    return {**row, **changes} if changes else row


def preview(file, leaf=None, live_subagents=(), counts=child_tool_uses, *, tail_bytes=None):
    entries = []
    cwd = str(Path(file).parent)
    with Path(file).open(encoding="utf-8", errors="replace") as handle:
        if tail_bytes and (size := Path(file).stat().st_size) > tail_bytes:
            # For the IM overlay keep the native header (cwd), then begin
            # at the first complete JSONL entry in the bounded byte window.
            try:
                header = json.loads(handle.readline(65536))
                if isinstance(header, dict) and isinstance(header.get('cwd'), str):
                    cwd = header['cwd']
            except ValueError:
                pass
            handle.seek(size - tail_bytes)
            handle.readline()
        for line in handle:
            try:
                entry = json.loads(line)
            except ValueError:
                continue  # A concurrently written final line may be incomplete.
            if not isinstance(entry, dict):
                continue
            if entry.get("type") == "session":
                raw_cwd = entry.get("cwd")
                if isinstance(raw_cwd, str) and raw_cwd:
                    cwd = raw_cwd
            elif isinstance(entry.get("id"), str) and entry["id"]:
                entries.append(entry)
    index = {entry["id"]: entry for entry in entries}
    branch, visited = [], set()
    current = index.get(leaf) if leaf else (entries[-1] if entries else None)
    while current and current["id"] not in visited:
        visited.add(current["id"])
        branch.append(current)
        current = index.get(current.get("parentId"))
    messages, tree = present(list(reversed(branch)), cwd)
    return [subagent_status(row, live_subagents, counts) for row in messages], tree


def present(entries, cwd, active_compactions=(), *, _path_cache=None):
    """Project an already ordered branch or a bounded group and its tool results."""
    messages, tree = [], []
    call_rows, subagents, compactions = {}, [], {}
    path_cache = {} if _path_cache is None else _path_cache
    previous_assistant = None
    valid_entries = [e for e in entries if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"]]
    omissions = {
        e["targetId"] for e in valid_entries
        if e.get("type") == "context_edit" and e.get("replacement") is None and isinstance(e.get("targetId"), str)
    }
    # Pi can omit a failed attempt and then find nothing to compact. Mirror
    # bridge.state() for that terminal edit only, never for a recovered turn.
    if len(valid_entries) >= 2 and valid_entries[-1].get('type') == 'context_edit':
        previous, edit = valid_entries[-2:]
        message = previous.get('message')
        if (edit.get('targetId') == previous['id'] and isinstance(message, dict)
                and message.get('role') == 'assistant' and message.get('stopReason') == 'error'):
            omissions.discard(previous['id'])
    results = {
        msg.get("toolCallId"): msg
        for e in valid_entries
        if e.get("type") == "message" and isinstance((msg := e.get("message")), dict)
        and msg.get("role") == "toolResult" and isinstance(msg.get("toolCallId"), str)
    }
    deliveries = [
        e["data"] for e in valid_entries
        if e.get("type") == "custom" and e.get("customType") == "umeko-chatbox"
        and isinstance(e.get("data"), dict) and e["data"].get("version") == 1
        and isinstance(e["data"].get("toolCallId"), str) and isinstance(e["data"].get("items"), list)
    ]
    continuations = {
        data["toolCallId"]: data["subagentId"].removeprefix("subagent:")
        for e in valid_entries if e.get("type") == "custom" and e.get("customType") == "umeko-subagent-link"
        and isinstance(data := e.get("data"), dict) and data.get("version") == 1
        and isinstance(data.get("toolCallId"), str) and isinstance(data.get("subagentId"), str)
        and data["subagentId"].startswith("subagent:")
    }
    batches = {data["id"]: entry for entry in valid_entries if entry.get("type") == "custom"
               and entry.get("customType") == "umeko-batch" and isinstance(data := entry.get("data"), dict)
               and isinstance(data.get("id"), str) and isinstance(data.get("text"), str)}
    for entry in valid_entries:
        if entry.get("customType") == "umeko-batch":
            data = entry.get("data")
            if isinstance(data, dict) and isinstance(data.get("id"), str) and batches.get(data["id"]) is entry:
                messages.append({"role": "assistant", "text": data["text"], "entryId": entry["id"], "error": False})
            continue
        wake = widget_message_view(entry)
        if wake:
            messages.append(wake)
            tree.append({'id': entry['id'], 'role': 'user', 'text': clip_text(wake['text'], 80)})
            continue
        operation = automatic_vision_view(entry) or background_job_view(entry)
        if operation:
            messages.append(operation)
            continue
        receipt = compaction_view(entry)
        if receipt:
            details = receipt["compaction"]
            if details.get("version") == 2:
                previous = compactions.get(details["eventId"])
                if previous is not None:
                    previous["compaction"] = details
                    continue
                compactions[details["eventId"]] = receipt
            messages.append(receipt)
            continue
        if entry.get("type") != "message":
            data = entry.get("data")
            if entry.get("type") == "custom" and entry.get("customType") == "umeko-subagent" and isinstance(data, dict) and data.get("version") == 1:
                tool = data.get("tool")
                if isinstance(tool, dict) and tool.get("name") == "subagent" and isinstance(tool.get("id"), str) and isinstance(tool.get("subagent"), dict):
                    subagents.append((data, previous_assistant))
            elif entry.get("type") == "custom" and entry.get("customType") == "umeko-write-interrupted" and isinstance(data, dict) and data.get("version") == 1 and isinstance(data.get("name"), str) and data["name"]:
                raw_args = data.get("args") if isinstance(data.get("args"), dict) else {}
                if data.get("path") and isinstance(data["path"], str) and not raw_args.get("path"):
                    raw_args = {**raw_args, "path": data["path"]}
                result_text = data.get("result") if isinstance(data.get("result"), str) else ""
                tool_id = data.get("id") if isinstance(data.get("id"), str) and data["id"] else entry["id"]
                tool = tool_view(tool_id, data["name"], raw_args, cwd, {"isError": True, "content": [{"type": "text", "text": result_text}]}, _path_cache=path_cache)
                row = {"role": "assistant", "text": "", "error": False, "entryId": entry["id"],
                       "timestamp": data.get("timestamp") or entry.get("timestamp"), "tools": [tool]}
                messages.append(row)
                previous_assistant = row
            continue
        raw_message = entry.get("message")
        message = raw_message if isinstance(raw_message, dict) else {}
        if entry['id'] in omissions and message.get('role') == 'assistant' and message.get('stopReason') == 'error':
            continue
        content = message.get("content", "")
        text = content_text(content)
        thinking = content_thinking(content)
        raw_error = message.get("errorMessage", "")
        error_text = raw_error if isinstance(raw_error, str) else ("" if raw_error is None else str(raw_error))
        text = text or ("" if message.get("stopReason") == "aborted" else error_text)
        raw_role = message.get("role", "")
        role = raw_role if isinstance(raw_role, str) else ""
        if role == "bashExecution":
            raw_cmd, raw_out = message.get("command", ""), message.get("output", "")
            command = raw_cmd if isinstance(raw_cmd, str) else str(raw_cmd or "")
            output = raw_out if isinstance(raw_out, str) else str(raw_out or "")
            identifier = entry["id"]
            status = "interrupted" if message.get("cancelled") else "done" if message.get("exitCode") == 0 else "error"
            tree.append({"id": identifier, "role": role, "text": clip_text(command, 80)})
            messages.append({"role": "assistant", "text": "", "entryId": identifier,
                             "timestamp": message.get("timestamp") or entry.get("timestamp"),
                             "tools": [{"id": identifier, "name": "bash", "arguments": {"command": command},
                                        "path": "", "state": status, "result": clip_text(output, 8192)}]})
            continue
        tree.append({"id": entry["id"], "role": role, "text": clip_text(text, 80)})
        calls = [
            block for block in content
            if isinstance(block, dict) and block.get("type") == "toolCall"
            and isinstance(block.get("id"), str) and block["id"]
            and isinstance(block.get("name"), str) and block["name"]
        ] if isinstance(content, list) else []
        if role in ("user", "assistant") and (text or thinking or calls):
            row = {"role": role, "text": text, "error": message.get("stopReason") != "aborted" and bool(error_text), "entryId": entry["id"], "timestamp": message.get("timestamp") or entry.get("timestamp")}
            if role == "user" and isinstance(message.get("fromPet"), bool):
                row["fromPet"] = message["fromPet"]
            if role == "assistant":
                stop_reason = message.get("stopReason", "")
                row["stopReason"] = stop_reason if isinstance(stop_reason, str) else ""
                if row["error"]:
                    row["errorMessage"] = error_text
            if thinking:
                row["thinking"] = thinking
                if any(isinstance(block, dict) and block.get("type") == "thinking"
                       and block.get("thinkingSignature") == "google.thought" for block in content):
                    row["thinkingSummary"] = True
            if calls:
                row["tools"] = []
                for call in calls:
                    call_rows[call["id"]] = row
                    tool = tool_view(call["id"], call["name"], call.get("arguments", {}), cwd, results.get(call["id"]), _path_cache=path_cache)
                    if tool["id"] not in results: tool["state"] = "interrupted"
                    if tool["name"] == "subagent" and (child_id := continuations.get(tool["id"])):
                        args = tool["arguments"]
                        tool["subagent"] = {"id": child_id, "resumeCall": True,
                            "type": args.get("subagent_type") or "general-purpose",
                            "task": clip_text(str(args.get("prompt") or ""), 2000),
                            "status": {"done": "completed", "error": "error"}.get(tool["state"], "stopped")}
                    row["tools"].append(tool)
                    row["tools"].extend({"id":item["toolCallId"], "name":"submit_to_chatbox", "arguments":{}, "path":"", "state":"done", "result":"已提交到聊天框", "media":item["items"][:12]} for item in deliveries if item["toolCallId"].startswith(call["id"] + "/"))
            messages.append(row)
            if role == "assistant":
                previous_assistant = row
    # Pi persists snapshots separately from assistant messages. A continuation
    # updates the original child's row even when it was launched in a later turn.
    children = {}
    launches = set()
    for data, fallback in subagents:
        snapshot = data["tool"]
        call_id = data.get("toolCallId")
        owner = call_rows.get(call_id) if isinstance(call_id, str) else None
        owner = owner if owner is not None else fallback
        child = children.get(snapshot["id"])
        if child is None:
            if owner is None:
                continue
            child = {}
            children[snapshot["id"]] = child
            tools = owner.setdefault("tools", [])
            position = next((i for i, tool in enumerate(tools) if tool["id"] == call_id), len(tools))
            tools.insert(position, child)
        child.update(snapshot)
        child["arguments"] = dict(snapshot.get("arguments") or {})
        child["subagent"] = dict(snapshot["subagent"])
        child.setdefault("path", "")
        if isinstance(call_id, str):
            launches.add(call_id)
    for row in messages:
        if launches and "tools" in row:
            row["tools"] = [tool for tool in row["tools"] if not (tool.get("name") == "subagent"
                            and tool["id"] in launches and tool["id"] not in children
                            and not tool.get("subagent", {}).get("resumeCall"))]
    if active_compactions is None:
        return messages, tree
    return [compaction_status(row, active_compactions) for row in messages], tree
