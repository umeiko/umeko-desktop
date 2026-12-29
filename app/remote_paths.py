"""Server path rule for remote workspaces.

A line-by-line port of ``runtime/remote-paths.mjs`` so that the desktop
(Python) and the runtime (Node) map a path to the same server file. The shared
case table ``tests/fixtures/remote-path-cases.json`` is run against both
implementations; change them together.

Remote vs local is never guessed from a path string: a Windows server path
``C:\\work\\a.py`` looks exactly like a local one. Callers pass the remote
project (``Controller._remote_project_for_workspace``) explicitly and use
:func:`source_fields` to record where a path lives.
"""
from __future__ import annotations

import re

__all__ = [
    'is_windows_remote_path', 'normalize', 'join', 'join_rel', 'dirname', 'base_name',
    'rel_path_under', 'within', 'resolve', 'resolve_in_workspace', 'server_path_for',
    'display', 'source_fields', 'separator', 'native_separators',
]

# Characters removed by JavaScript String.prototype.trim().
_JS_SPACE = '\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'


def _trim(value) -> str:
    return ('' if value is None else str(value)).strip(_JS_SPACE)


def _segments(rest: str):
    parts: list[str] = []
    for seg in re.split(r'[\\/]+', rest):
        if seg in ('', '.'):
            continue
        if seg == '..':
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    return parts


def is_windows_remote_path(value) -> bool:
    return bool(re.match(r'^(?:[a-zA-Z]:(?:[\\/]|$)|\\\\)', _trim(value)))


def normalize(value, platform: str | None = None) -> str:
    """``normalizeRemotePath``: collapse ``.``/``..`` and use the server's separators."""
    s = _trim(value)
    if not s:
        return '' if platform == 'windows' else '/'
    if platform == 'windows':
        slash_drive = re.match(r'^/([a-zA-Z]):(?:/(.*))?$', s, re.S)
        if slash_drive:
            s = f"{slash_drive.group(1).upper()}:\\{(slash_drive.group(2) or '').replace('/', chr(92))}"
    unc = re.match(r'^(\\\\[^\\]+(?:\\[^\\]+)?)(?:\\|$)(.*)$', s, re.S)
    if unc:
        prefix, rest = unc.group(1), unc.group(2)
        parts = _segments(rest)
        return prefix + '\\' + '\\'.join(parts) if parts else prefix
    drive = re.match(r'^([a-zA-Z]:)(?:[\\/]|$)(.*)$', s, re.S)
    if drive:
        return drive.group(1).upper() + '\\' + '\\'.join(_segments(drive.group(2)))
    parts = []
    for seg in s.replace('\\', '/').split('/'):
        if seg in ('', '.'):
            continue
        if seg == '..':
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    return '/' + '/'.join(parts)


def join(directory, name, platform: str | None = None) -> str:
    d = '' if directory is None else str(directory)
    n = '' if name is None else str(name)
    if not d:
        return n
    if not n:
        return d
    if d.endswith('/') or d.endswith('\\'):
        return d + n
    sep = '\\' if platform == 'windows' or '\\' in d or re.match(r'^[a-zA-Z]:', d) else '/'
    return d + sep + n


def join_rel(base, rel, platform: str | None = None) -> str:
    out = base
    for segment in re.split(r'[\\/]+', str(rel or '')):
        if not segment or segment == '.':
            continue
        out = join(out, segment, platform)
    return out


def dirname(value, platform: str | None = None) -> str:
    norm = normalize(value, platform)
    if not norm:
        return ''
    if norm == '/':
        return '/'
    if re.fullmatch(r'[a-zA-Z]:\\?', norm):
        return ''
    if re.fullmatch(r'\\\\[^\\]+\\[^\\]+', norm):
        return norm
    sep = '\\' if '\\' in norm else '/'
    idx = norm.rfind(sep)
    if idx <= 0:
        drive = re.match(r'^([a-zA-Z]:)\\', norm)
        if drive:
            return drive.group(1) + '\\'
        return '/' if sep == '/' and norm.startswith('/') else norm
    parent = norm[:idx]
    if sep == '\\' and re.fullmatch(r'[a-zA-Z]:', parent):
        return parent + '\\'
    return parent


def base_name(value) -> str:
    norm = re.sub(r'[\\/]+$', '', normalize(value))
    base = re.split(r'[\\/]', norm)[-1]
    if not base or re.fullmatch(r'[a-zA-Z]:', base):
        return 'workspace'
    return base


def _canonical(value):
    n = re.sub(r'[\\/]+$', '', normalize(value))
    m = re.match(r'^/?([a-zA-Z]):(.*)$', n, re.S)
    if m:
        tail = re.sub(r'^/+', '', m.group(2).replace('\\', '/')) if m.group(2) else ''
        return True, f'/{m.group(1).lower()}:/{tail}'
    return False, n.replace('\\', '/')


