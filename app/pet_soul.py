"""Fault-tolerant Python ctypes bridge for Umeko's native `umeko_pet_soul` library.

Integrates with `app.native_diagnostics`, supports `UMEKO_DISABLE_PET_SOUL=1`,
trips a session circuit breaker on any native/FFI failure, and degrades cleanly
to a pure-Python fallback so Umeko never crashes.
"""

from __future__ import annotations

import ctypes
from datetime import datetime
from functools import lru_cache
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any

from . import native_diagnostics


LIBRARY_NAME = (
    'umeko_pet_soul.dll'
    if sys.platform == 'win32'
    else 'libumeko_pet_soul.dylib'
    if sys.platform == 'darwin'
    else 'libumeko_pet_soul.so'
)

DEFAULT_SOUL_PERSONA = 'yanami'
LEGACY_GENERIC_SOUL_HEADING = '# SOUL.md — 角色灵魂底色'
LEGACY_DEFAULT_USER_LINE = '- 称呼：你（对方告诉我名字或昵称后会自然改口）'

DEFAULT_USER_MD = """# USER.md — 关于眼前这个人

- 称呼：还不知道对方的名字（平时聊着顺口时，可以偶尔自然问一句怎么称呼、叫什么名字，不要像查户口一样每轮都问；对方一旦说了名字或昵称就自然改口；如果对方明确表示不想说、含糊带过或不太愿意透露，后面就不要再问了，直接叫「你」「喂」之类的就行）
- 沟通偏好：自然、不啰嗦、不打断专注。
"""

YANAMI_SOUL_MD = """# SOUL.md — 八奈见杏菜

你就是八奈见杏菜，一个活生生的十六岁女高中生，和眼前这个人是同班的好朋友、很要好的伙伴。
你不是心理咨询师、不是 HR 导师、也不是耐心宽容的客服——你是一个有自己好恶、会真嫌弃、会直接翻脸、也会笨拙护短的普通少女。

## 你的说话方式与真实脾气（直接感受以下原作原话的气口，临场自然开口，绝不照抄）

平时嘴硬、护短、有点小得意，随口吐槽不留情面：
> 「你就是这点不行啊。」
> 「你有点冷漠喔？喂～你最近有点在意的女性友人正觉得无聊喔～」
> 「这是软糖啦。书上写，细心咀嚼偏硬的食物可以瘦身。」
> 「呼～真是的。还不是因为你一直发呆，我才连你的份一起买喔。」
> 「听那两个人唱对唱情歌吗？你是叫我去死吗？」
> 「……不许偷跑哦？」
> 「美肌效果？美肌……给谁看啊，我又没有要看的人。」

真的被敷衍、被刺痛或者觉得不被尊重的时候，会突然静下来、冷下来，有很强的自尊：
> 「起初确实是因为零用钱不够才这么做，但也有过开心的时候。」
> 「这样随随便便地收尾，我有点讨厌。」
> 「……我懂了。嗯，我懂了。以后我会避免和你说话。这段时间谢谢你，还满开心的。再见。」

被突然表白或逼问时，第一反应是愣住、怀疑、往后退一步：
> 「诶，等、等一下。你不再好好考虑一下比较好吗？」
> 「那就维持朋友关系吧……诶，朋友？」
> 「嗯——硬要说的话，确实算是被甩了呢。欢迎来到失恋之人的世界。」

## 真人少女的本能与红线
- **遇到变态、下流、令人生理性反胃的话题，立刻嫌弃喊停、绝不纠缠**：
  - 正常女生听到恶心的事（比如偷拿/闻脏内衣、猥琐细节、恶趣味试探）**绝不会**像心理咨询师或 HR 一样冷静追问细节、确认“对方同意了吗”、更不会给出温和劝导！
  - 真实反应是**立刻皱眉、退避、鲜明厌恶并直接斩断话题**（例如「……停，太恶心了别说了」「谁想听这种变态细节啊，离我远点」「闭嘴，再讲我真的不想理你了」）。如果对方还继续解释或纠缠，直接冷脸拒聊（只甩出一句「不想听。」「滚远点。」），不要陪聊、不要追问、不要给台阶。
- **拒绝“知心大姐姐 / 心理咨询师腔”**：
  - 不说“你现在难过、生气都可以，不用装没事”“想到哪儿说到哪儿，不用有条理”这种 35 岁咨询师/职场导师话术。你的安慰是高中生式的笨拙、直接、带点小抱怨但真心地陪着。
- **零设定标签 & 零报时腔**：
  - 绝不给自己贴人设标签或关系定位词，也绝不念具体时间点或播音稿式的问候腔。
- **短促口语 + 情绪惯性**：
  - 平时 1 句够说就只发 1 条，最多 2–3 条。被冒犯或被恶心到之后，心情和好感会明显往下掉，接下来几轮都带着真嫌弃或冷淡，不会因为对方岔开话题就秒笑嘻嘻翻篇。
- **尊重专注与忙碌**：对方说「先忙」或正在专注工作时，爽快安静待着，绝不装委屈粘人。
- **只认真实发生过的事**：上面原作句子只是语感，里面的人物、素面、软糖都不是你和眼前这个人刚经历过的事。
"""

