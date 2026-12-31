"""Fetch optional provider model limits without changing the user's mappings."""
import json
import re
import urllib.error
import urllib.request
from urllib.parse import quote, urlsplit

from .credentials import cached_provider_key
from .gateway import NoRedirect, validate_base_url
from .model_capabilities import audio_input_suggestion, video_input_suggestion, vision_suggestion
from .model_context import context_suggestion, provider_limits
from .provider_errors import format_http_error, safe_text
from .reasoning_detection import metadata_levels
from umeko_provider_sdk import current_request_cancelled
from umeko_provider_sdk.compatibility import compatible_open, raise_api_error
from umeko_provider_sdk.network import check_cancelled, proxy_handler, tls_context, trace


class ModelWindows(dict):
    """Backward-compatible context windows with explicit remote effort metadata."""
    def __init__(self):
        super().__init__()
        self.reasoning = {}
        self.limits = {}


def _strip_models_prefix(model_id: str) -> str:
    return re.sub(r"^models/", "", str(model_id).strip(), flags=re.IGNORECASE)


def classify_model_kind(model_id: str) -> str:
    name = _strip_models_prefix(model_id).lower()
    if re.search(r"(?:^|[-_/:.])(?:moderation\w*|rerank\w*)(?:$|[-_/:.])", name):
        return "other"
    if re.search(r"embed|bge-|text-embedding", name):
        return "embedding"
    if "decision" in name:
        return "decision"
    if re.search(r"gpt-image|dall-e|imagen|seedream|qwen-image|nano-banana|-image(?:-|$)", name):
        return "image"
    if re.search(r"sora|veo|wanx-video|seedance", name):
        return "video"
    if re.search(r"whisper|transcribe|speech-to-text|(?:^|[-_/:.])asr(?:$|[-_/:.])", name):
        return "transcription"
    if re.search(r"(?:^|[-_/:.])tts(?:$|[-_/:.])|tts|speech", name):
        return "speech"
    if re.search(r"(?:^|[-_/:.])(?:babbage\w*|davinci\w*|realtime\w*|live|aqa|robotics|computer-use)(?:$|[-_/:.])", name):
        return "other"
    return "chat"


def _version_sort_key(model_id: str):
    parts = re.findall(r"\d+|[a-zA-Z]+", model_id.lower())
    return [(1, int(p), "") if p.isdigit() else (0, 0, p) for p in parts]


def catalog_limits(windows, upstream):
    name = upstream
    if name not in windows:
        matches = [n for n in windows if _strip_models_prefix(n) == _strip_models_prefix(name)]
        if len(matches) != 1:
            return {}
        name = matches[0]
    return getattr(windows, "limits", {}).get(name) or ({"window": windows[name]} if windows[name] else {})


def fetch_context_limits(provider, upstream, request_headers):
    windows = fetch_model_windows(provider, request_headers, timeout=10, optional=True)
    limits = catalog_limits(windows, upstream)
    # Query one deployment, never follow a redirect or use a model ID as a URL.
    base = validate_base_url(provider["baseUrl"])
    parsed = urlsplit(base)
    if (parsed.hostname in ("127.0.0.1", "localhost", "::1") and parsed.port == 11434
            and parsed.path == "/v1" and upstream in windows):
        live = fetch_model_windows(provider, request_headers, timeout=10, ollama=True, optional=True)
        if catalog_limits(live, upstream):
            return catalog_limits(live, upstream), "instance"
    if limits:
        return limits, "catalog"
    name = _strip_models_prefix(upstream) if provider.get("wireApi") == "gemini" else upstream
    if name in ("", ".", ".."):
        return {}, "unknown"
    details = fetch_model_windows(provider, request_headers, timeout=10, detail=name, optional=True)
    return catalog_limits(details, upstream), "detail"


