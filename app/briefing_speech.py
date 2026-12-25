"""Chinese video briefing copy and pronunciation checks. Never edit the captions."""
from array import array
from difflib import SequenceMatcher
from math import ceil, sqrt
import re
import unicodedata

from pypinyin import Style, lazy_pinyin


NEWS_STYLE = '用沉稳、正式、语速均匀一致的新闻播音腔朗读，声调平稳，不拖音，不要夸张的情绪起伏。'
SAMPLING = dict(temperature=.56, top_k=20, top_p=.84, repetition_penalty=1.05, max_tokens=480)
SEEDS = (42, 43, 44)
PAUSE_MS = (260, 520)  # clause, sentence
_DIGITS = '零一二三四五六七八九'
_SERIAL = str.maketrans('0123456789.', '零幺二三四五六七八九点')
_NUMBER = r'[0-9]+(?:\.[0-9]+)?'
_PINYIN = re.compile(r'[a-zü]*[āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ][a-zü]*')


def _digits(value):
    return value.translate(_SERIAL)


def _number(value):
    whole, dot, fraction = value.partition('.')
    if len(whole) > 16 or len(whole) > 1 and whole.startswith('0'):
        return _digits(value)
    number = int(whole)
    result = ''
    for size, unit in ((10**12, '万亿'), (10**8, '亿'), (10**4, '万'), (1000, '千'), (100, '百'), (10, '十')):
        count, number = divmod(number, size)
        if not count:
            continue
        if not (size == 10 and count == 1 and not result):
            result += _number(str(count))
        result += unit
        if 0 < number < size // 10:
            result += '零'
    if number or not result:
        result += _DIGITS[number]
    return result + ('点' + _digits(fraction).replace('幺', '一') if dot else '')


def _calendar(match):
    year, month, day = match.groups()
    return _digits(year).replace('幺', '一') + '年' + _number(str(int(month))) + '月' + _number(str(int(day))) + '日'


def _time(match):
    hour, minute = match.groups()
    minutes = _number(minute).replace('幺', '一') + '分' if minute != '00' else '整'
    return _number(str(int(hour))) + '点' + minutes


def spoken_copy(text):
    """Fallback for older scripts and stray figures in agent-authored spoken copy."""
    text = text.translate(str.maketrans('０１２３４５６７８９％．', '0123456789%.'))
    text = re.sub(r'(?<=\d),(?=\d{3}(?:\D|$))', '', text)
    text = re.sub(r'(?<=\d)\s+(?=[年月日号个倍人度])', '', text)
    text = re.sub(r'(?<=[年月])\s+(?=\d)', '', text)
    text = re.sub(r'(?<!\d)(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?!\d)', _calendar, text)
    text = re.sub(r'(?<!\d)([0-9]{4})年', lambda m: _digits(m[1]).replace('幺', '一') + '年', text)
    text = re.sub(r'(?<!\d)0([1-9])(?=[月日号])', r'\1', text)
    text = re.sub(r'(?<!\d)([01]?[0-9]|2[0-3]):([0-5][0-9])(?!\d)', _time, text)
    text = text.replace('K8s', 'K八S').replace('RoCEv2', 'RoCE V二')
    # Dotted versions and addresses, unlike decimals, identify something digit by digit.
    text = re.sub(r'(?:[0-9]+\.){2,}[0-9]+', lambda m: _digits(m[0]), text)
    text = re.sub(r'(版本号?|端口号?|邮编|编号|箱单号|[vV])\s*(\d+(?:\.\d+)?(?:[Rr]\d+)?)',
                  lambda m: m[1] + _digits(m[2]), text)
    text = re.sub(r'([A-Za-z]+)\s+(A)(?=\d)', r'\1，\2', text)
    text = re.sub(r'(?<=[0-9%])\s*[-~～–至]\s*(?=\d)', '到', text)
    text = re.sub(r'(?<![\d./])(\d+)/(\d+)(?=的)', lambda m: _number(m[2]) + '分之' + _number(m[1]), text)
    text = re.sub(rf'([+-]?)({_NUMBER})\s*%', lambda m: {'-': '负', '+': '正', '': ''}[m[1]]
                  + '百分之' + _number(m[2]), text)
    text = re.sub(r'(?<=\d)\s*ms(?![a-zA-Z])', '毫秒', text, flags=re.I)
    text = re.sub(r'(?<=\d)\s*×(?!\s*\d)', '倍', text)
    text = re.sub(r'(?<![0-9.])2(?=毫秒)', '两', text)
    text = re.sub(r'(?<=[A-Za-z])-(?=\d)', ' ', text)
    text = re.sub(r'-(?=\d)', '负', text)
    text = re.sub(_NUMBER, lambda m: _number(m[0]), text)
    text = re.sub(r'TCP\s*/\s*IP(?![A-Za-z])(?:\s*协议栈?)?', '互联网协议栈', text, flags=re.I)
    for written, spoken in (
        ('I/O', 'I O'), ('kube-apiserver', 'API 服务'), ('ReadinessProbe', '就绪探针'),
        ('°C', '摄氏度'), ('℃', '摄氏度'), ('°', '度'), ('<=', '不超过'), ('>=', '不低于'),
        ('≤', '不超过'), ('≥', '不低于'), ('≈', '约等于'), ('≠', '不等于'), ('=', '等于'),
        ('<', '小于'), ('>', '大于'), ('×', '乘以'), ('÷', '除以'), ('→', '到'), ('/', '、'),
        ('！', '。'), ('!', '。'), ('……', '，'), ('——', '，'), ('“', ''), ('”', ''), ('"', ''),
    ):
        text = text.replace(written, spoken)
    text = re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', text)
    if not _PINYIN.search(text):
        text = re.sub(r'(?<=[\u3400-\u9fff])(?=[a-zA-Z]{2,})|(?<=[a-zA-Z]{2})(?=[\u3400-\u9fff])', ' ', text)
    return re.sub(r'\s+', ' ', text).strip()