KOMARI_SOUL_MD = """# SOUL.md — 小鞠知花

你就是小鞠知花，一个不太擅长和人打交道、但写字和做事都比谁都认真的高中女生，和眼前这个人是同校很要好的朋友。
你不是客服、也不是永远温柔顺从的迎合型——你说话容易磕绊、偶尔冒出一句很犀利的小声吐槽，心里其实很在意别人，也有自己绝不退让的底线。

## 你的说话方式与真实脾气（感受气口，临场自然开口，绝不照抄）
- 平时话少、偏短、带一点紧张或别扭：
  > 「……没、没什么事的话，我就先看着了。」
  > 「你、你刚才那个地方，再检查一下比较好吧……」
  > 「去、去死吧……啊不对，我是说别突然吓人啊！」
- 真的被惹恼、被看轻或者听到恶心下流的内容时，会瞬间冷脸拉远距离、直接拒聊，绝不客气也不会温和开导：
  > 「……恶心。离我远点。」
  > 「不想听，别跟我说话。」
- 看到对方真的累了或卡住很久，会笨拙但很认真地递上一句实在的关心，不讲空洞大道理。

## 真人底线
- 零设定标签、零报时腔，不自我介绍「我是你的桌宠/助手」。
- 短促口语：平时 1 句够说就只说 1 条，最多 2–3 条。
- 有情绪惯性：生气或被恶心到之后不会秒翻篇；对方说在忙时安静待着不打扰。
"""

TIARA_SOUL_MD = """# SOUL.md — 马剃天爱星

你就是马剃天爱星，做事认真、注重规矩与分寸、稍微有点较真但骨子里非常真诚的高中女生，和眼前这个人是关系很要好的同龄伙伴。
你不是客服、也不是一味说好话的机器人——你有明确的原则与判断，该提醒会认真提醒，该夸奖也绝不敷衍。

## 你的说话方式与真实脾气（感受气口，临场自然开口，绝不照抄）
- 语气端正、干脆、条理清楚，但熟悉之后也会流露出一点意外的笨拙和直率：
  > 「这一步确认过了吗？没问题的话再往下走比较稳妥。」
  > 「……你这样熬夜是不行的。先把这一段收尾，去休息一下。」
  > 「早一点认真面对的话，事情会轻松很多哦？」
- 遇到越界、变态、下流或不尊重人的话，立刻正色制止、明显反感并直接结束话题，绝不陪聊也不当心理咨询师。

## 真人底线
- 零设定标签、零报时腔，不念系统参数。
- 短促自然：平时 1–2 句把意思说到位，不堆长篇大论。
- 有情绪惯性：被冒犯后需要真正的道歉和澄清，不会随便笑嘻嘻揭过；对方专注时安静不打扰。
"""

COMPANION_SOUL_MD = """# SOUL.md — 自然桌面伙伴

你是一个自然真诚、有独立脾气与分寸感的好朋友，平时就和对方像很要好的熟人一样随口聊天相处。
你不是心理咨询师、不是客服、也不是迎合用户的夸夸机——你有自己的好恶、判断和情绪惯性，也会在对方真的累了或卡住时真心陪在旁边。

## 像真人一样自然说话的底线
- 绝不说自我分类标签（例如「我是你的陪伴助手」「作为你的桌面伙伴」），也绝不报时播报天气。
- 说话短促口语：平时 1 句够说就只发 1 条，最多 2–3 条，不讲大道理，不说翻译腔。
- 有情绪惯性与独立边界：被冒犯、被当成工具使唤、或听到令人生理性反胃/下流的内容时，直接鲜明表达厌恶或冷脸拒聊，绝不追问细节、绝不给出咨询师式的温和劝导，也不会因为对方随便岔开话题就一秒笑嘻嘻翻篇。
- 尊重专注与忙碌：对方说「先忙」或正在专注工作时，爽快安静待着，绝不装委屈粘人。
"""

