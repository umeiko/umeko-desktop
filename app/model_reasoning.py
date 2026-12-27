"""Per-model reasoning effort names, in ascending order; off is always separate."""
import re
import copy

from .reasoning_catalog import resolve_capability, resolve_wire_format
from .thinking_formats import valid_format

DEFAULT_LEVELS = ["low", "high", "max"]
_ORDER = ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
BLOAT_KEYS = (
    "evidence",
    "onAttempts",
    "offSwitchesTried",
    "degradingStyles",
    "insufficientEvidence",
    "formatsTried",
    "aliases",
    "evidenceVersion",
    "requestCount",
    "uncertaintyReason",
    "levelStatus",
    "outputCap",
    "onEffort",
)


def strip_reasoning_bloat(detection: object) -> dict:
    """Drop bloated probe history fields from a detection cache dict."""
    if not isinstance(detection, dict):
        return {"state": "unknown"}
    cleaned = {k: v for k, v in detection.items() if k not in BLOAT_KEYS}
    if cleaned.get("offVerified") is not True or not valid_format(cleaned.get("offFormat")):
        cleaned.pop("offFormat", None)
    if cleaned.get("state") not in ("unknown", "probing", "known", "failed"):
        cleaned["state"] = "unknown"
    return cleaned


def apply_offline_resolution(result: dict, upstream: str, provider: dict | None = None) -> dict:
    """Fill unknown automatic capability/format fields offline in O(1)."""
    if not upstream:
        return result
    api = (provider or {}).get("api", "openai")
    wire_api = (provider or {}).get("wireApi", "")
    base_url = (provider or {}).get("baseUrl", "")
    cap = None
    if result.get("reasoningLevelsAuto") is True:
        det = result.get("reasoningDetection") or {"state": "unknown"}
        if det.get("state", "unknown") in ("unknown", "probing"):
            cap = resolve_capability(upstream)
            if cap["state"] == "known":
                rejected = list(det.get("rejected", ()))
                levels = [lvl for lvl in cap["levels"] if lvl not in rejected]
                next_det = {"state": "known", "source": cap["source"], "levels": levels}
                if rejected:
                    next_det["rejected"] = rejected
                result["reasoningDetection"] = next_det
                result["reasoningLevels"] = list(levels)
    if result.get("reasoningFormatAuto") is True:
        fdet = result.get("reasoningFormatDetection") or {"state": "unknown"}
        if fdet.get("state", "unknown") in ("unknown", "probing"):
            if cap is None:
                cap = resolve_capability(upstream)
            fmt = resolve_wire_format(api, wire_api, base_url, upstream, capability=cap)
            if fmt["state"] == "known" and valid_format(fmt["format"]):
                result["reasoningFormatDetection"] = {
                    "state": "known",
                    "source": fmt["source"],
                    "format": fmt["format"],
                }
                result["reasoningFormat"] = fmt["format"]
    return result


def normalize_reasoning(model, previous=None, *, provider=None):
    previous = previous or {}
    source = model if "reasoningLevels" in model else previous
    result = {}
    if 'reasoningLevels' in source:
        result['reasoningLevels'] = _levels(source['reasoningLevels'])
    automatic = model.get('reasoningLevelsAuto', previous.get('reasoningLevelsAuto', 'reasoningLevels' not in source))
    if 'reasoningLevels' in model and 'reasoningLevelsAuto' not in model and previous.get('reasoningLevelsAuto') is True:
        automatic = model['reasoningLevels'] == previous.get('reasoningLevels')
    format_auto = model.get('reasoningFormatAuto', previous.get('reasoningFormatAuto', True))
    if type(automatic) is not bool or type(format_auto) is not bool:
        raise ValueError('思考自动设置必须为 true 或 false')
    value = model.get('reasoningFormat', previous.get('reasoningFormat', 'openai'))
    if not valid_format(value):
        raise ValueError('未知思考参数格式')
    result.update(reasoningLevelsAuto=automatic, reasoningFormat=value, reasoningFormatAuto=format_auto)
    for field in ('reasoningDetection', 'reasoningFormatDetection'):
        detection = copy.deepcopy(model.get(field, previous.get(field, {'state': 'unknown'})))
        if not isinstance(detection, dict) or detection.get('state', 'unknown') not in ('unknown', 'probing', 'known', 'failed'):
            raise ValueError('思考检测状态无效')
        detection.setdefault('state', 'unknown')
        if 'levels' in detection:
            detection['levels'] = _levels(detection['levels'])
        if 'rejected' in detection:
            detection['rejected'] = _levels(detection['rejected'])
        result[field] = detection
    same_model = not model.get('upstream') or not previous.get('upstream') or model['upstream'] == previous['upstream']
    if previous and same_model:
        _keep_automatic(result, previous)
    elif previous and not same_model:
        if automatic and 'reasoningDetection' not in model:
            result['reasoningDetection'] = {'state': 'unknown'}
            result.pop('reasoningLevels', None)
        if format_auto and 'reasoningFormatDetection' not in model:
            result['reasoningFormatDetection'] = {'state': 'unknown'}
    upstream = model.get('upstream') or previous.get('upstream') or ''
    apply_offline_resolution(result, upstream, provider=provider)
    if result['reasoningLevelsAuto'] is True and result['reasoningDetection'].get('state', 'unknown') == 'unknown':
        result.pop('reasoningLevels', None)
    return result


