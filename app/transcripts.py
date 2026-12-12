"""Read-only presentation of the active branch in Pi's native JSONL files.

Pi remains the sole owner of transcript writes, context assembly and branching.
"""
import json
import math
import threading
from collections import OrderedDict
from pathlib import Path
from uuid import UUID
from .chatbox import result_media


def patch_files(value):
    if not isinstance(value, list):
        return []
    return [item['path'] for item in value if isinstance(item, dict) and isinstance(item.get('path'), str)]


def tool_view(tool_id, name, arguments, cwd, result=None):
    arguments = arguments if isinstance(arguments, dict) else {}
    result = result if isinstance(result, dict) else None
    details = result.get('details') if result is not None else None
    if name == 'analyze_image' and isinstance(details, dict) and details.get('model'):
        arguments = {**arguments, 'model':details.get('modelName') or details['model'], 'provider':details.get('providerName') or details.get('providerId')}
    path = arguments.get("path") or arguments.get("file_path") or arguments.get("filePath") or ""
    if not isinstance(path, str) or "://" in path or "\0" in path:
        path = ""
    if path:
        try:
            value = Path(path).expanduser()
            path = str((value if value.is_absolute() else Path(cwd) / value).resolve())
        except (OSError, ValueError, RuntimeError):
            path = ""
    row = {"id": tool_id, "name": name, "arguments": arguments, "path": path,
        "state": "running" if result is None else "error" if result.get("isError") else "done",
        "result": content_text(result.get("content", []))[:8192] if result else ""}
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
        if isinstance(block, dict) and block.get("type") == "text":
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
    if not isinstance(tool, dict) or data.get('version') != 1 or tool.get('name') != 'analyze_image' or not isinstance(tool.get('id'), str) or tool.get('state') not in ('done', 'error', 'interrupted'):
        return None
    target = data.get('target') if isinstance(data.get('target'), dict) else {}
    arguments = {**tool.get('arguments', {}), 'model':target.get('modelName') or target.get('model') or tool.get('arguments', {}).get('model'),
                 'provider':target.get('providerName') or target.get('providerId') or tool.get('arguments', {}).get('provider')}
    return {'role':'assistant', 'text':'', 'entryId':entry.get('id'), 'timestamp':data.get('startedAt') or entry.get('timestamp'),
            'tools':[{**tool, 'arguments':arguments, 'path':'', 'result':str(tool.get('result', ''))[:8192]}]}


def scheduled_wake_view(entry):
    if entry.get('type') != 'custom_message' or entry.get('customType') != 'umeko-widget-update':
        return None
    details = entry.get('details')
    prompt = details.get('scheduledWakePrompt') if isinstance(details, dict) else None
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    return {'role': 'user', 'text': prompt, 'scheduledWake': True, 'entryId': entry['id'],
            'timestamp': entry.get('timestamp')}


def background_job_view(entry):
    if entry.get('type') != 'custom_message' or entry.get('customType') != 'umeko-background-job-result':
        return None
    details = entry.get('details')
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


def preview(file, leaf=None, live_subagents=(), counts=child_tool_uses):
    entries = []
    cwd = str(Path(file).parent)
    with Path(file).open(encoding="utf-8", errors="replace") as handle:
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


def present(entries, cwd, active_compactions=()):
    """Project an already ordered branch or a bounded group and its tool results."""
    messages, tree = [], []
    call_rows, subagents, compactions = {}, [], {}
    previous_assistant = None
    valid_entries = [e for e in entries if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"]]
    omissions = {
        e["targetId"] for e in valid_entries
        if e.get("type") == "context_edit" and e.get("replacement") is None and isinstance(e.get("targetId"), str)
    }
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
    for entry in valid_entries:
        wake = scheduled_wake_view(entry)
        if wake:
            messages.append(wake)
            tree.append({'id': entry['id'], 'role': 'user', 'text': wake['text'][:80]})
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
            tree.append({"id": identifier, "role": role, "text": command[:80]})
            messages.append({"role": "assistant", "text": "", "entryId": identifier,
                             "timestamp": message.get("timestamp") or entry.get("timestamp"),
                             "tools": [{"id": identifier, "name": "bash", "arguments": {"command": command},
                                        "path": "", "state": status, "result": output[:8192]}]})
            continue
        tree.append({"id": entry["id"], "role": role, "text": text[:80]})
        calls = [
            block for block in content
            if isinstance(block, dict) and block.get("type") == "toolCall"
            and isinstance(block.get("id"), str) and block["id"]
            and isinstance(block.get("name"), str) and block["name"]
        ] if isinstance(content, list) else []
        if role in ("user", "assistant") and (text or thinking or calls):
            row = {"role": role, "text": text, "error": message.get("stopReason") != "aborted" and bool(error_text), "entryId": entry["id"], "timestamp": message.get("timestamp") or entry.get("timestamp")}
            if role == "assistant":
                stop_reason = message.get("stopReason", "")
                row["stopReason"] = stop_reason if isinstance(stop_reason, str) else ""
                if row["error"]:
                    row["errorMessage"] = error_text
            if thinking:
                row["thinking"] = thinking
            if calls:
                row["tools"] = []
                for call in calls:
                    call_rows[call["id"]] = row
                    tool = tool_view(call["id"], call["name"], call.get("arguments", {}), cwd, results.get(call["id"]))
                    if tool["id"] not in results: tool["state"] = "interrupted"
                    if tool["name"] == "subagent" and (child_id := continuations.get(tool["id"])):
                        args = tool["arguments"]
                        tool["subagent"] = {"id": child_id, "resumeCall": True,
                            "type": args.get("subagent_type") or "general-purpose",
                            "task": str(args.get("prompt") or "")[:2000],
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
        if "tools" in row:
            row["tools"] = [tool for tool in row["tools"] if not (tool.get("name") == "subagent"
                            and tool["id"] in launches and tool["id"] not in children
                            and not tool.get("subagent", {}).get("resumeCall"))]
    return [compaction_status(row, active_compactions) for row in messages], tree
