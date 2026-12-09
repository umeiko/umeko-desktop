"""Read the legacy ASR import pointers for existing profiles."""
import re


def assets_directory(profile):
    return profile / 'model-assets' / 'haidass-asr'


def installed(profile, kind):
    root = assets_directory(profile)
    try:
        sha = (root / (kind + '.txt')).read_text(encoding='ascii').strip()
        return bool(re.fullmatch(r'[a-f0-9]{64}', sha) and (root / kind / sha).is_dir())
    except (OSError, ValueError):
        return False
