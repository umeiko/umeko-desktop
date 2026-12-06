"""Desktop presentation policy, also readable before native browser libraries load."""
import json
import os
import sys
from pathlib import Path
from .data_location import resolve_data_location
from .platform_support import legacy_data_directory
from .subagent_admission import valid_subagent_limit

DEFAULTS = {'autoOpenSubmissions': True, 'webDisplay': 'embedded', 'chatWidthHints': True,
            'coworkEnabled': False, 'remoteWorkspaceEnabled': False,
            'disableDxgiVblankThread': False, 'powerShellEnabled': True, 'preferGitBash': False, 'gitBashPath': '',
            'subagentConcurrency': None, 'backgroundJobLogRetentionHours': 24, 'composerSuggestions': True,
            'showVoiceInputButton': True}


def normalize(value):
    value = value if isinstance(value, dict) else {}
    limit = value.get('subagentConcurrency')
    retention = value.get('backgroundJobLogRetentionHours')
    return {'autoOpenSubmissions': value.get('autoOpenSubmissions') if type(value.get('autoOpenSubmissions')) is bool else True,
            'webDisplay': value.get('webDisplay') if value.get('webDisplay') in ('embedded', 'external') else 'embedded',
            'chatWidthHints': value.get('chatWidthHints') if type(value.get('chatWidthHints')) is bool else True,
            'composerSuggestions': value.get('composerSuggestions') is not False,
            'showVoiceInputButton': value.get('showVoiceInputButton') is not False,
            'coworkEnabled': value.get('coworkEnabled') is True,
            'remoteWorkspaceEnabled': value.get('remoteWorkspaceEnabled') is True,
            'disableDxgiVblankThread': value.get('disableDxgiVblankThread') is True,
            'powerShellEnabled': value.get('powerShellEnabled') is not False,
            'preferGitBash': value.get('preferGitBash') is True,
            'gitBashPath': value['gitBashPath'].strip() if isinstance(value.get('gitBashPath'), str) else '',
            'subagentConcurrency': limit if valid_subagent_limit(limit) else None,
            'backgroundJobLogRetentionHours': 1 if type(retention) is int and retention == 1 else 24}


def validate_patch(value):
    if not isinstance(value, dict) or set(value) - DEFAULTS.keys():
        raise ValueError('Unknown Umeko Desktop setting')
    if 'autoOpenSubmissions' in value and type(value['autoOpenSubmissions']) is not bool:
        raise ValueError('autoOpenSubmissions must be boolean')
    if 'chatWidthHints' in value and type(value['chatWidthHints']) is not bool:
        raise ValueError('chatWidthHints must be boolean')
    for key in ('coworkEnabled', 'remoteWorkspaceEnabled', 'disableDxgiVblankThread',
                'powerShellEnabled', 'preferGitBash', 'composerSuggestions', 'showVoiceInputButton'):
        if key in value and type(value[key]) is not bool:
            raise ValueError(key + ' must be boolean')
    if 'webDisplay' in value and value['webDisplay'] not in ('embedded', 'external'):
        raise ValueError('webDisplay must be embedded or external')
    if 'gitBashPath' in value and (not isinstance(value['gitBashPath'], str) or '\0' in value['gitBashPath']):
        raise ValueError('Invalid Git Bash path')
    if 'subagentConcurrency' in value and not valid_subagent_limit(value['subagentConcurrency']):
        raise ValueError('子智能体并发上限须为可精确表示的正整数，或设为不限 / Subagent concurrency must be a positive safe integer or unlimited')
    if 'backgroundJobLogRetentionHours' in value:
        hours = value['backgroundJobLogRetentionHours']
        if type(hours) is not int or hours not in (1, 24):
            raise ValueError('Background job log retention must be 1 or 24 hours')
    return value


def startup_settings(location=None):
    location = location or resolve_data_location()
    paths = [location.directory]
    if (location.directory == location.anchor and location.unavailable is None
            and not os.environ.get('UMEKO_DATA_DIR')):
        paths.append(legacy_data_directory())
    for directory in paths:
        path = directory / 'settings.json'
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            return normalize(data.get('desktop'))
        except (OSError, ValueError, AttributeError):
            return dict(DEFAULTS)
    return dict(DEFAULTS)


def configure_graphics(settings):
    # Qt reads this when it first creates its DXGI vblank service (issue #198).
    if sys.platform == 'win32' and settings['disableDxgiVblankThread']:
        os.environ['QT_D3D_NO_VBLANK_THREAD'] = '1'
