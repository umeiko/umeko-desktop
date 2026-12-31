"""Bounded context discovery. No prompt, credentials or raw diagnostic is persisted."""
from __future__ import annotations

import json
import re
import secrets

from umeko_provider_sdk.network import check_cancelled, network_scope
from .model_context import MIN_CONTEXT, MAX_CONTEXT

BUDGETS = (8192, 32768, 131072, 524288, 1048576)
# Require a number attached to a limit, never a bare count of requested tokens.
_NUMBER = r"(\d{1,3}(?:,\d{3})+|\d{4,8})(?![\dA-Za-z]|\.\d|\s*(?:bytes?|[kmg]\b))"
_WINDOW = re.compile(
    r"(?:\bmax(?:imum)?[ _-](?:model[ _-])?context[ _-](?:length|window|size)"
    r"|\bmax_model_len|上下文(?:长度|窗口)?(?:上限|最大值)|最大上下文(?:长度|窗口)?)"
    r"(?: is| of|为|是)?\s*[:=：]?\s*" + _NUMBER, re.I)
_INPUT = re.compile(
    r"(?:\bmax(?:imum)?[ _-](?:input|prompt)[ _-](?:tokens?|length)|\binputTokenLimit"
    r"|\binput token limit|最大输入(?:长度|令牌数)?|输入(?:长度)?上限)"
    r"(?: is| of|为|是)?\s*[:=：]?\s*" + _NUMBER, re.I)
_LONG = re.compile(r"(?:prompt|input)(?: is)? too long.{0,90}?\b\d[\d,]* tokens?\s*>\s*"
                   + _NUMBER + r"\s*(?:tokens?\s*)?maximum", re.I)
_COUNT = re.compile(r"input token count\s*\([\d,]+\)\s*exceeds the maximum number of tokens allowed\s*\("
                    + _NUMBER + r"\)", re.I)
_EXCLUDE = re.compile(r"rate[ _-]?limit|tokens per minute|\btpm\b|quota|billing|authentication|"
                      r"request entity too large|payload too large|HTTP\s*(?!400|422|433|200)\d{3}", re.I)


def refusal_limits(error, response=None):
    response = response or {}
    status = response.get("status") or getattr(error, "status_code", None)
    if status is not None and str(status) not in ("200", "400", "422", "433"):
        return {}
    # For HTTP 200 stream failures use only the error event, not successful chunks.
    body = response.get("body") if "streamBody" in response or (status and str(status) != "200") else None
    body = body or str(error)
    if isinstance(body, bytes):
        body = body[:8192].decode("utf-8", "replace")
    if isinstance(body, str):
        body = body[:8192]
        try:
            body = json.loads(body)
        except (ValueError, RecursionError):
            pass
    if isinstance(body, dict):
        entry = body.get("error", body)
        if isinstance(entry, dict):
            text = " ".join(str(entry.get(key, "")) for key in ("type", "code", "message", "detail"))
            if re.search(r"context|too.long|input.limit|超限", text, re.I):
                text += "".join(f" {k}: {entry[k]}" for k in (
                    "max_context_length", "max_model_len", "max_input_tokens", "inputTokenLimit"
                ) if type(entry.get(k)) is int)
        else:
            text = str(entry)
    else:
        text = str(body)
    text = text[:8192]
    if _EXCLUDE.search(text):
        return {}
    found = {(kind, int(m.replace(",", ""))) for kind, pattern in (
        ("window", _WINDOW), ("input", _INPUT), ("input", _LONG), ("input", _COUNT)
    ) for m in pattern.findall(text)}
    if len(found) != 1:
        return {}
    kind, n = found.pop()
    return {kind: n} if MIN_CONTEXT <= n <= MAX_CONTEXT else {}


def probe_input(gateway, provider, row, budget, cancelled):
    """One synthetic chat, no tools/history, no autonomous escalation or retries."""
    if budget not in BUDGETS or cancelled.is_set():
        return {}, "cancelled"
    first, last = secrets.token_hex(5), secrets.token_hex(5)
    prompt = (f"START={first}\n" + " cat" * (budget - 96)
              + f"\nEND={last}\nReply only with the START and END values, in order, separated by a space.")
    records = []
    try:
        with network_scope(provider.get("proxy"), records, pool=gateway._pool):
            def events():
                check_cancelled(cancelled)
                for event in gateway._events(row["alias"], [{"role": "user", "content": prompt}],
                                             tools=[], max_tokens=64, provider_id=provider["id"], context_probe=True):
                    if cancelled.is_set():
                        raise InterruptedError
                    if event.get("error"):
                        raise ValueError(json.dumps(event))
                    yield event
            result = gateway._completion(events())
    except Exception as error:
        if cancelled.is_set():
            return {}, "cancelled"
        limits = refusal_limits(error, records[-1].get("response") if records else None)
        return (limits, "observed") if limits else ({}, "failed")
    count = result.input_tokens
    if cancelled.is_set():
        return {}, "cancelled"
    if not isinstance(count, int) or not 0 < count <= MAX_CONTEXT:
        return {}, "uncounted"
    if not budget * .9 <= count <= budget * 1.25 or not re.search(first + r".{0,16}" + last, result.text, re.S):
        return {}, "uncertain"
    return {"input": count}, "verified"