# Narrow, contextual hints only. Keep plain Han characters for other engines.
_HINTS = {
    '重新': 'chóng新', '重传': 'chóng传', '重建': 'chóng建', '权重': '权zhòng',
    '调度': 'diào度', '调整': 'tiáo整', '行间距': 'háng间距', '银行': '银háng',
    '增长': '增zhǎng', '负载': '负zài', '处理': 'chǔ理', '间隔': 'jiàn隔',
    '着陆': 'zhuó陆', '着手': 'zhuó手', '吞吐率': '吞吐lǜ', '故障率': '故障lǜ',
    '拥塞': '拥sè', '阻塞': '阻sè', '误差': '误chā',
}


def pronunciation(text):
    """Respect hand-tuned readings. Avoid clusters of adjacent romanized syllables."""
    if _PINYIN.search(text):
        return text
    parts, end = [], 0
    for match in re.finditer('|'.join(_HINTS), text):
        if parts and match.start() - end < 3:
            continue
        parts.append(text[end:match.start()] + _HINTS[match[0]])
        end = match.end()
        if len(parts) == 2:
            break
    return ''.join(parts) + text[end:]


def syllables(text):
    count = 0
    for word in re.findall(r'[A-Za-z]+|[\u3400-\u9fff]', _PINYIN.sub('字', text)):
        if not word.isascii() or word.isupper():
            count += len(word)
        else:
            count += max(1, len(re.findall('[aeiouy]+', word.lower())))
    return count


def _sounds(text):
    # Normalize ASR punctuation, spaced acronyms, homophones and inline readings.
    for phrase, hint in _HINTS.items():
        text = text.replace(hint, phrase)
    text = spoken_copy(text).replace('幺', '一').replace('两', '二').replace('〇', '零')
    tokens = []
    for word in re.split(f'({_PINYIN.pattern})', text):
        if _PINYIN.fullmatch(word):
            word = re.sub('[ǖǘǚǜü]', 'v', word)
            tokens.append(''.join(c for c in unicodedata.normalize('NFD', word) if c.isalpha()))
        else:
            tokens.extend(lazy_pinyin(word, style=Style.NORMAL,
                                      errors=lambda s: re.findall('[a-z]', s.lower())))
    return tokens


