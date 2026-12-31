"""Separate desktop attachment presentation from Pi's original prompt text."""
import json
import re
from pathlib import PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit


ATTACHMENT_HEADER = "\n\n附件（用户提供的路径；按需使用原生工具读取）：\n"
ATTACHMENT_ONLY_TEXT = "请查看这些附件。"


def terminal_attachment(data):
    """Map a terminal reference to a chip. Only the terminal worker grants access."""
    identifier = data.get("terminalId")
    if not isinstance(identifier, str) or not re.fullmatch(r"terminal-ID-[0-9a-f]{12}", identifier):
        return None
    name, folder = data.get("name"), data.get("initialFolder", "")
    if not isinstance(name, str) or not name.strip() or not isinstance(folder, str):
        return None
    return {"kind": "terminal", "path": identifier, "name": " ".join(name.split())[:80],
            "initialFolder": " ".join(folder.split())[:255]}


def session_attachment(data):
    if not isinstance(data, dict):
        return None
    name, path = data.get("name"), data.get("path")
    if not isinstance(name, str) or not name.strip() or len(name) > 256:
        return None
    if not isinstance(path, str) or not path.lower().endswith(".md") or any(c in path for c in "\r\n\0"):
        return None
    item = {"kind": "session", "path": path, "name": " ".join(name.split())}
    # Older previews saved only the snapshot. Never guess the original by title.
    if "sessionId" in data:
        identifier = data["sessionId"]
        if not isinstance(identifier, str) or not identifier.strip() or any(c in identifier for c in "\r\n\0"):
            return None
        item["sessionId"] = identifier
    return item


def _attachment_line(item):
    if item["kind"] == "session":
        ref = {"name": item["name"], "path": item["path"]}
        if item.get("sessionId"):
            ref["sessionId"] = item["sessionId"]
        return "- session: " + json.dumps(ref, ensure_ascii=False)
    if item["kind"] == "terminal":
        ref = {"widget": "terminal", "terminalId": item["path"], "name": item["name"],
               "initialFolder": item["initialFolder"]}
        return "- terminal: " + json.dumps(ref, ensure_ascii=False)
    return f"- {item['kind']}: {item['path']}"


def split_attachments(text):
    body, marker, tail = text.rpartition(ATTACHMENT_HEADER)
    if not marker:
        return text, []
    attachments = []
    for line in tail.splitlines():
        if line.startswith("- session: "):
            try:
                item = session_attachment(json.loads(line.removeprefix("- session: ")))
            except (ValueError, RecursionError):
                return text, []
            if not item:
                return text, []
            attachments.append(item)
            continue
        if line.startswith("- terminal: "):
            try:
                ref = json.loads(line.removeprefix("- terminal: "))
            except (ValueError, RecursionError):
                return text, []
            if not isinstance(ref, dict) or ref.get("widget") != "terminal":
                return text, []
            item = terminal_attachment(ref)
            if not item:
                return text, []
            attachments.append(item)
            continue
        match = re.fullmatch(r"- (file|folder|image|web): (.+)", line)
        if not match:
            return text, []  # Never hide arbitrary prose or a partially written section.
        kind, path = match.groups()
        name = (PureWindowsPath(path) if "\\" in path else PurePosixPath(path)).name or path
        item = {"kind": kind, "path": path, "name": name}
        if kind == "web":
            try:
                url = urlsplit(path)
                if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
                    return text, []
                item.update(url=path, name=url.hostname)
            except ValueError:
                return text, []
        attachments.append(item)
    if not attachments:
        return text, []
    return ("" if body == ATTACHMENT_ONLY_TEXT else body), attachments


def attachment_prompt(text, attachments):
    if not attachments:
        return text
    return (text or ATTACHMENT_ONLY_TEXT) + ATTACHMENT_HEADER + "\n".join(
        _attachment_line(item) for item in attachments)
