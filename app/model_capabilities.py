"""Small offline multimodal-input defaults; explicit per-model choices always win."""
import re

from .model_context import normalize_context
from .model_reasoning import normalize_reasoning

_NON_CHAT_MEDIA = (
    r"(?:^|-)(?:embedding\w*|rerank\w*|tts|whisper|transcribe\w*|image\w*"
    r"|dall-e|sora|veo|video-gen|decision\w*|moderation\w*)(?=$|-)"
)
_GEMINI_MULTIMODAL = r"(?:^|-)gemini-(?:1\.5|2(?:\.\d+)?|3(?:\.\d+)?|4(?:\.\d+)?|helium)(?=$|-)"
_KNOWN_TEXT_ONLY_AUDIO_VIDEO = (
    r"(?:^|-)deepseek-(?:chat|reasoner|coder|r1|v[34](?:\.\d+)?|flash)(?=$|-)",
    r"(?:^|-)glm-(?:4|5)(?:\.\d+)?(?:v|-flash)?(?=$|-)",
    r"(?:^|-)qwen(?:2(?:\.5)?|3)?-(?:coder|instruct|plus|turbo|max)(?=$|-)",
    r"(?:^|-)kimi-(?:k2(?:\.\d+)?|for-coding(?:-highspeed)?)(?=$|-)",
    r"(?:^|-)k3(?:\.1|-256k?)?(?=$|-(?!\d))",
    r"(?:^|-)gpt-(?:3\.5|4|4o|4\.1|4-turbo|4-vision|5(?:\.\d+)?|6(?:\.[012])?)(?=$|-)",
    r"(?:^|-)claude-(?:(?:3|4|5)(?:-|$)|(?:sonnet|opus|haiku)-(?:3|4|5)(?:-|$))",
)


def _normalize_name(model_name: str) -> str:
    return re.sub(r"[\s_/:]+", "-", str(model_name).strip().lower())


def vision_suggestion(model_name: str) -> dict:
    name = _normalize_name(model_name)
    # Specialized audio / embedding endpoints do not use this chat image path.
    if re.search(r"(?:^|-)(?:embedding\w*|rerank\w*|tts|transcribe\w*|whisper|audio|realtime)(?=$|-)", name):
        return {"vision": False, "matched": True}
    positive = (
        r"(?:^|-)(?:vision|vl\d*|internvl\d*|llava)(?=$|-)",
        r"(?:^|-)k3(?:\.1|-256k?)?(?=$|-(?!\d))",
        r"(?:^|-)kimi-(?:k2\.[578]|for-coding(?:-highspeed)?)(?=$|-)",
        r"(?:^|-)gpt-(?:4o|4\.1|4-turbo|4-vision|5(?:\.\d+)?|6(?:\.\d+)?)(?=$|-)",
        r"(?:^|-)claude-(?:(?:3|4|5)(?:-|$)|(?:sonnet|opus|haiku)-(?:3|4|5)(?:-|$))",
        _GEMINI_MULTIMODAL,
        r"(?:^|-)qwen3\.[5678](?=$|-)",
        r"(?:^|-)glm-4(?:\.\d+)?v(?=$|-)",
        r"(?:^|-)glm-5\.3-flash(?=$|-)",
        r"(?:^|-)deepseek-flash(?=$|-)",
    )
    if any(re.search(pattern, name) for pattern in positive):
        return {"vision": True, "matched": True}
    negative = (
        r"(?:^|-)deepseek-(?:chat|reasoner|coder|r1|v[34](?:\.\d+)?)(?=$|-)",
        r"(?:^|-)qwen(?:2(?:\.5)?|3)?-(?:coder|instruct|plus|turbo|max)(?=$|-)",
        r"(?:^|-)kimi-k2(?=$|-)",
        r"(?:^|-)gpt-(?:3\.5|4)(?=$|-)",
        r"(?:^|-)glm-(?:4|5)(?:\.\d+)?(?=$|-)",
    )
    return {"vision": False, "matched": any(re.search(pattern, name) for pattern in negative)}


