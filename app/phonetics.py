"""Pronunciation shared by slash search and briefing review."""
import re


# Character ranges from pypinyin 0.55's RE_HANS. Importing its constants
# to test this would itself load both dictionaries.
_HAN = re.compile(
    r'[\u3007\u3400-\u4dbf\u4e00-\u9fff\ue815-\ue864\uf900-\ufaff'
    r'\U00020000-\U0002a6df\U0002a703-\U0002b73f\U0002b740-\U0002b81d'
    r'\U0002b825-\U0002bf6e\U0002c029-\U0002ce93\U0002d016\U0002d11b-\U0002ebd9'
    r'\U0002f80a-\U0002fa1f\U00030000-\U0003134a\U00031350-\U00032389]'
)


def pinyin_parts(text, *, errors=None):
    if not text:
        return []
    if text.isascii() or not _HAN.search(text):
        return [text] if errors is None else errors(text)

    # The import lock serializes first use across the UI and review workers.
    from pypinyin import Style, lazy_pinyin
    return lazy_pinyin(text, style=Style.NORMAL, errors='default' if errors is None else errors)
