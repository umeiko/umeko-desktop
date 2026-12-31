"""Resolve summarization controls for the actual route without changing chat settings."""
import json
import re

from umeko_provider_sdk.compatibility import rejected_parameters

from .thinking_formats import format_parameters, valid_format


def capability_scope(provider, row):
    """Process-local identity only. Never hold accounts, URLs or raw probe records."""
    route = tuple(provider.get(key) for key in ("api", "wireApi", "baseUrl", "pluginId", "pluginVersion"))
    controls = tuple(row.get(key) for key in (
        "upstream", "reasoningLevels", "reasoningLevelsAuto", "reasoningFormat",
        "reasoningFormatAuto", "reasoningDetection", "reasoningFormatDetection"))
    return id(provider), id(row), hash(repr((route, controls)))


def valid_preference(value):
    # Same vocabulary as the Pi bridge. A pinned summary model has no chat preference.
    return isinstance(value, str) and (value == "" or bool(re.fullmatch(r"[^\s\x00-\x1f\x7f]{1,64}", value)))


def _controls(row, preference):
    detection = row.get("reasoningFormatDetection", {})
    if detection.get("state") != "known":
        detection = {}
    manual = row.get("reasoningFormatAuto") is False
    style = row.get("reasoningFormat", "openai")
    if not manual and valid_format(detection.get("format")):
        style = detection["format"]
    mandatory = detection.get("status") == "cannot-disable" or (
        detection.get("offSupported") is False and detection.get("onObserved") is True)
    # A chat effort (even a verified one) is not a request to spend that
    # budget on summaries. Preserve explicit switches without forwarding tiers.
    if mandatory:
        switch = format_parameters(style, None)
        if switch:
            return switch
        # Some effort-only endpoints have no boolean form. Only use a value
        # actually observed working when the service cannot disable reasoning.
        observed = detection.get("onEffort")
        evidence = row.get("reasoningDetection", {})
        if (detection.get("onObserved") and observed not in ("", "off", "none")
                and evidence.get("state") == "known" and evidence.get("source") == "effect"
                and valid_preference(observed) and observed in evidence.get("levels", ())
                and observed not in evidence.get("rejected", ())):
            return format_parameters(style, observed)
    elif preference == "off":
        off_style = style if manual else detection.get("offFormat")
        if (manual or detection.get("offVerified")) and valid_format(off_style) and off_style != "openai-none":
            return format_parameters(off_style, "off")
    elif preference and manual:
        return format_parameters(style, None)
    return {}


_FIELDS = {"reasoning_effort", "enable_thinking", "enable_reasoning", "thinking", "reasoning"}
_TEMPLATE_FIELDS = {"thinking", "enable_thinking", "reasoning_effort"}


def compaction_parameters(row, parameters, *, policy=None, memory=None, scope=None):
    """Rebuild controls from scratch, including when falling back from a cached prefix."""
    result = {k: v for k, v in parameters.items() if k not in _FIELDS and k != "_umeko_reasoning_effort"}
    if "_umeko_auto_parameters" in result:
        # Only read shared chat rejections. Summary-only errors must not teach
        # the generic HTTP retry layer to remove controls from future chats.
        result["_umeko_auto_parameters"] = [k for k in result["_umeko_auto_parameters"]
                                            if k not in _FIELDS and k != "chat_template_kwargs"]
    if policy == "on":
        controls = {"enable_thinking": True}
    elif policy == "omit":
        controls = {}
    else:
        controls = _controls(row, parameters["_umeko_compaction"])
        if controls and memory is not None:
            controls = memory.apply(scope, controls, controls)
    kwargs = result.get("chat_template_kwargs")
    if isinstance(kwargs, dict):
        result.pop("chat_template_kwargs")
        other = {k: v for k, v in kwargs.items() if k not in _TEMPLATE_FIELDS}
        if other:
            controls["chat_template_kwargs"] = {**other, **controls.get("chat_template_kwargs", {})}
    result.update(controls)
    return result


def _refusal(error, records):
    """Only a specific validation refusal is safe to correct, never a generic outage."""
    record = records[-1] if records else {}
    response = record.get("response") or {}
    status = response.get("status")
    if status not in (None, 200, 400, 422, 502):
        return ""
    # OpenAI normalization can buffer partial text. Count the raw events too.
    if status == 200 and (record.get("timing") or {}).get("sseEvents") != 1:
        return ""
    detail = response.get("body") or str(error)
    if not isinstance(detail, str):
        detail = json.dumps(detail, ensure_ascii=False, default=str)
    return detail


def requires_thinking(error, records):
    detail = _refusal(error, records)
    return bool(re.search(r"\binvalid_parameter_error\b", detail, re.I)
                and re.search(r"\benable_thinking\s+parameter\s+is\s+restricted\s+to\s+true\b"
                              r"(?!\s*(?:,|/|\bor\b|\band\b))", detail, re.I))


def summary_correction(parameters, error, records):
    """Correct one explicit refusal before any summary output, never a generic 502."""
    if parameters.get("_umeko_gateway_continuation"):
        return None
    if requires_thinking(error, records):
        return "on" if parameters.get("enable_thinking") is not True else None
    fields = _FIELDS.intersection(parameters)
    template = parameters.get("chat_template_kwargs")
    if isinstance(template, dict):
        for key in _TEMPLATE_FIELDS.intersection(template):
            fields.update((key, "chat_template_kwargs." + key))
    if not fields:
        return None
    detail = _refusal(error, records)
    if not detail:
        return None
    if "reasoning_effort" in fields:
        # Native Responses and Anthropic adapters rename the effort on the wire.
        fields.update(("reasoning.effort", "output_config.effort"))
    # An ordinary 502 must never replay a request. Some gateways embed a
    # parameter validation error in a 502 envelope or the very first SSE frame.
    status = records[-1]["response"].get("status") if records and records[-1].get("response") else None
    if status not in (400, 422) and not re.search(
            r"unsupported|not supported|does not support|unknown (?:parameter|argument|field)|unrecognized|"
            r"invalid[ _](?:parameter|value|argument)|not allowed|not permitted|"
            r"extra_forbidden|literal_error|validation_error", detail, re.I):
        return None
    # Normalize providers' machine-readable validation codes for the shared
    # classifier, including errors wrapped as JSON strings in error_msg.
    detail = re.sub(r"\binvalid_parameter_error\b", "invalid parameter", detail, flags=re.I)
    return "omit" if rejected_parameters(400, detail, fields) else None