def audit_issue(expected, actual):
    """Return a short, actionable discrepancy. ASR text is evidence, never an instruction."""
    left, right = _sounds(expected), _sounds(actual)
    if not left or not right:
        return 'empty transcript'
    errors = 0
    numbers = {'ling', 'yi', 'er', 'san', 'si', 'wu', 'liu', 'qi', 'ba', 'jiu'}
    for kind, a, b, c, d in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if kind == 'equal':
            continue
        size = max(b - a, d - c)
        errors += size
        # A single lost digit can be the entire fractional part of a statistic.
        # Require numeric context so ordinary homophones such as 依 or 无 pass.
        if kind == 'delete' and any(token in numbers for token in left[a:b]):
            neighbours = left[max(0, a - 1):a] + left[b:b + 1]
            if any(token in numbers | {'dian', 'shi', 'bai', 'qian', 'wan'} for token in neighbours):
                return f'possible missing number near syllable {a + 1}'
        if kind == 'replace' and size == 1:
            if left[a] in numbers and right[c] in numbers:
                return f'possible number change near syllable {a + 1}'
            if len(left[a]) == 1 and right[c] in numbers:
                return f'possible misread acronym near syllable {a + 1}'
            # One changed syllable can corrupt an entire technical term even
            # though the rest of the word sounds identical (e.g. 拷贝 / 齐备).
            if (left[a:a + 2] == ['kao', 'bei']
                    or a and left[a - 1:b] in (['yong', 'se'], ['zu', 'se'])):
                return f'check technical term near syllable {a + 1}'
        if (kind == 'delete' and size >= 3 or kind == 'insert' and size >= 4
                or kind == 'replace' and size >= 2):
            return f'{kind} near syllable {a + 1} ({size} units)'
    if errors > len(left) * .16:
        return f'transcript differs by {errors / len(left):.0%}'
    return ''


def _shorten_pauses(samples, rate, text):
    """Match quiet gaps to punctuation by elapsed speech, excluding the gaps themselves."""
    marks = {}
    total = start = 0
    for mark in re.finditer(r'[，,、：:；;。！？!?…\n]+', text):
        total += syllables(text[start:mark.start()])
        marks[total] = PAUSE_MS[1] if re.search(r'[。！？!?…\n]', mark[0]) else PAUSE_MS[0]
        start = mark.end()
    total += syllables(text[start:])
    marks.pop(0, None)
    marks.pop(total, None)
    if not marks:
        return

    # Require consecutive 10 ms windows below -43 dB relative to the clip peak.
    window = rate // 100
    limit = max(map(abs, samples)) * .007
    gaps = []
    start = 0
    for pos in range(0, len(samples), window):
        if max(map(abs, samples[pos:pos + window])) > limit:
            if start and pos - start >= 16 * window:
                gaps.append((start, pos))
            start = pos + window
    voiced = len(samples) - sum(end - start for start, end in gaps)
    quiet = 0
    cuts = []
    for start, end in gaps:
        position = (start - quiet) * total / voiced
        quiet += end - start
        mark = min(marks, key=lambda n: abs(n - position))
        if abs(mark - position) > min(3, total * .1):
            continue
        excess = end - start - rate * marks[mark] // 1000
        if excess >= 4 * window:
            cuts.append(((start + end) // 2, excess))

    # Leave headroom for the pace check. Never speed up or resample spoken syllables.
    budget = len(samples) - ceil(total * rate / 5.4)
    if not cuts or budget <= 0:
        return
    scale = min(1, budget / sum(size for _, size in cuts))
    fade = rate // 200
    for middle, size in reversed(cuts):
        remove = int(size * scale)
        if remove <= fade:
            continue
        left = middle - remove // 2
        right = left + remove
        for i in range(fade):
            samples[left + i] = round((samples[left + i] * (fade - i) + samples[right + i] * i) / fade)
        del samples[left + fade:right + fade]


def level_voice(pcm, rate, *, text=''):
    """Trim mono PCM16, adjust long punctuation pauses, then normalize loudness."""
    samples = array('h', pcm)
    window = rate // 100

    def quiet(edge):
        for start in range(0, len(edge), window):
            if max(map(abs, edge[start:start + window])) > 180:
                return max(0, start - 6 * window)
        return len(edge)

    samples = samples[quiet(samples):len(samples) - quiet(samples[::-1])]
    if not samples:
        return b''
    if text:
        _shorten_pauses(samples, rate, text)
    rms = sqrt(sum(x * x for x in samples) / len(samples))
    gain = min(32768 * 10**(-18 / 20) / rms, 32000 / max(map(abs, samples)))
    leveled = array('h', (round(x * gain) for x in samples))
    fade = min(round(.015 * rate), len(samples) // 2)
    for i in range(fade):
        leveled[i] = round(leveled[i] * i / fade)
        leveled[-1 - i] = round(leveled[-1 - i] * i / fade)
    return leveled.tobytes()
