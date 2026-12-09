"""Reuse prior Study Buddy installations when the managed asset is absent."""

import platform
import sys

HYPERFRAMES_FOLDERS = ('hyperframes', 'hyperframes-cli', 'hyperframes-registry')
HYPERFRAMES_VERSION = '0.10.17'


def installed_hyperframes(library):
    install = library / ('hyperframes-' + HYPERFRAMES_VERSION)
    skills = [install / name / 'SKILL.md' for name in HYPERFRAMES_FOLDERS]
    launcher = install / 'hyperframes/scripts/plugin-cli.mjs'
    if not all(path.is_file() and path.resolve() == path for path in [*skills, launcher]):
        return {}
    return {'installed': True, 'version': HYPERFRAMES_VERSION, 'launcher': str(launcher),
            'skills': [str(path) for path in skills], 'cacheDir': str(library / 'runtime-cache')}


def hyperframes_supported():
    return sys.platform == 'win32' and platform.machine().lower() in ('amd64', 'x86_64')
