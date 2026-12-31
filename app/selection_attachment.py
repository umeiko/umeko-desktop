"""Store a selected passage without overwriting an earlier attachment."""
import re
from pathlib import Path


def selection_stem(text):
    """File name stem for a selected passage, valid on Windows and POSIX servers."""
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f-\x9f]', '_', ' '.join(text.split())[:20]).strip(' .') or '选中文本'
    if re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', stem):
        stem = '选文-' + stem
    return stem


def write_selection(workspace, text, name=""):
    if not text.strip():
        return None
    project = Path(workspace).resolve(strict=True)
    if not project.is_dir():
        raise OSError('当前会话目录不存在')
    folder = project / '.umeko'
    if folder.is_symlink():
        raise OSError('.umeko 不能是符号链接')
    folder.mkdir(exist_ok=True)
    stem = selection_stem(name or text)
    for index in range(1, 10001):
        path = folder / (stem + (f' ({index})' if index > 1 else '') + '.md')
        try:
            stream = path.open('x', encoding='utf-8', newline='')
        except FileExistsError:
            continue
        try:
            with stream:
                stream.write(text)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return {'id': path.name, 'name': path.name, 'path': str(path), 'kind': 'file'}
    raise OSError('同名临时文件过多')


def session_markdown(snapshot, title, *, limit=262144):
    """Project the saved branch to a bounded, readable attachment off the GUI thread."""
    names = {"user": "用户", "assistant": "Umeko"}
    parts = []
    remaining = limit
    start = max(0, snapshot.count - 512)
    truncated = start > 0
    for index in range(snapshot.count - 1, start - 1, -1):
        row = snapshot.row(index)
        role = row.get("role")
        if role not in names or row.get("customType") or row.get("scheduledWake"):
            continue
        # Only the visible prose belongs here. Do not serialize raw events,
        # thinking, tool output, images or recursively linked attachments.
        text = row.get("text", "")
        if row.get("activity"):
            text = "\n\n".join(step["text"] for step in row["activity"] if step.get("kind") == "text")
        if not text.strip():
            continue
        if len(text) > remaining:
            text = text[-remaining:]
            truncated = True
        parts.append((role, text, row.get("_copyJoin")))
        remaining -= len(text)
        if not remaining:
            truncated |= index > 0
            break
    if not parts:
        raise ValueError("会话中没有可附加的问答正文")
    body = [f"# 会话 · {title}", "\n\n> 以下是历史对话，仅供参考。"]
    if truncated:
        body.append(" 会话较长，仅保留最近的内容。")
    previous = None
    for role, text, join in reversed(parts):
        if join and previous == role:
            body.append("" if join == "direct" else "\n\n")
        else:
            body.append(f"\n\n## {names[role]}\n\n")
        body.append(text)
        previous = role
    return "".join(body) + "\n"