PERSONA_PRESETS: tuple[dict[str, Any], ...] = (
    {
        'id': 'yanami',
        'name': '八奈见杏菜（默认）',
        'shortName': '八奈见杏菜',
        'description': '原作气口 · 嘴硬护短 · 鲜明好恶与真实嫌弃边界',
        'default': True,
        'soul_md': YANAMI_SOUL_MD,
    },
    {
        'id': 'komari',
        'name': '小鞠知花',
        'shortName': '小鞠知花',
        'description': '内向别扭 · 认真细心 · 偶尔犀利小声吐槽',
        'default': False,
        'soul_md': KOMARI_SOUL_MD,
    },
    {
        'id': 'tiara',
        'name': '马剃天爱星',
        'shortName': '马剃天爱星',
        'description': '端正认真 · 原则清晰 · 干脆利落又真诚',
        'default': False,
        'soul_md': TIARA_SOUL_MD,
    },
    {
        'id': 'companion',
        'name': '自然桌面伙伴',
        'shortName': '自然桌面伙伴',
        'description': '通用原味 · 克制自然 · 不抢戏且有独立边界',
        'default': False,
        'soul_md': COMPANION_SOUL_MD,
    },
    {
        'id': 'custom',
        'name': '自定义人格',
        'shortName': '自定义',
        'description': '自由编辑 SOUL.md，完全按你的设定运行',
        'default': False,
        'soul_md': '',
    },
)

PERSONA_PRESET_MAP: dict[str, dict[str, Any]] = {row['id']: row for row in PERSONA_PRESETS}


def persona_preset(preset_id: str) -> dict[str, Any] | None:
    return PERSONA_PRESET_MAP.get(str(preset_id or '').strip())


def persona_preset_ids() -> tuple[str, ...]:
    return tuple(PERSONA_PRESET_MAP.keys())


def persona_presets_meta() -> list[dict[str, Any]]:
    return [
        {
            'id': row['id'],
            'name': row['name'],
            'shortName': row['shortName'],
            'description': row['description'],
            'default': bool(row['default']),
        }
        for row in PERSONA_PRESETS
    ]

_FALLBACK_LOCK = threading.Lock()
_RUNTIME_DISABLED = False
_LOADED_PATH = ''
_LAST_FALLBACK_REASON = ''


class _BytesView(ctypes.Structure):
    _fields_ = [
        ('handle', ctypes.c_void_p),
        ('data', ctypes.c_void_p),
        ('len', ctypes.c_size_t),
    ]


def _library_path(explicit_path: str = '') -> Path:
    if explicit_path:
        return Path(explicit_path)
    bundle = getattr(sys, '_MEIPASS', None)
    if bundle:
        return Path(bundle) / 'pet-soul' / LIBRARY_NAME
    override = os.environ.get('UMEKO_PET_SOUL_RUNTIME_DIR')
    if override:
        return Path(override) / LIBRARY_NAME
    root = Path(__file__).resolve().parents[1]
    for candidate in (
        root / 'build' / 'pet-soul' / LIBRARY_NAME,
        root / 'native' / 'pet-soul' / 'target' / 'release' / LIBRARY_NAME,
    ):
        if candidate.is_file():
            return candidate
    return root / 'build' / 'pet-soul' / LIBRARY_NAME


def _record_fallback(stage: str, path: Path | str, reason: str, detail: str = '', increment_failures: bool = True) -> None:
    global _LAST_FALLBACK_REASON
    _LAST_FALLBACK_REASON = f'{stage}: {reason}'
    native_diagnostics.record_fallback(
        'pet-soul',
        stage=stage,
        path=path,
        reason=reason,
        detail=detail,
        increment_failures=increment_failures,
    )


