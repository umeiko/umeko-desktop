"""Local editorial cards; no birthdate, external service or predictive claims."""
from hashlib import sha256
from secrets import randbelow

SIGNLIST = ['白羊座', '金牛座', '双子座', '巨蟹座', '狮子座', '处女座', '天秤座', '天蝎座', '射手座', '摩羯座', '水瓶座', '双鱼座']
# Original editorial copy. The lot cadence is inspired by classical images,
# not presented as temple verses or literal hexagram readings:
# https://ctext.org/book-of-changes/jian5/zhs
# Tarot motifs follow the cards described by A. E. Waite with Pamela Colman Smith's art:
# https://commons.wikimedia.org/wiki/File:The_Pictorial_Key_to_the_Tarot.pdf
THEMES = [
    '晨星只照渡口，不照全程。先迈过脚边这一道浅水。',
    '弦月未满，恰有余白。今日不必把每一刻都许给旁人。',
    '雾里看山，最易认错来路。先问清所求，再寻去处。',
    '月落中庭，静处自有回声。不妨给自己留一盏茶的工夫。',
    '微光出窗，方有远人照见。把手头的新进展说给一位知音。',
    '疏星在天，灯下另有细影。落笔之前，回看最易略过的一处。',
    '天平不以满为贵。今日轻放一端，另一端才有分量。',
    '满盘纠结，未必处处都是结。沿着星线，只解最紧的一扣。',
    '长夜常有别径。可以探路，不必把所有行囊都带上。',
    '群星虽繁，行人只辨一星。先做手头最要紧的一件。',
    '月照两岸，各有明暗。换到对岸，再看原先过不去的那一处。',
    '念头如流星，未必都要追。记下它来过的方向，明日再看。',
]
TAROT = [
    ['节制 · XIV', '水在两盏之间往复，一足在岸，一足在水。今日的平衡不在静止，而在给两种节奏各留一步。'],
    ['星星 · XVII', '星悬高处，双壶一注清池，一润裸地。不妨把一点希望分给远方，也分给眼下能做的小事。'],
    ['隐士 · IX', '山巅举灯，灯中有星。它不照整座山，只照下一步。把喧声留在门外，再听一遍自己的答案。'],
]
LOTS = [
    ['上上签', '鹤过晴川云自开，晓光先到小舟来。', '解签：时机明朗，宜先行一件早有把握的事。'],
    ['大吉签', '春水一篙通旧浦，锦鳞随浪过朱门。', '解签：此前的准备已有着落，顺水推舟，不必再等万全。'],
    ['中吉签', '竹径苔痕深复浅，踏稳一阶又一阶。', '解签：此签贵在渐进。守住原有节奏，不必临时加码。'],
    ['小凶签', '薄雾藏桥灯在檐，且停半步听溪声。', '解签：眼下所见未全，宜缓决断，先核对一处遗漏。'],
]

SHORT_THEMES = (
    '晨星照渡', '弦月留白', '雾中问径', '清庭听月',
    '微光出窗', '灯下见微', '星衡知舍', '循星解结',
    '长夜有径', '认定一星', '月照两岸', '拾取流光',
)


def face(kind, index, day, sign):
    if kind == 'fortune':
        if sign not in SIGNLIST:
            return {}
        token = sha256((day + sign).encode()).digest()[0] % len(THEMES)
        return {'title': SHORT_THEMES[token], 'detail': sign + ' · 星笺：' + THEMES[token],
                'artKey': f'fortune-{token + 1:02d}'}
    if kind == 'tarot' and type(index) is int and 0 <= index < len(TAROT):
        title, detail = TAROT[index]
        return {'title': title, 'detail': detail, 'artKey': f'tarot-{index + 1:02d}'}
    if kind == 'draw' and type(index) is int and 0 <= index < len(LOTS):
        title, subtitle, detail = LOTS[index]
        return {'title': title, 'detail': subtitle + '\n' + detail, 'artKey': f'draw-{index + 1:02d}'}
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
