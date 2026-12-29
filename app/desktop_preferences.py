"""Desktop presentation policy, also readable before native browser libraries load."""
import json
import os
import re
import sys
from pathlib import Path
from .data_location import resolve_data_location
from .platform_support import legacy_data_directory
from .subagent_admission import valid_subagent_limit

COMPLETION_SOUND_PRESETS = ('beep', 'chime', 'bell', 'smile')
COMPLETION_SOUND_CHOICES = (*COMPLETION_SOUND_PRESETS, 'custom')
# What Enter does while a task runs: after the current tool round, now, or after the task.
RUNNING_INPUT_DELIVERY = ('afterTools', 'sendNow', 'afterTask')
DEFAULTS = {'autoOpenSubmissions': True, 'autoResumeInterruptedTasks': True, 'webDisplay': 'embedded', 'chatWidthHints': True,
            'computerUseEnabled': True, 'computerUseAutoApprove': False,
            'browserUseEnabled': True, 'browserUseReadOnly': False,
            'workbenchEnabled': False, 'coworkEnabled': True, 'remoteWorkspaceEnabled': True,
            'externalPiEnabled': False, 'externalPiPath': '',
            'powerShellEnabled': True, 'preferGitBash': False, 'gitBashPath': '',
            'subagentConcurrency': None, 'backgroundJobLogRetentionHours': 24,
            'composerSuggestions': True, 'autoTitleEnabled': True,
            'runningInputDelivery': 'afterTask',
            'showVoiceInputButton': True, 'quickWakeEnabled': True, 'voiceInputShortcut': 'RightAlt',
            'taskCompletionSoundEnabled': False, 'taskCompletionSound': COMPLETION_SOUND_PRESETS[0],
            'taskCompletionSoundFile': '', 'databaseDefaultEnabled': True,
            'databaseGuideDismissed': False, 'databaseFirstSuccess': False, 'soundVolume': 70}


def valid_voice_shortcut(value):
    """One Qt portable chord. Never intercept normal typing, editing or app shortcuts."""
    if value == 'RightAlt':
        return True
    if not isinstance(value, str) or not re.fullmatch(
            r'(?:Meta\+)?(?:Ctrl\+)?(?:Alt\+)?(?:Shift\+)?(F(?:[1-9]|1\d|2[0-4])|[A-Z0-9]|Space)', value):
        return False
    modifiers, _, key = value.rpartition('+')
    if modifiers in ('', 'Shift') and not re.fullmatch(r'F\d+', key):
        return False
    return value not in {
        'F2', 'Alt+F4', 'Alt+Space', 'Ctrl+0', 'Ctrl+A', 'Ctrl+B', 'Ctrl+C',
        'Ctrl+F', 'Ctrl+K', 'Ctrl+N', 'Ctrl+Q', 'Ctrl+S', 'Ctrl+V', 'Ctrl+W', 'Ctrl+X',
        'Ctrl+Y', 'Ctrl+Z', 'Ctrl+Shift+V', 'Ctrl+Shift+Z',
    }


def custom_completion_sound_file(value):
    if isinstance(value, str) and re.fullmatch(r'[0-9a-f]{32}/[^/\\:\x00]+\.(?:mp3|wav)', value, re.IGNORECASE):
        return value
    return ''


def normalize(value):
    value = value if isinstance(value, dict) else {}
    limit = value.get('subagentConcurrency')
    retention = value.get('backgroundJobLogRetentionHours')
    sound = value.get('taskCompletionSound')
    volume = value.get('soundVolume')
    return {'autoOpenSubmissions': value.get('autoOpenSubmissions') if type(value.get('autoOpenSubmissions')) is bool else True,
            'autoResumeInterruptedTasks': value.get('autoResumeInterruptedTasks') if type(value.get('autoResumeInterruptedTasks')) is bool else True,
            'webDisplay': value.get('webDisplay') if value.get('webDisplay') in ('embedded', 'external') else 'embedded',
            'chatWidthHints': value.get('chatWidthHints') if type(value.get('chatWidthHints')) is bool else True,
            'composerSuggestions': value.get('composerSuggestions') is not False,
            'autoTitleEnabled': value.get('autoTitleEnabled') is not False,
            'runningInputDelivery': value.get('runningInputDelivery') if value.get('runningInputDelivery') in RUNNING_INPUT_DELIVERY else 'afterTask',
            'showVoiceInputButton': value.get('showVoiceInputButton') is not False,
            'quickWakeEnabled': value.get('quickWakeEnabled') is not False,
            'voiceInputShortcut': (value['voiceInputShortcut'] if valid_voice_shortcut(value.get('voiceInputShortcut'))
                                   else DEFAULTS['voiceInputShortcut']),
            'taskCompletionSoundEnabled': value.get('taskCompletionSoundEnabled') is True,
            'taskCompletionSound': sound if sound in COMPLETION_SOUND_CHOICES else DEFAULTS['taskCompletionSound'],
            'taskCompletionSoundFile': custom_completion_sound_file(value.get('taskCompletionSoundFile')),
            'soundVolume': volume if type(volume) is int and 0 <= volume <= 100 else DEFAULTS['soundVolume'],
            'workbenchEnabled': value.get('workbenchEnabled') is True,
            'coworkEnabled': value.get('coworkEnabled') is not False,
            'computerUseEnabled': value.get('computerUseEnabled') is not False,
            'computerUseAutoApprove': value.get('computerUseAutoApprove') is True,
            'browserUseEnabled': value.get('browserUseEnabled') is not False,
            'browserUseReadOnly': value.get('browserUseReadOnly') is True,
            'remoteWorkspaceEnabled': value.get('remoteWorkspaceEnabled') is not False,
            'externalPiEnabled': value.get('externalPiEnabled') is True,
            'externalPiPath': value['externalPiPath'].strip() if isinstance(value.get('externalPiPath'), str) else '',
            'powerShellEnabled': value.get('powerShellEnabled') is not False,
            'preferGitBash': value.get('preferGitBash') is True,
            'gitBashPath': value['gitBashPath'].strip() if isinstance(value.get('gitBashPath'), str) else '',
            'subagentConcurrency': limit if valid_subagent_limit(limit) else None,
            'backgroundJobLogRetentionHours': 1 if type(retention) is int and retention == 1 else 24,
            'databaseDefaultEnabled': value.get('databaseDefaultEnabled') is not False,
            'databaseGuideDismissed': value.get('databaseGuideDismissed') is True,
            'databaseFirstSuccess': value.get('databaseFirstSuccess') is True}