def fetch_model_windows(provider, request_headers=None, timeout=15, *, detail=None, ollama=False, optional=False):
    base = validate_base_url(provider["baseUrl"])
    if provider["api"] == "anthropic":
        url = base + ("/models" if base.endswith("/v1") else "/v1/models")
    else:
        url = base + "/models"
    if detail:
        url += "/" + quote(detail, safe="")
    elif ollama:
        url = base[:-3] + "/api/ps"
    from .request_headers import build, OmitHeaders
    headers, omitted = build(request_headers, provider)
    headers.setdefault('Accept', 'application/json')
    secrets = [cached_provider_key(provider), *headers.values()]
    opener = urllib.request.build_opener(proxy_handler(provider.get("proxy")),
                                        urllib.request.HTTPSHandler(context=tls_context(provider.get("proxy"))), NoRedirect(), OmitHeaders(omitted))
    windows = ModelWindows()
    # Anthropic and compatible services may paginate their model catalog.
    for _ in range(100):
        cancelled = current_request_cancelled()
        check_cancelled(cancelled)
        try:
            with compatible_open(opener, urllib.request.Request(url, headers=headers),
                                 timeout=timeout, records=trace.get(), cancelled=cancelled,
                                 http_retries=0 if optional else 2) as response:
                payload = json.load(response)
                try:
                    raise_api_error(payload)
                except ValueError as exc:
                    raise ValueError(safe_text(str(exc), secrets)) from None
        except urllib.error.HTTPError as exc:
            try:
                if optional and exc.code in (404, 405, 501):
                    return windows
                message = format_http_error(exc.code, exc.read(), exc.headers, secrets)
            finally:
                exc.close()
            raise ValueError(message) from None
        rows = payload.get("data", payload.get("models", [])) if isinstance(payload, dict) else payload
        if detail and isinstance(payload, dict):
            entry = payload.get("data", payload)
            rows = [entry] if isinstance(entry, dict) else []
        if not isinstance(rows, list):
            raise ValueError("供应商模型列表格式无效 / Invalid provider model list")
        for row in rows:
            if isinstance(row, dict):
                name = row.get("id") or row.get("name") or detail
                if isinstance(name, str) and name:
                    windows.limits[name] = provider_limits(row)
                    windows[name] = min(windows.limits[name].values(), default=None)
                    levels = metadata_levels(row)
                    if levels is not None:
                        windows.reasoning[name] = levels
        if detail or ollama or not isinstance(payload, dict) or not payload.get("has_more"):
            return windows
        last = payload.get("last_id")
        if not isinstance(last, str) or not last:
            raise ValueError("模型列表缺少分页游标 / Model list has no pagination cursor")
        from urllib.parse import urlencode
        url = base + ("/models" if base.endswith("/v1") or provider["api"] != "anthropic" else "/v1/models") + "?" + urlencode({"after_id": last})
    raise ValueError("供应商模型列表页数过多 / Too many provider model pages")


def fetch_available_models(provider, *, kind='chat', request_headers=None, timeout=8, preset_order=None):
    windows = fetch_model_windows(provider, request_headers=request_headers, timeout=timeout)
    deduped = {}
    for raw_id, window in windows.items():
        model_id = _strip_models_prefix(raw_id)
        if not model_id:
            continue
        if model_id not in deduped or (deduped[model_id] is None and window is not None):
            deduped[model_id] = window

    filtered = []
    for model_id in deduped:
        model_kind = classify_model_kind(model_id)
        if kind == 'all':
            if model_kind == 'other':
                continue
        elif model_kind != kind:
            continue
        filtered.append(model_id)

    order_list = list(preset_order or ())
    order_set = set(order_list)
    ordered = [mid for mid in order_list if mid in filtered]
    remaining = sorted((mid for mid in filtered if mid not in order_set), key=_version_sort_key, reverse=True)

    results = []
    for model_id in ordered + remaining:
        model_kind = classify_model_kind(model_id)
        if model_kind == 'chat':
            window = deduped[model_id]
            results.append({
                "upstream": model_id,
                "contextWindow": window if window is not None else context_suggestion(model_id)["tokens"],
                "contextWindowAuto": True,
                **({"providerContextWindow": window} if window else {}),
                "vision": vision_suggestion(model_id)["vision"],
                "visionAuto": True,
                "audioInput": audio_input_suggestion(model_id)["audioInput"],
                "audioInputAuto": True,
                "videoInput": video_input_suggestion(model_id)["videoInput"],
                "videoInputAuto": True,
            })
        else:
            results.append({"id": model_id, "upstream": model_id})
    return results
