"""Skill manager operations on a remote project's server Skill folders.

The rows come from ``runtime/remote-project-resources.mjs`` (server paths). These
helpers run on the Skill manager's worker thread (``SkillJobs.start`` → ``_job``)
and reach the server through ``WorkspaceExecutor``; nothing is read from or
written to the local mirror folder.
"""
from __future__ import annotations

import base64

from . import remote_paths

# The local folder preview reads 64 KiB and shows 24000 characters (skill_folders.preview_folder).
PREVIEW_BYTES = 65536
PREVIEW_CHARS = 24000
# The same bounds as runtime/skills.mjs skillDetails.
DETAIL_LIMITS = {'files': 300, 'entries': 1500, 'depth': 12}


def skills_root(remote):
    platform = remote.get('platform') or 'linux'
    return remote_paths.join(remote_paths.join(remote['remotePath'], '.pi', platform), 'skills', platform)


def folder_approvals(rows, remote):
    """Approval records for server Skill rows; checked again against the server on use."""
    approved = {}
    for row in rows:
        directory = row.get('directory') or ''
        if not row.get('remote') or not directory or not remote_paths.within(remote['remotePath'], directory):
            continue
        approved[row['id']] = {'remote': True, 'environment': remote['environment'], 'remotePath': remote['remotePath'],
                               'root': skills_root(remote), 'directory': directory, 'path': row.get('path', ''),
                               'scope': row.get('scope', 'project')}
    return approved


def matches(folder, remote):
    return bool(remote) and folder.get('environment') == remote['environment'] and folder.get('remotePath') == remote['remotePath']


def _session(record):
    return {'workspace': record.workspace}


def _call(executor, record, operation, args):
    result = executor.execute(_session(record), operation, args)
    if not result.get('ok'):
        raise ValueError(result.get('error') or 'The server did not complete the request')
    return result


def _checked(executor, record, folder):
    info = _call(executor, record, 'workspace.stat', {'path': folder['path']})
    if not info.get('exists') or not info.get('isFile'):
        raise ValueError('服务器上的 Skill 已变化，请刷新列表 / The Skill changed on the server; refresh the list')


def preview(executor, record, folder, identifier):
    _checked(executor, record, folder)
    result = _call(executor, record, 'workspace.readFile', {'path': folder['path'], 'maxBytes': PREVIEW_BYTES})
    raw = base64.b64decode(result.get('dataBase64', ''))
    text = raw.decode('utf-8-sig', 'replace')
    return {'id': identifier, 'path': folder['path'], 'markdown': text[:PREVIEW_CHARS],
            'truncated': bool(result.get('truncated')) or len(text) > PREVIEW_CHARS,
            'files': files(executor, record, folder)}


def files(executor, record, folder):
    """Every file of the server Skill folder, not only SKILL.md."""
    platform = folder_platform(record, folder)
    found, entries, queue = [], 0, [(folder['directory'], '', 0)]
    while queue and len(found) < DETAIL_LIMITS['files']:
        directory, prefix, depth = queue.pop(0)
        if depth > DETAIL_LIMITS['depth']:
            continue
        try:
            listing = _call(executor, record, 'workspace.readDir', {'path': directory, 'withMetadata': True})
        except ValueError:
            continue
        for item in sorted(listing.get('entries', []), key=lambda row: row.get('name', '')):
            entries += 1
            if entries > DETAIL_LIMITS['entries'] or len(found) >= DETAIL_LIMITS['files']:
                break
            name = item.get('name', '')
            relative = prefix + name
            if item.get('isSymlink'):
                continue
            if item.get('isDirectory'):
                queue.append((item.get('path') or remote_paths.join(directory, name, platform), relative + '/', depth + 1))
            elif item.get('isFile'):
                found.append({'path': relative, 'size': int(item.get('size') or 0)})
    return sorted(found, key=lambda row: row['path'])


def rename(executor, record, folder, name):
    from .skill_folders import validate_folder_name
    validate_folder_name(name)
    _checked(executor, record, folder)
    platform = folder_platform(record, folder)
    target = remote_paths.join(remote_paths.dirname(folder['directory'], platform), name, platform)
    if target == folder['directory']:
        return target
    if _call(executor, record, 'workspace.stat', {'path': target}).get('exists'):
        raise ValueError('服务器上已有同名文件夹 / A folder with this name already exists on the server')
    _call(executor, record, 'workspace.rename', {'path': folder['directory'], 'destination': target})
    return target


def delete(executor, record, folder):
    _checked(executor, record, folder)
    _call(executor, record, 'workspace.remove', {'path': folder['directory'], 'recursive': True})
    return folder['directory']


def folder_platform(record, folder):
    return 'windows' if remote_paths.is_windows_remote_path(folder['directory']) else 'linux'