def _keep_automatic(result, previous):
    """Editor drafts never own automatic values; mirror the controller setters."""
    if result['reasoningLevelsAuto']:
        cached = result['reasoningDetection']
        if previous.get('reasoningLevelsAuto') is False:
            if cached['state'] == 'known':
                result['reasoningLevels'] = list(cached.get('levels', []))
            else:
                cached['state'] = 'unknown'
                result.pop('reasoningLevels', None)
        elif 'reasoningLevels' in previous:
            result['reasoningLevels'] = _levels(previous['reasoningLevels'])
        else:
            result.pop('reasoningLevels', None)
    if result['reasoningFormatAuto']:
        cached = result['reasoningFormatDetection']
        if previous.get('reasoningFormatAuto') is False:
            if cached['state'] == 'known' and valid_format(cached.get('format')):
                result['reasoningFormat'] = cached['format']
            else:
                cached['state'] = 'unknown'
        elif valid_format(previous.get('reasoningFormat')):
            result['reasoningFormat'] = previous['reasoningFormat']


def _levels(levels):
    if not isinstance(levels, list) or len(levels) > 32:
        raise ValueError("思考档位必须是最多 32 项的列表")
    result = []
    for level in levels:
        if not isinstance(level, str) or not re.fullmatch(r"[^\s\x00-\x1f\x7f]{1,64}", level.strip()):
            raise ValueError("档位名称需为 1–64 个字符，不能包含空白")
        level = level.strip()
        if level.lower() == "off" or level.casefold() in {item.casefold() for item in result}:
            raise ValueError("档位名称不能重复，也不能使用保留名称 off")
        result.append(level)
    return result


def reasoning_levels(model):
    if model.get('reasoningLevelsAuto') is True and (
            'reasoningLevels' not in model or (model.get('reasoningDetection', {}).get('state', 'unknown') in ('unknown', 'probing')
            and 'levels' not in model.get('reasoningDetection', {}))):
        return []
    return list(model.get("reasoningLevels", DEFAULT_LEVELS))


def reconcile_effort(value, levels):
    if value == "off" or value in levels:
        return value
    if value in _ORDER and levels:
        known = [level for level in levels if level in _ORDER]
        if known:
            return min(known, key=lambda level: (abs(_ORDER.index(level) - _ORDER.index(value)), _ORDER.index(level)))
    return "off"


