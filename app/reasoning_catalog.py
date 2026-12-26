"""Offline-first capability and wire-format resolver. Zero network access."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re
import urllib.parse

from .thinking_formats import valid_format

_PRESETS_PATH = Path(__file__).with_name("provider-presets.json")

_STRIP_TAG = re.compile(r"(?:\s*\(free\)|:(?:free|cloud|exacto|extended|beta|online))$", re.I)
_FIREWORKS_DOT = re.compile(r"(?<=\d)p(?=\d)")

# Explicit veto: known non-reasoning models & non-chat modalities resolve to
# state="known", levels=[] so they never falsely show sliders or "unknown".
_NON_REASONING_GUARD = (
    # Explicit opt-out markers
    re.compile(r"(?:^|[-_.:])non[-_]?reasoning(?:$|[-_.:])"),
    re.compile(r"(?:^|[-_.:])no[-_]?think(?:ing)?(?:$|[-_.:])"),
    # Non-chat / media / utility models
    re.compile(
        r"(?:^|[-_.:])(?:embed(?:ding)?\w*|bge|rerank\w*|moderation\w*|whisper\w*"
        r"|transcribe\w*|asr|tts|speech|dall-e|gpt-image|imagen|seedream"
        r"|qwen-image|nano-banana|sora|veo|wanx-video|seedance|realtime"
        r"|babbage\w*|davinci\w*|decision\w*|aqa|robotics)(?:$|[-_.:])"
    ),
    re.compile(r"-image(?:$|-|\d)"),
    # OpenAI non-reasoning chat
    re.compile(r"^gpt-3\.5(?:$|-)"),
    re.compile(r"^gpt-4o(?:$|-)"),
    re.compile(r"^chatgpt-4o(?:$|-)"),
    re.compile(r"^gpt-4\.1(?:$|-)"),
    re.compile(r"^gpt-4\.5(?:$|-)"),
    re.compile(r"^gpt-4(?:$|-turbo|-vision|-32k|-0\d{3}|-1\d{3})"),
    # Anthropic non-reasoning generations (Claude 3.7+ / 4+ / 5+ are reasoning)
    re.compile(r"^claude-(?:instant|2)(?:$|-)"),
    re.compile(r"^claude-3-(?:opus|sonnet|haiku)(?:$|-)"),
    re.compile(r"^claude-3[.-]5(?:$|-)"),
    # Gemini non-reasoning generations
    re.compile(r"^gemini-1(?:\.\d)?(?:$|-)"),
    re.compile(r"^gemini-pro(?:$|-)"),
    re.compile(r"^gemini-2\.0-flash(?!-thinking)(?:$|-)"),
    # DeepSeek non-reasoning models
    re.compile(r"^deepseek-(?:chat|coder)(?:$|-)"),
    re.compile(r"^deepseek-v2(?:$|[-.])"),
    re.compile(r"^deepseek-v3(?=$|-0324|-2412\d*|-base|\.0(?:$|-))"),
    # Qwen non-reasoning generations & siblings (prevents broad ^qwen false positives)
    re.compile(r"^qwen-?(?:1(?:\.5)?|2(?:\.5)?)(?:$|-)"),
    re.compile(r"^qwen-?(?:turbo|plus|max|long)(?:$|-latest|-202[0-4])"),
    re.compile(r"^qwen3(?:\.\d+)?-coder(?:$|-)"),
    re.compile(r"^qwen3(?:\.\d+)?-.*-instruct(?:$|-)"),
    # GLM non-reasoning generations (GLM-4.5+ / 5+ are reasoning)
    re.compile(r"^chatglm(?:$|-)"),
    re.compile(r"^glm-(?:3|4(?:\.0)?)(?:$|-(?!5|6|7))"),
    re.compile(r"^glm-4-air(?:$|-)"),
    re.compile(r"^glm-4-flash(?:$|-)"),
    re.compile(r"^glm-4-plus(?:$|-)"),
    re.compile(r"^glm-4-long(?:$|-)"),
    # Kimi / Moonshot non-reasoning models
    re.compile(r"^moonshot-v1(?:$|-)"),
    re.compile(r"^kimi-k1(?:$|-)"),
    re.compile(r"^kimi-k2(?=$|-0711|-0905|-instruct)"),
    # MiniMax non-reasoning models
    re.compile(r"^abab\d"),
    re.compile(r"^minimax-(?:text-)?01(?:$|-)"),
    # Llama / Mistral / Gemma / Grok non-reasoning generations
    re.compile(r"^llama-?[234](?:$|-)"),
    re.compile(r"^meta-llama-?[234](?:$|-)"),
    re.compile(r"^mistral-(?:tiny|small|medium|large|nemo)(?:$|-)"),
    re.compile(r"^codestral(?:$|-)"),
    re.compile(r"^gemma-?[23](?:$|-)"),
    re.compile(r"^grok-?[12](?:$|-)"),
    # Generic instruct siblings without thinking/reasoner markers
    re.compile(r"^(?!.*(?:think|reason|r1|qwq)).*-instruct(?:$|-)"),
)

# PROFILE rules: grant reasoning membership + exact effort levels + model family.
# Kept strictly separate from wire/template formatting so broad prefixes never
# false-positive non-reasoning siblings.
_REASONING_PROFILES: tuple[tuple[re.Pattern[str], tuple[str, ...], str], ...] = (
    # OpenAI GPT-6 / GPT-5 / o1 / o3 / o4 / codex-mini
    (re.compile(r"^gpt-6(?:\.\d+)?(?:$|-)"), ("low", "medium", "high", "xhigh"), "openai"),
    (re.compile(r"^gpt-5(?:\.[2-9]\d*|-codex)(?:$|-)"), ("low", "medium", "high", "xhigh"), "openai"),
    (re.compile(r"^gpt-5\.1(?:$|-)"), ("none", "low", "medium", "high"), "openai"),
    (re.compile(r"^gpt-5(?:$|-)"), ("minimal", "low", "medium", "high"), "openai"),
    (re.compile(r"^o[34](?:$|-)"), ("low", "medium", "high"), "openai"),
    (re.compile(r"^o1(?:$|-)"), ("low", "medium", "high"), "openai"),
    (re.compile(r"^codex-mini(?:$|-)"), ("low", "medium", "high"), "openai"),
    # Anthropic Claude 3.7 / 4 / 4.5 / 4.6 / 5+
    (re.compile(r"^claude-haiku-5(?:[.-]|$)"), ("low", "medium", "high"), "anthropic-adaptive"),
    (re.compile(r"^claude-(?:(?:opus|sonnet)-)?5(?:[.-]|$)"), ("low", "medium", "high", "max"), "anthropic-adaptive"),
    (re.compile(r"^claude-(?:(?:opus|sonnet)-4[.-]6|4[.-]6-(?:opus|sonnet))(?:$|-)"), ("low", "medium", "high", "max"), "anthropic-adaptive"),
    (re.compile(r"^claude-(?:(?:opus|sonnet|haiku)-4|4(?:[.-]\d+)?-(?:opus|sonnet|haiku)|4(?:[.-]\d+)?)(?:$|-)"), ("low", "medium", "high"), "anthropic-budget"),
    (re.compile(r"^claude-3[.-]7(?:$|-)"), ("low", "medium", "high"), "anthropic-budget"),
    # Google Gemini 2.5 / 3 / 4 / Helium
    (re.compile(r"^gemini-(?:[34](?:[.-]|$)|helium(?:[.-]|$))"), ("minimal", "low", "medium", "high"), "gemini"),
    (re.compile(r"^gemini-2\.5(?:$|-)"), ("low", "medium", "high"), "gemini"),
    (re.compile(r"^gemini-2\.0-flash-thinking(?:$|-)"), ("high",), "gemini"),
    # DeepSeek R1 / Reasoner / V3.1-Terminus / V3.2 / V4 / Flash
    (re.compile(r"^deepseek-(?:v4(?:\.\d+)?|flash)(?:$|-)"), ("low", "medium", "high", "max"), "deepseek"),
    (re.compile(r"^deepseek-(?:r1|reasoner|v3[.-]2|v3[.-]1)(?:$|-)"), ("high",), "deepseek"),
    # Qwen3 / QwQ (non-reasoning siblings already vetoed above)
    (re.compile(r"^qwq(?:$|-)"), ("high",), "qwen"),
    (re.compile(r"^qwen3(?:\.\d+)?(?:$|-)"), ("low", "medium", "high"), "qwen"),
    (re.compile(r"^qwen-?(?:plus|max|turbo)-202[5-9]"), ("high",), "qwen"),
    # GLM 4.5+ / 5+
    (re.compile(r"^glm-(?:4\.[5-9]|5(?:\.\d+)?)(?:$|-)"), ("high",), "glm"),
    # Kimi K2.5 / K2-thinking / K3 / kimi-for-coding
    (re.compile(r"^(?:k3(?:\.\d+)?|kimi-k3(?:\.\d+)?|kimi-for-coding)(?:$|-)"), ("low", "medium", "high"), "kimi"),
    (re.compile(r"^kimi-k2(?:\.[5-9]|-thinking)(?:$|-)"), ("high",), "kimi"),
    # MiniMax M2 / M3
    (re.compile(r"^minimax-m[23](?:\.\d+)?(?:$|-)"), ("low", "medium", "high"), "minimax"),
    # xAI Grok-3 / Grok-4
    (re.compile(r"^grok-3-mini(?:$|-)"), ("low", "high"), "openai"),
    (re.compile(r"^grok-[34](?:$|-)"), ("low", "medium", "high"), "openai"),
    # Mistral Magistral
    (re.compile(r"^magistral(?:$|-)"), ("high",), "openai"),
    # ByteDance Doubao Seed / Thinking
    (re.compile(r"^doubao-(?:seed|.*thinking)(?:$|-)"), ("low", "medium", "high"), "deepseek"),
    # Explicit thinking/reasoner suffix on otherwise unrecognized model families
    (re.compile(r"(?:[-_:]thinking|[-_]reasoner)(?:$|[-_])"), ("high",), "generic-thinking"),
)


def normalize_model_id(upstream: str) -> str:
    """Normalize a raw upstream model ID without losing reasoning markers."""
    raw = str(upstream or "").strip().lower()
    if not raw:
        return ""
    # Strip provider/account namespace before the last '/'.
    name = raw.rsplit("/", 1)[-1].strip()
    # Strip '@version' date/revision tags.
    if "@" in name:
        name = name.split("@", 1)[0].strip()
    # Strip ':free', ':cloud', '(free)', etc. (preserving ':thinking').
    while True:
        updated = _STRIP_TAG.sub("", name).strip()
        if updated == name:
            break
        name = updated
    # Handle Fireworks NpM version notation (e.g. deepseek-v3p2 -> deepseek-v3.2).
    name = _FIREWORKS_DOT.sub(".", name)
    return name


@lru_cache(maxsize=1)
def _bundled_presets() -> dict[str, dict]:
    """Load exact curated reasoning specs from app/provider-presets.json."""
    catalog: dict[str, dict] = {}
    if not _PRESETS_PATH.is_file():
        return catalog
    try:
        presets = json.loads(_PRESETS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return catalog

    def ingest(entry: dict) -> None:
        for model in entry.get("models") or ():
            if not isinstance(model, dict):
                continue
            upstream = str(model.get("upstream") or "").strip()
            if not upstream:
                continue
            levels = model.get("reasoningLevels")
            fmt = model.get("reasoningFormat")
            key = normalize_model_id(upstream)
            if key and isinstance(levels, list):
                catalog[key] = {
                    "levels": list(levels),
                    "format": fmt if valid_format(fmt) else None,
                }

    for preset in presets if isinstance(presets, list) else ():
        if isinstance(preset, dict):
            ingest(preset)
            if isinstance(preset.get("international"), dict):
                ingest(preset["international"])
    return catalog


def _match_profile(name: str) -> tuple[list[str], str] | None:
    for pattern, levels, family in _REASONING_PROFILES:
        if pattern.search(name):
            return list(levels), family
    return None


def is_official_openai_host(base_url: str) -> bool:
    host = _hostname(base_url)
    return host == "api.openai.com"


def _hostname(base_url: str) -> str:
    if not isinstance(base_url, str) or not base_url.strip():
        return ""
    try:
        return (urllib.parse.urlsplit(base_url.strip()).hostname or "").lower()
    except ValueError:
        return ""


def _host_matches(host: str, *domains: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def resolve_capability(upstream: str) -> dict:
    """Resolve model reasoning capability offline in O(1).

    Returns:
      - {"state": "known", "levels": [...], "source": "preset"|"catalog", "family": ...}
      - {"state": "unknown", "levels": [], "source": "unknown", "family": ""}
    """
    name = normalize_model_id(upstream)
    if not name:
        return {"state": "unknown", "levels": [], "source": "unknown", "family": ""}

    # 1. Explicit non-reasoning veto always wins over broad family prefixes.
    for guard in _NON_REASONING_GUARD:
        if guard.search(name):
            return {"state": "known", "levels": [], "source": "catalog", "family": "non-reasoning"}

    # 2. Exact bundled preset entry.
    preset = _bundled_presets().get(name)
    if preset is not None:
        matched = _match_profile(name)
        family = matched[1] if matched else ""
        return {
            "state": "known",
            "levels": list(preset["levels"]),
            "source": "preset",
            "family": family,
            "presetFormat": preset.get("format"),
        }

    # 3. Curated reasoning family profile.
    matched = _match_profile(name)
    if matched is not None:
        levels, family = matched
        return {
            "state": "known",
            "levels": levels,
            "source": "catalog",
            "family": family,
        }

    # 4. Truly unmatched custom alias -> safe unknown pass-through.
    return {"state": "unknown", "levels": [], "source": "unknown", "family": ""}


def resolve_wire_format(
    api: str = "openai",
    wire_api: str = "",
    base_url: str = "",
    upstream: str = "",
    *,
    capability: dict | None = None,
) -> dict:
    """Resolve wire parameter format: first-party host profile first, then model family.

    Returns {"state": "known"|"unknown", "format": str, "source": "host"|"preset"|"catalog"|"unknown"}.
    """
    api = (api or "openai").strip().lower()
    wire_api = (wire_api or "").strip().lower()
    host = _hostname(base_url)
    cap = capability if capability is not None else resolve_capability(upstream)
    family = cap.get("family", "")

    default_fmt = "anthropic" if api == "anthropic" else ("responses" if wire_api == "responses" else "openai")

    # 1. First-party host profile (baseUrl + api + wireApi).
    if api == "anthropic":
        if _host_matches(host, "api.anthropic.com", "anthropic.com"):
            fmt = "anthropic-budget" if family == "anthropic-budget" else "anthropic-adaptive"
            return {"state": "known", "format": fmt, "source": "host"}
        if _host_matches(host, "volces.com", "volcengine.com"):
            return {"state": "known", "format": "deepseek", "source": "host"}
        if _host_matches(host, "dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com"):
            return {"state": "known", "format": "qwen", "source": "host"}
        if _host_matches(host, "api.deepseek.com"):
            return {"state": "known", "format": "deepseek", "source": "host"}
        if _host_matches(host, "open.bigmodel.cn", "api.z.ai"):
            return {"state": "known", "format": "deepseek-switch", "source": "host"}
        if _host_matches(host, "openrouter.ai"):
            return {"state": "known", "format": "openrouter", "source": "host"}
    elif api == "openai":
        if wire_api == "responses":
            if _host_matches(host, "api.openai.com"):
                return {"state": "known", "format": "openai", "source": "host"}
            if _host_matches(host, "volces.com", "volcengine.com"):
                return {"state": "known", "format": "openai", "source": "host"}
        else:
            if _host_matches(host, "volces.com", "volcengine.com"):
                return {"state": "known", "format": "deepseek", "source": "host"}
            if _host_matches(host, "dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com"):
                return {"state": "known", "format": "qwen", "source": "host"}
            if _host_matches(host, "api.deepseek.com"):
                return {"state": "known", "format": "deepseek", "source": "host"}
            if _host_matches(host, "open.bigmodel.cn", "api.z.ai"):
                return {"state": "known", "format": "deepseek-switch", "source": "host"}
            if _host_matches(host, "generativelanguage.googleapis.com"):
                return {"state": "known", "format": "gemini", "source": "host"}
            if _host_matches(host, "openrouter.ai"):
                return {"state": "known", "format": "openrouter", "source": "host"}
            if _host_matches(host, "api.openai.com", "api.x.ai", "api.mistral.ai",
                             "api.minimax.cn", "api.minimax.io"):
                return {"state": "known", "format": "openai", "source": "host"}
            if _host_matches(host, "api.kimi.com", "api.moonshot.cn", "api.moonshot.ai"):
                return {"state": "known", "format": "openai", "source": "host"}

    # 2. Known non-reasoning model -> no thinking params needed, mark known.
    if cap.get("state") == "known" and family == "non-reasoning":
        return {"state": "known", "format": default_fmt, "source": "catalog"}

    # 3. Bundled preset format when host didn't override and protocol matches.
    preset_fmt = cap.get("presetFormat")
    if preset_fmt and valid_format(preset_fmt):
        if api == "anthropic" and preset_fmt in ("anthropic-adaptive", "anthropic-budget"):
            return {"state": "known", "format": preset_fmt, "source": "preset"}
        if api == "openai" and preset_fmt not in ("anthropic-adaptive", "anthropic-budget", "gemini"):
            return {"state": "known", "format": preset_fmt, "source": "preset"}

    # 4. Model-family wire profile for multi-model relays (one-api/new-api/SiliconFlow/corp proxies).
    if cap.get("state") == "known":
        if api == "anthropic":
            if family == "anthropic-adaptive":
                return {"state": "known", "format": "anthropic-adaptive", "source": "catalog"}
            if family == "anthropic-budget":
                return {"state": "known", "format": "anthropic-budget", "source": "catalog"}
            if family == "deepseek":
                return {"state": "known", "format": "deepseek", "source": "catalog"}
            if family == "glm":
                return {"state": "known", "format": "deepseek-switch", "source": "catalog"}
            if family == "qwen":
                return {"state": "known", "format": "qwen", "source": "catalog"}
            return {"state": "known", "format": "anthropic", "source": "catalog"}
        if wire_api == "responses":
            return {"state": "known", "format": "openai", "source": "catalog"}
        family_wire = {
            "openai": "openai",
            "anthropic-adaptive": "openai",
            "anthropic-budget": "openai",
            "gemini": "openai",
            "deepseek": "deepseek",
            "qwen": "qwen",
            "glm": "deepseek-switch",
            "kimi": "openai",
            "minimax": "openai",
            "generic-thinking": "openai",
        }
        if family in family_wire:
            return {"state": "known", "format": family_wire[family], "source": "catalog"}

    # 5. Unmatched custom alias on unknown host -> safe unknown pass-through.
    return {"state": "unknown", "format": default_fmt, "source": "unknown"}


def resolve_model_reasoning(
    upstream: str,
    *,
    api: str = "openai",
    wire_api: str = "",
    base_url: str = "",
) -> dict:
    """Resolve both capability and wire format offline in O(1)."""
    cap = resolve_capability(upstream)
    fmt = resolve_wire_format(api, wire_api, base_url, upstream, capability=cap)
    return {
        "levels": {
            "state": cap["state"],
            "source": cap["source"],
            "levels": list(cap["levels"]),
        },
        "format": {
            "state": fmt["state"],
            "source": fmt["source"],
            "format": fmt["format"],
        },
    }
