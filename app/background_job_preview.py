"""Resolve an explicitly selected text file against a local job's workspace."""
import os
import re
from pathlib import Path

from .document_preview import document_kind


def resolve_job_preview(raw: str, cwd: str, workspace: str) -> tuple[str, str]:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in '\"\'':
        raw = raw[1:-1]
    suffix = Path(raw).suffix.lower()
    kind = document_kind(raw)
    # No markup, file URLs, network shares, alternate streams or device paths.
    if (not raw or len(raw) > 4096 or not kind or suffix in ('.html', '.htm', '.svg')
            or re.search(r'[\x00-\x1f\x7f<>|*?]', raw) or raw.startswith(('//', '\\\\'))
            or ':' in (raw[2:] if os.name == 'nt' and re.match(r'^[A-Za-z]:[\\/]', raw) else raw)):
        raise ValueError('请选择一个支持预览的本机文本文件路径')
    try:
        if not cwd or not Path(cwd).is_absolute() or not workspace or not Path(workspace).is_absolute():
            raise ValueError('此任务没有可用的本机工作目录')
        root = Path(workspace).resolve(strict=True)
        directory = Path(cwd).resolve(strict=True)
        if not directory.is_dir() or not directory.is_relative_to(root):
            raise ValueError('仅支持预览任务工作区内的文件')
        candidate = Path(raw)
        if candidate.anchor and not candidate.is_absolute():
            raise ValueError('请选择一个支持预览的本机文本文件路径')
        path = (directory / candidate).resolve(strict=False)
        if not path.is_relative_to(root):
            raise ValueError('仅支持预览任务工作区内的文件')
        if not path.is_file():
            raise ValueError('文件已移动、不存在或不是普通文件')
        if path.suffix.lower() in ('.html', '.htm', '.svg') or document_kind(path) != kind:
            raise ValueError('文件类型不支持只读预览')
    except (OSError, RuntimeError) as error:
        raise ValueError('文件或任务工作目录暂时无法读取') from error
    return str(path), kind