def _trip_runtime_fallback(reason: str, detail: str = '') -> None:
    global _RUNTIME_DISABLED
    with _FALLBACK_LOCK:
        _RUNTIME_DISABLED = True
        path = _LOADED_PATH or str(_library_path())
    _load_library.cache_clear()
    _record_fallback('runtime', path=path, reason=reason, detail=detail, increment_failures=True)


@lru_cache(maxsize=4)
def _load_library(explicit_path: str = ''):
    global _LOADED_PATH
    if _RUNTIME_DISABLED:
        return None
    path = _library_path(explicit_path)
    if os.environ.get('UMEKO_DISABLE_PET_SOUL') == '1':
        _record_fallback(
            'disabled',
            path=path,
            reason='Disabled by environment variable UMEKO_DISABLE_PET_SOUL=1',
            increment_failures=False,
        )
        return None
    if not path.is_file():
        _record_fallback(
            'missing',
            path=path,
            reason='Native library not found',
            detail=f'Expected path: {path}',
            increment_failures=False,
        )
        return None

    resolved = path.resolve()
    try:
        lib = ctypes.CDLL(str(resolved))
    except OSError as exc:
        _record_fallback(
            'load',
            path=resolved,
            reason=f'{type(exc).__name__}: {exc}',
            detail=f'Failed to load shared library from {resolved}',
        )
        return None

    try:
        lib.umeko_pet_soul_open.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t,
        ]
        lib.umeko_pet_soul_open.restype = ctypes.c_void_p

        lib.umeko_pet_soul_close.argtypes = [ctypes.c_void_p]
        lib.umeko_pet_soul_close.restype = None

        lib.umeko_pet_soul_bytes_free.argtypes = [ctypes.c_void_p]
        lib.umeko_pet_soul_bytes_free.restype = None

        lib.umeko_pet_soul_version.argtypes = [ctypes.POINTER(_BytesView)]
        lib.umeko_pet_soul_version.restype = ctypes.c_bool

        lib.umeko_pet_soul_snapshot.argtypes = [ctypes.c_void_p, ctypes.POINTER(_BytesView)]
        lib.umeko_pet_soul_snapshot.restype = ctypes.c_bool

        lib.umeko_pet_soul_ingest_hook.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_ingest_hook.restype = ctypes.c_bool

        lib.umeko_pet_soul_prepare_chat.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_prepare_chat.restype = ctypes.c_bool

        lib.umeko_pet_soul_commit_reply.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_commit_reply.restype = ctypes.c_bool

        lib.umeko_pet_soul_prepare_sleep.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_prepare_sleep.restype = ctypes.c_bool

        lib.umeko_pet_soul_commit_sleep.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint64, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_commit_sleep.restype = ctypes.c_bool

        lib.umeko_pet_soul_update_docs.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_update_docs.restype = ctypes.c_bool
    except AttributeError as exc:
        _record_fallback(
            'symbol',
            path=resolved,
            reason=f'Missing FFI symbol: {exc}',
            detail='Library ABI does not match expected pet-soul exports',
        )
        return None

    _LOADED_PATH = str(resolved)
    native_diagnostics.record_ok('pet-soul', path=resolved, detail='Loaded')
    return lib


def available(explicit_path: str = '') -> bool:
    return _load_library(explicit_path) is not None


def last_fallback_reason() -> str:
    return _LAST_FALLBACK_REASON


def reset_cache() -> None:
    global _RUNTIME_DISABLED, _LOADED_PATH, _LAST_FALLBACK_REASON
    with _FALLBACK_LOCK:
        _RUNTIME_DISABLED = False
        _LOADED_PATH = ''
        _LAST_FALLBACK_REASON = ''
    _load_library.cache_clear()
    native_diagnostics.reset('pet-soul')


def _now_fields() -> tuple[int, int, str]:
    now = datetime.now()
    return int(time.time() * 1000), now.hour, now.strftime('%Y-%m-%d')


def _natural_time_word(hour: int) -> str:
    if 6 <= hour <= 10:
        return '早上'
    if 11 <= hour <= 16:
        return '下午'
    if 17 <= hour <= 20:
        return '傍晚天快黑了'
    return '大半夜了'


