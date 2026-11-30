"""Use the desktop's folder picker when a portable Linux Qt has no platform theme."""
from __future__ import annotations

import os
import shutil
import sys


def linux_folder_command(directory, title, *, x11_window=0):
    if not sys.platform.startswith('linux'):
        return []
    desktop = os.environ.get('XDG_CURRENT_DESKTOP', '').casefold().split(':')
    kde = any(name in ('kde', 'plasma') for name in desktop)
    tools = ('kdialog', 'zenity') if kde else ('zenity', 'kdialog')
    for tool in tools:
        executable = shutil.which(tool)
        if not executable:
            continue
        if tool == 'zenity':
            return [executable, '--file-selection', '--directory', '--modal', '--title=' + title,
                    '--filename=' + os.path.join(str(directory), '')]
        command = [executable, '--getexistingdirectory', str(directory), '--title', title]
        return command + (['--attach', str(x11_window)] if x11_window else [])
    return []
