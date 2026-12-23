"""Bounded catalog/import jobs for independently configured global agents."""
from contextlib import contextmanager
import json
import re
import os
from pathlib import Path
import subprocess
from .skill_import import import_local
from .skill_import_paths import ImportDirectories, snapshot


def execute(request):
    context = request['context']
    def node(**action):
        env = dict(os.environ, PI_OFFLINE='1')
        env.pop('NODE_OPTIONS', None)
        env.pop('NODE_PATH', None)
        from .windows_job import run_managed
        result = run_managed([context['node'], str(Path(context['release']) / 'coordinator-skills.mjs')],
            input=json.dumps({**context, **action}), capture_output=True, text=True, encoding='utf-8',
            timeout=45, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        payload = json.loads(result.stdout)
        if result.returncode or not payload.get('ok'):
            raise ValueError(payload.get('error', 'Skill catalog failed'))
        return payload
    catalog = node()
    if request['operation'] == 'importSkills':
        destination = Path(context['coordinatorSkillRoots']['imported'])
        rows = [row for row in catalog['skills'] if row['source'] == 'imported']
        result = import_local(request['source'], destination, rows,
            lambda documents: node(action='validateText', documents=documents)['documents'], plan_store={})
        if result['errors']:
            raise ValueError('\n'.join(row['name'] + ': ' + row['error'] for row in result['errors'][:8]))
        if not result['imported']:
            raise ValueError('没有导入新 Skill；同名的已有 Skill 不会被覆盖')
        catalog = node()
        catalog['imported'] = result['imported']
    return catalog




def check_skill_path(roots, identifier):
    """Validate an already parsed coordinator ID without following directory links."""
    source, name = identifier.split(':', 1)
    root = Path(roots[source])
    folder = root / name
    file = folder / 'SKILL.md'
    if (name.startswith('.') or folder.parent != root or root.is_symlink() or folder.is_symlink()
            or file.is_symlink() or not file.is_file() or file.resolve().parent != root.resolve() / name
            or file.stat().st_size > 64 * 1024):
        raise ValueError('Skill 不存在或不可用，请先用 self_status 查看可选项')


def skill_document(name, description, content):
    """Encode a plain Pi Skill with validated name, description and Markdown body."""
    if (not re.fullmatch('[a-z0-9]+(?:-[a-z0-9]+)*', name) or len(name) > 64
            or re.fullmatch('con|prn|aux|nul|com[1-9]|lpt[1-9]', name)):
        raise ValueError('Skill 名称只能包含小写字母、数字和单个连字符，且不能是系统保留名')
    if '\x00' in description + content or len(description.encode('utf-16-le')) > 2048:
        raise ValueError('Skill 描述或内容无效')
    # JSON strings are valid YAML scalars. Do not interpolate untrusted frontmatter.
    header = f'---\nname: "{name}"\ndescription: {json.dumps(description, ensure_ascii=False)}\n---\n\n'
    data = (header + content + '\n').encode('utf-8')
    if len(data) > 64 * 1024:
        raise ValueError('SKILL.md 不能超过 64 KiB')
    return data


@contextmanager
def create_skill(roots, name, description, content):
    """Only publish a new, plain Pi Skill. Never overwrite, run scripts or accept a path."""
    data = skill_document(name, description, content)
    # Canonicalize the trusted profile prefix (e.g. macOS /var -> /private/var)
    # but let the importer check the agent and skills directories themselves.
    root = Path(roots['imported']).parent.parent.resolve() / 'agent' / 'skills'
    folder = root / name
    if (Path(roots['builtin']) / name).exists() or folder.exists():
        raise ValueError('同名 Skill 已存在，请使用 mount 或换一个名称')
    # Use the same pinned directories and exclusive writes as the Widget importer.
    # Keep them open until the profile is saved, so a failed save can roll back.
    with ImportDirectories(snapshot([root])) as directories:
        directories.directory(root, create=True)
        directories.mkdir(folder)
        try:
            directories.write(folder / 'SKILL.md', data)
            yield
        except Exception:
            directories.check_target(folder, directories.expected[folder])
            directories.remove(folder)
            raise