def rel_path_under(root, value):
    """``relPathUnder``: the ``/``-separated path of ``value`` below ``root``, ``''`` for root itself, ``None`` outside."""
    r_win, r_path = _canonical(root)
    n_win, n_path = _canonical(value)
    r_cmp = r_path.lower() if r_win else r_path
    n_cmp = n_path.lower() if n_win else n_path
    if n_cmp == r_cmp:
        return ''
    prefix = '/' if r_cmp == '/' else r_cmp + '/'
    if n_cmp.startswith(prefix):
        return n_path[len(prefix):]
    return None


def within(root, value) -> bool:
    return rel_path_under(root, value) is not None


def resolve(ws, raw, *, mirror_dir: str = '', platform: str = 'linux', home_dir: str = '') -> str:
    """``resolveRemoteWorkspacePath``: map a model/tool path to the server path.

    Raises ``ValueError`` where the JS version throws.
    """
    s = _trim(raw)
    if s.startswith('@'):
        s = s[1:]
    if mirror_dir and ws and s:
        mirror_rel = rel_path_under(str(mirror_dir), s)
        if mirror_rel is not None:
            return normalize(join_rel(ws, mirror_rel, platform) if mirror_rel else ws, platform)
    if s == '~' or re.match(r'^~[\\/]', s):
        base_home = normalize(home_dir, platform) if home_dir else ws
        if not base_home:
            raise ValueError('Remote home directory is unavailable')
        rest = s[2:]
        return normalize(join_rel(base_home, rest, platform) if rest else base_home, platform)
    if platform == 'windows' and re.match(r'^[a-zA-Z]:(?:$|[^\\/])', s):
        if re.fullmatch(r'[a-zA-Z]:', s):
            return s.upper() + '\\'
        raise ValueError('Drive-relative paths are unsupported; use C:\\path')
    absolute = (s.startswith('\\\\') or bool(re.match(r'^[a-zA-Z]:[\\/]', s))
                or (platform != 'windows' and s.startswith('/'))
                or (platform == 'windows' and bool(re.match(r'^/[a-zA-Z]:/', s))))
    if absolute:
        return normalize(s, platform)
    rel = re.sub(r'^\.[\\/]', '', s)
    if not rel or rel == '.':
        return normalize(ws or '', platform)
    return normalize(join_rel(ws, rel, platform) if ws else rel, platform)


def resolve_in_workspace(root: str, raw, platform: str = 'linux') -> str:
    """Strict form for plugin requests: a server-absolute path or a path relative to ``root``.

    No ``~``, ``@`` or mirror mapping, so a project file literally named ``@a``
    or ``~`` stays addressable. Containment is checked by the caller with :func:`within`.
    """
    s = _trim(raw)
    if platform == 'windows' and re.match(r'^[a-zA-Z]:(?:$|[^\\/])', s):
        if re.fullmatch(r'[a-zA-Z]:', s):
            return s.upper() + '\\'
        raise ValueError('Drive-relative paths are unsupported; use C:\\path')
    absolute = (s.startswith('\\\\') or bool(re.match(r'^[a-zA-Z]:[\\/]', s))
                or (platform != 'windows' and s.startswith('/'))
                or (platform == 'windows' and bool(re.match(r'^/[a-zA-Z]:/', s))))
    if absolute:
        return normalize(s, platform)
    if not s or s == '.':
        return normalize(root, platform)
    return normalize(join_rel(root, s, platform), platform)


def server_path_for(remote: dict, raw, *, mirror_dir: str = '', home_dir: str = '') -> str:
    """Server path of a tool-card / history path in ``remote`` (``_remote_project_for_workspace`` shape)."""
    return resolve(remote['remotePath'], raw, mirror_dir=str(mirror_dir or ''),
                   platform=remote.get('platform') or 'linux', home_dir=home_dir or '')


def separator(platform: str | None) -> str:
    return '\\' if platform == 'windows' else '/'


def native_separators(value, platform: str | None) -> str:
    """The plain path as the server writes it (Windows remote: ``\\``)."""
    text = str(value or '')
    return text.replace('/', '\\') if platform == 'windows' else text.replace('\\', '/')


def display(remote: dict | None, server_path) -> str:
    """``host:server_path`` for titles and tooltips."""
    path = str(server_path or '')
    if not remote:
        return path
    host = str(remote.get('host') or remote.get('environment') or '')
    return f'{host}:{path}' if host else path


def source_fields(remote: dict | None, path) -> dict:
    """Explicit source of a card or attachment entry.

    ``remote`` decides the source; the path string is never inspected for it.
    """
    if remote:
        return {
            'source': 'remote',
            'environment': str(remote.get('environment') or ''),
            'host': str(remote.get('host') or remote.get('environment') or ''),
            'platform': str(remote.get('platform') or 'linux'),
            'serverPath': str(path or ''),
        }
    return {'source': 'local', 'path': str(path or '')}