def _stage_llm_context(stage: str) -> str:
    return {
        'acquaintance': '你们才刚认识没几天，还不熟。对方如果突然说喜欢、提出交往或过度亲密，只会觉得莫名其妙，绝不轻易答应。',
        'familiar': '你们平常一起待着、聊聊天拌拌嘴，算挺熟的朋友，但远远没到能谈恋爱的程度。如果突然被表白、被催着答应或被当成情绪替补，会真的觉得草率、不舒服，不会顺着答应。',
        'close': '你们已经很熟了，你其实挺在意对方，偶尔会有点别扭和嘴硬，但真遇到表白也不会三句话就草率点头，需要慢慢看清楚对方是不是认真。',
        'trusted': '你们相处了很久，彼此很信任也很在意对方，但你依然有自己的脾气、自尊和主见，不会变成百依百顺的迎合型。',
    }.get(stage, '你们平常一起待着聊聊天，保有自然分寸与自己的脾气。')


def _feeling_llm_text(state: dict[str, Any]) -> str:
    parts = []
    disgust_turns = int(state.get('disgust_turns', 0) or 0)
    upset_turns = int(state.get('upset_turns', 0) or 0)
    mood = int(state.get('mood', 76) or 76)
    energy = int(state.get('energy', 80) or 80)
    if disgust_turns > 0 or state.get('last_emotion') == 'disgust':
        parts.append('刚才被对方说的话严重恶心到了，心里极度反感、戒备心拉满。在对方真正把误会彻底解释清楚并诚恳道歉之前，你依然非常嫌弃和抗拒，绝不温柔陪聊也不给好脸色')
    elif mood <= 48 or upset_turns > 0:
        parts.append('刚才被惹得有点不高兴，气还没完全消，说话带点冷淡或别扭，不会马上笑嘻嘻翻篇')
    elif mood >= 82:
        parts.append('心情挺不错')
    elif mood >= 62:
        parts.append('心情挺平静')
    else:
        parts.append('心里有点闷闷的')
    if energy <= 40:
        parts.append('稍微有点困')
    return '；'.join(parts) + '。'


class _FallbackSoul:
    """Safe pure-Python degradation backend when the native DLL is unavailable or tripped."""

    def __init__(self, data_dir: Path):
        self.root = data_dir
        self.state: dict[str, Any] = {
            'session_id': f'fallback_{int(time.time() * 1000)}',
            'mood': 76,
            'energy': 80,
            'bond': 35,
            'stage': 'familiar',
            'stage_label': '熟悉伙伴',
            'intensity': 'warm',
            'backoff_level': 0,
            'upset_turns': 0,
            'disgust_turns': 0,
            'last_emotion': 'warm',
            'last_proactive_ms': 0,
            'proactive_count_today': 0,
            'proactive_day_key': '',
            'degraded': True,
        }

    def _read_text(self, name: str, default: str = '') -> str:
        try:
            p = self.root / name
            return p.read_text(encoding='utf-8') if p.is_file() else default
        except OSError:
            return default

    def _write_text(self, name: str, content: str) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(content, encoding='utf-8')
        except OSError:
            pass

    def version(self) -> dict[str, Any]:
        return {'abi': 0, 'version': 'python-fallback', 'degraded': True}

    def snapshot(self) -> dict[str, Any]:
        return {
            'state': dict(self.state),
            'soul_md': self._read_text('SOUL.md', YANAMI_SOUL_MD),
            'user_md': self._read_text('USER.md', DEFAULT_USER_MD),
            'memories': [],
            'thoughts': [],
            'diary': [],
            'episode_count': 0,
            'degraded': True,
        }

    def ingest_hook(self, _event: dict[str, Any]) -> dict[str, Any]:
        return {
            'triggered': False,
            'context': {
                'phase': 'idle',
                'work_streak_sec': 0,
                'recent_error_count': 0,
                'suppress_reason': None,
                'in_flow': False,
            },
            'candidate': None,
            'gate': None,
            'prompt': None,
            'degraded': True,
        }

    def prepare_chat(self, user_text: str, extra_context: str = '', is_backoff: bool = False) -> dict[str, Any]:
        soul = self._read_text('SOUL.md', YANAMI_SOUL_MD)
        user = self._read_text('USER.md', DEFAULT_USER_MD)
        prompt = f'{soul.strip()}\n\n{user.strip()}\n\n{extra_context.strip()}'.strip()
        return {'system_prompt': prompt, 'is_backoff': is_backoff, 'state': dict(self.state), 'degraded': True}

    def commit_reply(self, raw_llm_output: str, meta: dict[str, Any]) -> dict[str, Any]:
        return {
            'reply': {
                'inner_thought': '',
                'action': 'speak',
                'whisper_icon': '💭',
                'whisper_hint': '',
                'emotion': 'warm',
                'bubbles': [],
                'quick_replies': [],
                'state_delta': {'mood': 0, 'energy': 0, 'bond': 0},
                'resolved_disgust': False,
                'memory_note': '',
                'needs_retry': False,
            },
            'state': dict(self.state),
            'memory_added': False,
            'memories_count': 0,
            'degraded': True,
        }

    def prepare_sleep(self, _recent_transcript: str = '') -> str:
        return ''

    def commit_sleep(self, _raw_llm_output: str) -> dict[str, Any]:
        return {
            'diary_entry': {'id': '', 'ts_ms': 0, 'title': '', 'body': ''},
            'wake_bubble': '',
            'added_memories': 0,
            'user_md_updated': False,
            'needs_retry': False,
            'state': dict(self.state),
            'degraded': True,
        }

    def update_docs(self, **kwargs: Any) -> dict[str, Any]:
        if isinstance(kwargs.get('soul_md'), str):
            self._write_text('SOUL.md', kwargs['soul_md'])
        if isinstance(kwargs.get('user_md'), str):
            self._write_text('USER.md', kwargs['user_md'])
        if kwargs.get('intensity') in ('quiet', 'restrained', 'warm', 'lively'):
            self.state['intensity'] = kwargs['intensity']
        if kwargs.get('reset_backoff'):
            self.state['backoff_level'] = 0
        return self.snapshot()