def validate_patch(value):
    if isinstance(value, dict) and 'agent' in value:
        from .compaction_policy import validate
        if not isinstance(value['agent'], dict) or set(value['agent']) != {'compaction'}:
            raise ValueError('Expected agent.compaction')
        validate(value['agent']['compaction'])
    if not isinstance(value, dict) or set(value) - DEFAULTS.keys() - {'agent'} or 'taskCompletionSoundFile' in value:
        raise ValueError('Unknown Umeko Desktop setting')
    if 'autoOpenSubmissions' in value and type(value['autoOpenSubmissions']) is not bool:
        raise ValueError('autoOpenSubmissions must be boolean')
    if 'autoResumeInterruptedTasks' in value and type(value['autoResumeInterruptedTasks']) is not bool:
        raise ValueError('autoResumeInterruptedTasks must be boolean')
    if 'chatWidthHints' in value and type(value['chatWidthHints']) is not bool:
        raise ValueError('chatWidthHints must be boolean')
    for key in ('computerUseEnabled', 'computerUseAutoApprove', 'browserUseEnabled', 'browserUseReadOnly',
                'workbenchEnabled', 'coworkEnabled', 'remoteWorkspaceEnabled', 'externalPiEnabled', 'powerShellEnabled',
                'preferGitBash', 'composerSuggestions', 'autoTitleEnabled', 'showVoiceInputButton', 'quickWakeEnabled',
                'taskCompletionSoundEnabled', 'databaseDefaultEnabled',
                'databaseGuideDismissed', 'databaseFirstSuccess'):
        if key in value and type(value[key]) is not bool:
            raise ValueError(key + ' must be boolean')
    if 'webDisplay' in value and value['webDisplay'] not in ('embedded', 'external'):
        raise ValueError('webDisplay must be embedded or external')
    if 'runningInputDelivery' in value and value['runningInputDelivery'] not in RUNNING_INPUT_DELIVERY:
        raise ValueError('runningInputDelivery must be afterTools, sendNow or afterTask')
    if 'taskCompletionSound' in value and value['taskCompletionSound'] not in COMPLETION_SOUND_CHOICES:
        raise ValueError('Unknown task completion sound')
    if 'soundVolume' in value:
        volume = value['soundVolume']
        if type(volume) is not int or not 0 <= volume <= 100:
            raise ValueError('soundVolume must be an integer between 0 and 100')
    if 'voiceInputShortcut' in value and not valid_voice_shortcut(value['voiceInputShortcut']):
        raise ValueError('请选择未占用的组合键或功能键')
    if 'gitBashPath' in value and (not isinstance(value['gitBashPath'], str) or '\0' in value['gitBashPath']):
        raise ValueError('Invalid Git Bash path')
    if 'externalPiPath' in value and (not isinstance(value['externalPiPath'], str) or '\0' in value['externalPiPath']):
        raise ValueError('Invalid External Pi path')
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
    # Qt reads QSG_RENDER_LOOP before it shows the first Qt Quick window. On Windows, Umeko renders
    # Qt Quick on the GUI thread: after a quick session lock and unlock, some Direct3D 11 drivers keep
    # the scene-graph render thread blocked, and the GUI thread waits for it (issue #297).
    # An empty value counts as unset; a non-empty value from the environment wins.
    if sys.platform == 'win32' and not os.environ.get('QSG_RENDER_LOOP'):
        os.environ['QSG_RENDER_LOOP'] = 'basic'
    return os.environ.get('QSG_RENDER_LOOP', '')
