"""Read the legacy ASR import pointers for existing profiles."""
import re


def assets_directory(profile):
    return profile / 'model-assets' / 'haidass-asr'


def installed_directory(profile, kind):
    root = assets_directory(profile)
    try:
        sha = (root / (kind + '.txt')).read_text(encoding='ascii').strip()
        if re.fullmatch(r'[a-f0-9]{64}', sha):
            directory = root / kind / sha
            if directory.is_dir():
                return directory
    except (OSError, ValueError):
        pass
    return None


def installed(profile, kind):
    return installed_directory(profile, kind) is not None