def audio_input_suggestion(model_name: str) -> dict:
    name = _normalize_name(model_name)
    if re.search(_NON_CHAT_MEDIA, name):
        return {"audioInput": False, "matched": True}
    positive = (
        _GEMINI_MULTIMODAL,
        r"(?:^|-)gpt-6\.3(?=$|-)",
        r"(?:^|-)gpt-4o-audio(?=$|-)",
        r"(?:^|-)qwen[\w.]*-omni(?=$|-)",
        r"(?:^|-)omni(?=$|-)",
    )
    if any(re.search(pattern, name) for pattern in positive):
        return {"audioInput": True, "matched": True}
    return {"audioInput": False, "matched": any(re.search(pattern, name) for pattern in _KNOWN_TEXT_ONLY_AUDIO_VIDEO)}


def video_input_suggestion(model_name: str) -> dict:
    name = _normalize_name(model_name)
    if re.search(_NON_CHAT_MEDIA, name):
        return {"videoInput": False, "matched": True}
    positive = (
        _GEMINI_MULTIMODAL,
        r"(?:^|-)gpt-6\.3(?=$|-)",
        r"(?:^|-)qwen[\w.]*-omni(?=$|-)",
        r"(?:^|-)qwen(?:2\.5|3(?:\.\d+)?)-vl(?=$|-)",
    )
    if any(re.search(pattern, name) for pattern in positive):
        return {"videoInput": True, "matched": True}
    return {"videoInput": False, "matched": any(re.search(pattern, name) for pattern in _KNOWN_TEXT_ONLY_AUDIO_VIDEO)}


def normalize_vision(model: dict, previous: dict | None = None) -> dict:
    source = model if "vision" in model or "visionAuto" in model else previous or model
    automatic = source.get("visionAuto", "vision" not in source)
    if not isinstance(automatic, bool):
        raise ValueError("视觉的自动设置必须为 true 或 false")
    vision = vision_suggestion(model.get("upstream", ""))["vision"] if automatic else source.get("vision")
    if not isinstance(vision, bool):
        raise ValueError("视觉能力必须为 true 或 false")
    return {"vision": vision, "visionAuto": automatic}


def normalize_audio_input(model: dict, previous: dict | None = None) -> dict:
    source = model if "audioInput" in model or "audioInputAuto" in model else previous or model
    automatic = source.get("audioInputAuto", "audioInput" not in source)
    if not isinstance(automatic, bool):
        raise ValueError("音频输入的自动设置必须为 true 或 false")
    audio_input = audio_input_suggestion(model.get("upstream", ""))["audioInput"] if automatic else source.get("audioInput")
    if not isinstance(audio_input, bool):
        raise ValueError("音频输入能力必须为 true 或 false")
    return {"audioInput": audio_input, "audioInputAuto": automatic}


def normalize_video_input(model: dict, previous: dict | None = None) -> dict:
    source = model if "videoInput" in model or "videoInputAuto" in model else previous or model
    automatic = source.get("videoInputAuto", "videoInput" not in source)
    if not isinstance(automatic, bool):
        raise ValueError("视频输入的自动设置必须为 true 或 false")
    video_input = video_input_suggestion(model.get("upstream", ""))["videoInput"] if automatic else source.get("videoInput")
    if not isinstance(video_input, bool):
        raise ValueError("视频输入能力必须为 true 或 false")
    return {"videoInput": video_input, "videoInputAuto": automatic}


def normalize_capabilities(model: dict, previous: dict | None = None) -> dict:
    """Projection used by the model catalog, without copying probe histories."""
    context = normalize_context(model, previous)
    prev = previous or {}
    apply_patch = model.get('applyPatch', prev.get('applyPatch', False))
    hidden = model.get('hidden', prev.get('hidden', False))
    if type(apply_patch) is not bool:
        raise ValueError('applyPatch 必须为 true 或 false')
    if type(hidden) is not bool:
        raise ValueError('hidden 必须为 true 或 false')
    extra = {}
    if "audioInput" in model or "audioInputAuto" in model or "audioInput" in prev or "audioInputAuto" in prev:
        extra.update(normalize_audio_input(model, previous))
    if "videoInput" in model or "videoInputAuto" in model or "videoInput" in prev or "videoInputAuto" in prev:
        extra.update(normalize_video_input(model, previous))
    return {**context, **normalize_vision(model, previous), **extra,
            **({'applyPatch': True} if apply_patch else {}), **({'hidden': True} if hidden else {})}


def normalize_model(model: dict, previous: dict | None = None, *, provider: dict | None = None) -> dict:
    return {**normalize_capabilities(model, previous), **normalize_reasoning(model, previous, provider=provider)}
