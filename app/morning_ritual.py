"""Local editorial cards; no birthdate, external service or predictive claims."""
from hashlib import sha256
from secrets import randbelow

SIGNLIST = ['白羊座', '金牛座', '双子座', '巨蟹座', '狮子座', '处女座', '天秤座', '天蝎座', '射手座', '摩羯座', '水瓶座', '双鱼座']
THEMES = ['把第一步变小', '留点缓冲，不用一次做完', '先把问题说清，再找答案', '给自己留一点安静时间', '把进展讲给能帮你的人听', '先检查最容易遗漏的一步', '比较取舍，不追求面面俱到', '先解决卡住进度的一个点', '先试一条新路，不急着下注', '按优先级做完手边一件事', '换一个角度看同一个问题', '把灵感记下，稍后再决定']
TAROT = [['节制 · XIV', '不同节奏也能找到平衡。今天哪一件事值得放慢一点？'], ['星星 · XVII', '先给自己留一点希望。哪一件小事能让你重新看到方向？'], ['隐士 · IX', '给自己留一段安静时间。你最想独立想清楚什么？']]
LOTS = [['上上签', '顺风开篇', '先做最重要的小事，趁思路清楚把它落地。'], ['大吉签', '水到渠成', '挑一件准备好的事开始，比再做一轮计划更有用。'], ['中吉签', '稳步前行', '节奏平稳，按原计划完成一件，比临时加码更合适。'], ['小凶签', '慢一步无妨', '留点余量，先复核一处容易忽略的小细节。']]

SHORT_THEMES = (
    '拆小第一步', '留点缓冲', '先说清问题', '给自己留白',
    '让进展可见', '先查易漏项', '敢做取舍', '先解一卡点',
    '试条新路', '先做要紧事', '换个角度', '先记下灵感',
)


def face(kind, index, day, sign):
    if kind == 'fortune':
        if sign not in SIGNLIST:
            return {}
        token = sha256((day + sign).encode()).digest()[0] % len(THEMES)
        return {'title': SHORT_THEMES[token], 'detail': sign + ' · 今日寄语：' + THEMES[token],
                'artKey': f'fortune-{token + 1:02d}'}
    if kind == 'tarot' and type(index) is int and 0 <= index < len(TAROT):
        title, detail = TAROT[index]
        return {'title': title, 'detail': detail, 'artKey': f'tarot-{index + 1:02d}'}
    if kind == 'draw' and type(index) is int and 0 <= index < len(LOTS):
        title, subtitle, detail = LOTS[index]
        return {'title': title, 'detail': subtitle + '。' + detail, 'artKey': f'draw-{index + 1:02d}'}
    return {}


def reveal(kind, day, sign, saved):
    if kind == 'fortune':
        return None if sign not in SIGNLIST else saved.setdefault(kind, True)
    cards = {'tarot': TAROT, 'draw': LOTS}.get(kind)
    if not cards:
        raise ValueError('Unknown card')
    old = saved.get(kind)
    if type(old) is not int or not 0 <= old < len(cards):
        saved[kind] = randbelow(len(cards))
    return saved[kind]