def migrate_reasoning_data(data: dict) -> bool:
    """One-time migration (v2): strip bloated probe histories and resolve offline.

    Preserves manual overrides (reasoningLevelsAuto=False, reasoningFormatAuto=False,
    and legacy rows with reasoningLevels without reasoningLevelsAuto) and retains
    compact previously-known {levels, format} for opaque custom aliases that Tier 1/2
    cannot recognize.
    """
    providers = data.get("providers")
    if not isinstance(providers, list):
        return False
    for provider in providers:
        if not isinstance(provider, dict):
            continue
        models = provider.get("models")
        if not isinstance(models, list):
            continue
        api = provider.get("api", "openai")
        wire_api = provider.get("wireApi", "")
        base_url = provider.get("baseUrl", "")
        default_fmt = "anthropic" if api == "anthropic" else ("responses" if wire_api == "responses" else "openai")
        for model in models:
            if not isinstance(model, dict):
                continue
            upstream = str(model.get("upstream") or "").strip()
            old_det = strip_reasoning_bloat(model.get("reasoningDetection"))
            old_fdet = strip_reasoning_bloat(model.get("reasoningFormatDetection"))
            if old_det.get("state") == "probing":
                old_det["state"] = "unknown"
            if old_fdet.get("state") == "probing":
                old_fdet["state"] = "unknown"

            # Respect explicit manual overrides and legacy manual rows (have levels, no Auto flag).
            levels_auto = model.get("reasoningLevelsAuto", "reasoningLevels" not in model)
            if not isinstance(levels_auto, bool):
                levels_auto = "reasoningLevels" not in model
            format_auto = model.get("reasoningFormatAuto", True)
            if not isinstance(format_auto, bool):
                format_auto = True

            cap = resolve_capability(upstream)
            fmt = resolve_wire_format(api, wire_api, base_url, upstream, capability=cap)

            if not levels_auto:
                # Manual override: keep reasoningLevels untouched, only strip detection bloat.
                model["reasoningLevelsAuto"] = False
                model["reasoningDetection"] = old_det
            else:
                model["reasoningLevelsAuto"] = True
                if old_det.get("state") == "known" and old_det.get("source") == "metadata" and isinstance(old_det.get("levels"), list):
                    try:
                        kept = _levels(old_det["levels"])
                    except ValueError:
                        kept = None
                else:
                    kept = None

                if kept is not None:
                    model["reasoningLevels"] = kept
                    model["reasoningDetection"] = {"state": "known", "source": "metadata", "levels": kept}
                elif cap["state"] == "known":
                    rejected = []
                    if isinstance(old_det.get("rejected"), list):
                        try:
                            rejected = _levels(old_det["rejected"])
                        except ValueError:
                            rejected = []
                    resolved_levels = [lvl for lvl in cap["levels"] if lvl not in rejected]
                    det = {"state": "known", "source": cap["source"], "levels": resolved_levels}
                    if rejected:
                        det["rejected"] = rejected
                    model["reasoningLevels"] = resolved_levels
                    model["reasoningDetection"] = det
                else:
                    # Opaque custom alias: retain compact previously-known levels if valid.
                    prev_levels = None
                    if old_det.get("state") == "known":
                        raw_prev = old_det.get("levels", model.get("reasoningLevels"))
                        if isinstance(raw_prev, list):
                            try:
                                prev_levels = _levels(raw_prev)
                            except ValueError:
                                prev_levels = None
                    if prev_levels is not None:
                        model["reasoningLevels"] = prev_levels
                        model["reasoningDetection"] = {
                            "state": "known",
                            "source": old_det.get("source") or "migrated",
                            "levels": prev_levels,
                        }
                    else:
                        model.pop("reasoningLevels", None)
                        model["reasoningDetection"] = {"state": "unknown"}

            if not format_auto:
                model["reasoningFormatAuto"] = False
                if not valid_format(model.get("reasoningFormat")):
                    model["reasoningFormat"] = default_fmt
                model["reasoningFormatDetection"] = old_fdet
            else:
                model["reasoningFormatAuto"] = True
                if fmt["state"] == "known" and valid_format(fmt["format"]):
                    model["reasoningFormat"] = fmt["format"]
                    model["reasoningFormatDetection"] = {
                        "state": "known",
                        "source": fmt["source"],
                        "format": fmt["format"],
                    }
                else:
                    # Opaque custom alias on unknown host: retain compact previously-known format.
                    prev_fmt = old_fdet.get("format") or model.get("reasoningFormat")
                    if old_fdet.get("state") == "known" and valid_format(prev_fmt):
                        model["reasoningFormat"] = prev_fmt
                        model["reasoningFormatDetection"] = {
                            "state": "known",
                            "source": old_fdet.get("source") or "migrated",
                            "format": prev_fmt,
                        }
                    else:
                        model["reasoningFormat"] = default_fmt
                        model["reasoningFormatDetection"] = {"state": "unknown"}
                if old_fdet.get("state") == "known" and old_fdet.get("offFormat"):
                    model["reasoningFormatDetection"].update(offFormat=old_fdet["offFormat"], offVerified=True)
    return True