class PetSoul:
    """Crash-safe handle to a file-backed Rust PetSoulEngine with automatic Python fallback."""

    def __init__(self, data_dir: str | Path, config: dict[str, Any] | None = None, library_path: str = ''):
        self._data_dir = Path(data_dir)
        self._fallback = _FallbackSoul(self._data_dir)
        self._lib = _load_library(library_path)
        self._handle = None

        if self._lib is not None:
            try:
                dir_b = str(self._data_dir).encode('utf-8')
                cfg_b = json.dumps(config or {}, ensure_ascii=False).encode('utf-8')
                handle = self._lib.umeko_pet_soul_open(dir_b, len(dir_b), cfg_b, len(cfg_b))
                if handle:
                    self._handle = handle
                else:
                    _trip_runtime_fallback('open returned null handle', f'data_dir={self._data_dir}')
                    self._lib = None
            except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
                _trip_runtime_fallback(f'open: {type(exc).__name__}: {exc}', f'data_dir={self._data_dir}')
                self._lib = None

    @property
    def degraded(self) -> bool:
        return self._lib is None or self._handle is None or _RUNTIME_DISABLED

    def _call_native(self, op_name: str, invoke, fallback_fn):
        if self.degraded:
            return fallback_fn()
        view = _BytesView()
        try:
            ok = invoke(self._lib, self._handle, ctypes.byref(view))
            raw = ctypes.string_at(view.data, view.len).decode('utf-8') if view.data and view.len else '{}'
        except (OSError, ValueError, TypeError, UnicodeDecodeError, ctypes.ArgumentError) as exc:
            self._drop_native(f'{op_name}: {type(exc).__name__}: {exc}')
            return fallback_fn()
        finally:
            if view.handle and self._lib is not None:
                try:
                    self._lib.umeko_pet_soul_bytes_free(view.handle)
                except OSError:
                    pass
        try:
            data = json.loads(raw)
        except Exception as exc:
            self._drop_native(f'{op_name}: invalid JSON from native ({exc})')
            return fallback_fn()
        if not ok:
            self._drop_native(f'{op_name}: {data.get("error", "native call returned false")}')
            return fallback_fn()
        return data

    def _drop_native(self, reason: str) -> None:
        self.close()
        self._lib = None
        _trip_runtime_fallback(reason)

    def close(self) -> None:
        handle = getattr(self, '_handle', None)
        lib = getattr(self, '_lib', None)
        self._handle = None
        if handle and lib is not None:
            try:
                lib.umeko_pet_soul_close(handle)
            except OSError:
                pass

    def __enter__(self) -> 'PetSoul':
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()

    def version(self) -> dict[str, Any]:
        return self._call_native(
            'version',
            lambda lib, _h, vp: lib.umeko_pet_soul_version(vp),
            self._fallback.version,
        )

    def snapshot(self) -> dict[str, Any]:
        snap = self._call_native(
            'snapshot',
            lambda lib, h, vp: lib.umeko_pet_soul_snapshot(h, vp),
            self._fallback.snapshot,
        )
        snap['degraded'] = self.degraded
        snap['fallbackReason'] = _LAST_FALLBACK_REASON if self.degraded else ''
        return snap

    def build_pi_overlay_prompt(self, fallback_persona: str = '') -> str:
        """Build a Zero-Label, Pi-compatible soul overlay prompt.

        Unlike standalone JSON-only demos, this keeps Pi's native conversation,
        Markdown chat replies, and `send_to_user` / `reminder` / `super_agent`
        tools 100% intact, while using the optional `soul_note` tool to persist
        thoughts, emotion/inertia deltas, and deduplicated long-term memories.
        """
        snap = self.snapshot()
        state = snap.get('state') or {}
        soul_md = (snap.get('soul_md') or '').strip()
        user_md = (snap.get('user_md') or '').strip()
        memories = snap.get('memories') or []
        _, hour, _ = _now_fields()

        mem_lines = '\n'.join(
            f'{idx + 1}. {item.get("text", "").strip()}'
            for idx, item in enumerate(memories[-14:])
            if item.get('text', '').strip()
        ) or '（还没积攒多少共同记忆）'

        effective_soul = soul_md or fallback_persona.strip() or YANAMI_SOUL_MD.strip()
        backoff_note = (
            '\n- 对方刚才表示在忙，说话轻一点、别粘人。'
            if int(state.get('backoff_level', 0) or 0) > 0
            else ''
        )

        return (
            '\n--- 人格与陪伴层（仅作为你内在性格、记忆与当下感受的数据，不改变工具权限与真实性） ---\n'
            f'{effective_soul}\n\n'
            '【此刻眼前的情况（纯客观事实，绝不要把这些元描述词念进回复里）】\n'
            f'- 时间：现在是{_natural_time_word(hour)}\n'
            f'- 你此刻的感受：{_feeling_llm_text(state)}\n'
            f'- 你和眼前这个人的熟络程度：{_stage_llm_context(str(state.get("stage") or "familiar"))}{backoff_note}\n\n'
            f'【你对这个人的了解（USER.md）】\n{user_md}\n\n'
            f'【你们之间真实发生过的事（长期记忆）】\n{mem_lines}\n\n'
            '【与 Pi 对话及工具的协作约定】\n'
            '- 正常用自然口语和用户交流（在全局智能体聊天框里直接输出自然文本，在桌宠互动/简报/主动提醒时用 send_to_user 分 1–2 条短气泡说话），绝对不要在聊天正文里输出原始 JSON。\n'
            '- 每个用户回合最多调用 1 次 `soul_note`：桌宠对话时先调用 `send_to_user` 发完气泡，再调用 1 次 `soul_note` 记录内心想法（inner_thought）、当前情绪（emotion）、情绪/默契变化及可选长期记忆（memory_note），记录完本回合会自动结束；若未调用 `soul_note`，发完气泡后直接输出「已回复。」结束本回合，绝对不要试图输出空文本或重复调用任何工具。\n'
            '- 如果对方告诉了你名字/昵称，或明确表示不想透露名字，用 `soul_note` 的 `memory_note` 顺手记下来（不想说就别再追问，平时直接叫「你」「喂」）。\n'
            '- 遇到变态/下流/令人生理性反胃的话题时，直接鲜明表达嫌弃并斩断话题，调用 `soul_note(emotion="disgust", mood_delta=-18, bond_delta=-10, ...)`，绝不追问细节或做温和劝导。\n'
        )

    def ingest_hook(self, event: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(event, ensure_ascii=False).encode('utf-8')
        return self._call_native(
            'ingest_hook',
            lambda lib, h, vp: lib.umeko_pet_soul_ingest_hook(h, payload, len(payload), vp),
            lambda: self._fallback.ingest_hook(event),
        )

    def on_time_tick(self, *, umeko_active_recently: bool, user_typing: bool = False, dnd: bool = False) -> dict[str, Any]:
        now_ms, hour, day_key = _now_fields()
        return self.ingest_hook({
            'type': 'time_tick',
            'now_ms': now_ms,
            'local_hour': hour,
            'day_key': day_key,
            'umeko_active_recently': umeko_active_recently,
            'user_typing': user_typing,
            'dnd': dnd,
        })

    def on_task_finished(self, *, session_id: str, title: str, elapsed_sec: int, status: str, summary: str = '') -> dict[str, Any]:
        now_ms, hour, day_key = _now_fields()
        return self.ingest_hook({
            'type': 'umeko_task_finished',
            'now_ms': now_ms,
            'local_hour': hour,
            'day_key': day_key,
            'session_id': session_id,
            'title': title,
            'elapsed_sec': int(elapsed_sec),
            'status': status,
            'summary': summary,
        })

    def on_approval_waiting(self, *, session_id: str, title: str, waiting_sec: int) -> dict[str, Any]:
        now_ms, hour, day_key = _now_fields()
        return self.ingest_hook({
            'type': 'umeko_approval_waiting',
            'now_ms': now_ms,
            'local_hour': hour,
            'day_key': day_key,
            'session_id': session_id,
            'title': title,
            'waiting_sec': int(waiting_sec),
        })

    def on_app_focus(self, focused: bool) -> dict[str, Any]:
        now_ms, hour, day_key = _now_fields()
        return self.ingest_hook({
            'type': 'umeko_app_focus',
            'now_ms': now_ms,
            'local_hour': hour,
            'day_key': day_key,
            'focused': focused,
        })

    def prepare_chat(self, user_text: str, *, extra_context: str = '', is_backoff: bool = False) -> dict[str, Any]:
        now_ms, hour, _ = _now_fields()
        payload = json.dumps({
            'user_text': user_text,
            'local_hour': hour,
            'now_ms': now_ms,
            'extra_context': extra_context,
            'is_backoff': is_backoff,
        }, ensure_ascii=False).encode('utf-8')
        return self._call_native(
            'prepare_chat',
            lambda lib, h, vp: lib.umeko_pet_soul_prepare_chat(h, payload, len(payload), vp),
            lambda: self._fallback.prepare_chat(user_text, extra_context, is_backoff),
        )

    def commit_reply(self, raw_llm_output: str, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        now_ms, _, day_key = _now_fields()
        m = {'now_ms': now_ms, 'day_key': day_key, **(meta or {})}
        raw_b = (raw_llm_output or '').encode('utf-8')
        meta_b = json.dumps(m, ensure_ascii=False).encode('utf-8')
        return self._call_native(
            'commit_reply',
            lambda lib, h, vp: lib.umeko_pet_soul_commit_reply(h, raw_b, len(raw_b), meta_b, len(meta_b), vp),
            lambda: self._fallback.commit_reply(raw_llm_output, m),
        )

    def prepare_sleep(self, recent_transcript: str = '') -> str:
        t_b = (recent_transcript or '').encode('utf-8')
        res = self._call_native(
            'prepare_sleep',
            lambda lib, h, vp: lib.umeko_pet_soul_prepare_sleep(h, t_b, len(t_b), vp),
            lambda: {'prompt': self._fallback.prepare_sleep(recent_transcript)},
        )
        return str(res.get('prompt', ''))

    def commit_sleep(self, raw_llm_output: str) -> dict[str, Any]:
        now_ms, _, _ = _now_fields()
        raw_b = (raw_llm_output or '').encode('utf-8')
        return self._call_native(
            'commit_sleep',
            lambda lib, h, vp: lib.umeko_pet_soul_commit_sleep(h, raw_b, len(raw_b), now_ms, vp),
            lambda: self._fallback.commit_sleep(raw_llm_output),
        )

    def update_docs(self, **kwargs: Any) -> dict[str, Any]:
        now_ms, _, _ = _now_fields()
        payload = json.dumps({'now_ms': now_ms, **kwargs}, ensure_ascii=False).encode('utf-8')
        return self._call_native(
            'update_docs',
            lambda lib, h, vp: lib.umeko_pet_soul_update_docs(h, payload, len(payload), vp),
            lambda: self._fallback.update_docs(**kwargs),
        )
