"""Response-driven parameter recovery and bounded HTTP retries for model APIs.

The caller identifies automatically added fields. Explicit user fields retain
their values. Retry-After parsing and exponential jitter follow openai-python's
BaseClient; this transport retries 429/503 twice before returning the error.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import io
import json
import math
import os
from pathlib import Path
import random
import re
import threading
import time
import urllib.error
import urllib.request

from . import current_request_cancelled
from .errors import format_http_error
from .network import TracedResponse, check_cancelled
from .streaming import upstream_error


def _payload(value):
    try:
        return json.loads(value) if isinstance(value, (str, bytes)) else value
    except (ValueError, TypeError):
        return None


def raise_api_error(payload):
    """Surface service error envelopes even when the HTTP status is 200."""
    error = upstream_error(payload) if isinstance(payload, dict) else None
    if error:
        raise error


def rejected_parameters(status, raw, automatic):
    """Select named automatic fields from parameter-specific client errors."""
    if not 400 <= status < 500 or status in (401, 403, 408, 425, 429):
        return set()
    payload = _payload(raw)
    detail = payload.get('error', payload) if isinstance(payload, dict) else {}
    text = json.dumps(payload, ensure_ascii=False) if payload is not None else str(raw)
    # Authentication, routing, quota and context errors are handled by the user.
    if re.search(r'authentication|unauthorized|invalid.?api.?key|insufficient_quota|context_length|context window', text, re.I):
        return set()
    explicit = set()
    if isinstance(detail, dict):
        param = detail.get('param') or detail.get('parameter')
        if isinstance(param, str): explicit.add(re.sub(r'\[(\d+)\]', r'.\1', param))
        for item in detail.get('detail', []) if isinstance(detail.get('detail'), list) else []:
            if isinstance(item, dict):
                loc = item.get('loc', [])
                if isinstance(loc, (list, tuple)):
                    explicit.add('.'.join(str(part) for part in loc if part not in ('body', 'request')))
    clear = bool(explicit) or bool(re.search(
        r'unsupported|not supported|unrecognized|unknown (?:parameter|argument|field)|'
        r'invalid (?:parameter|value|argument)|extra_forbidden|literal_error|validation_error|'
        r'not permitted|not allowed|does not support', text, re.I))
    if not clear:
        return set()
    return {name for name in automatic if name in explicit or any(
        value.startswith(name + '.') or name.startswith(value + '.') for value in explicit
    ) or (not explicit and re.search(r'(?<![\w])' + re.escape(name) + r'(?![\w])', text))}


def _adapt(body, name):
    parts = name.split('.')
    target = body
    for part in parts[:-1]:
        if isinstance(target, dict):
            target = target.get(part)
        elif isinstance(target, list) and part.isdigit() and int(part) < len(target):
            target = target[int(part)]
        else:
            return False
    if not isinstance(target, dict) or parts[-1] not in target:
        return False
    if name == 'tool_choice' and target[name] in ('required', 'auto'):
        if target[name] == 'auto':
            return False
        target[name] = 'auto'
    else:
        target.pop(parts[-1], None)
    return True


REJECTION_TTL_SECONDS = 7 * 24 * 60 * 60


class ParameterMemory:
    """Keep dated provider/model rejections for one week, with explicit refresh."""
    def __init__(self, directory=None, *, clock=None, app_version=None):
        self.path = Path(directory) / 'provider-compatibility.json' if directory else None
        self.lock = threading.RLock()
        self.clock = clock if clock is not None else lambda: time.time()
        self.app_version = app_version
        self.rejections = {}
        if self.path and self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
                same_app = app_version is None or data.get('appVersion') == app_version
                if data.get('version') == 2 and same_app:
                    self.app_version = data.get('appVersion') if app_version is None else app_version
                    self.rejections = {key: {name: stamp for name, stamp in names.items()
                        if isinstance(name, str) and type(stamp) in (int, float) and math.isfinite(stamp)}
                        for key, names in data.get('rejections', {}).items() if isinstance(names, dict)}
                    if self._prune(self.clock()):
                        self._write()
                else:
                    # Old undated records and records from another app version
                    # start a new observation period on the next request.
                    self._write()
            except (OSError, ValueError, AttributeError):
                pass

    @staticmethod
    def key(scope):
        return json.dumps(list(scope), ensure_ascii=False)

    def apply(self, scope, body, automatic):
        return self.apply_with_details(scope, body, automatic)[0]

    def _prune(self, now):
        previous = sum(len(names) for names in self.rejections.values())
        self.rejections = {key: {name: stamp for name, stamp in names.items()
            if 0 <= now - stamp < REJECTION_TTL_SECONDS} for key, names in self.rejections.items()}
        self.rejections = {key: names for key, names in self.rejections.items() if names}
        return sum(len(names) for names in self.rejections.values()) != previous

    def apply_with_details(self, scope, body, automatic):
        body = copy.deepcopy(body)
        details = []
        with self.lock:
            now = self.clock()
            if self._prune(now):
                self._write()
            names = self.rejections.get(self.key(scope), {})
            for name in sorted(set(names) & set(automatic)):
                if _adapt(body, name):
                    details.append({'parameter': name, 'recordedAt': names[name],
                                    'ageDays': int((now - names[name]) // 86400),
                                    'action': 'auto' if name == 'tool_choice' and body.get(name) == 'auto' else 'omitted'})
        return body, details

    def clear_provider(self, provider_id):
        with self.lock:
            removed = []
            for key in self.rejections:
                try:
                    scope = json.loads(key)
                except ValueError:
                    continue
                if isinstance(scope, list) and scope and scope[0] == provider_id:
                    removed.append(key)
            for key in removed:
                del self.rejections[key]
            if removed:
                self._write()

    def clear_all(self):
        with self.lock:
            self.rejections.clear()
            self._write()

    def remember(self, scope, names):
        with self.lock:
            now = self.clock()
            self._prune(now)
            self.rejections.setdefault(self.key(scope), {}).update({name: now for name in names})
            self._write()

    def _write(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + '.' + str(threading.get_ident()) + '.tmp')
            try:
                temporary.write_text(json.dumps({'version': 2, 'appVersion': self.app_version,
                    'rejections': self.rejections}, ensure_ascii=False, indent=2), encoding='utf-8')
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)


def retry_delay(headers, attempt):
    """Accept seconds, HTTP dates and the SDK's millisecond header."""
    headers = {key.lower(): value for key, value in headers.items()}
    seconds = None
    for name, divisor in (('retry-after-ms', 1000), ('retry-after', 1)):
        try:
            seconds = float(headers[name]) / divisor
            break
        except (ValueError, TypeError, KeyError):
            continue
    if seconds is None:
        try:
            seconds = (parsedate_to_datetime(headers['retry-after']) - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, KeyError, OverflowError):
            seconds = .5 * 2 ** attempt * (1 - .25 * random.random())
    if not math.isfinite(seconds):
        return None
    # A longer server wait is shown to the caller; never retry ahead of it.
    return max(0, seconds) if seconds <= 30 else None


def _structured_payload(body):
    """Keep plain JSON trees. Fall back to the old normalization for Python-only inputs."""
    seen = set()

    def plain(value):
        kind = type(value)
        if kind is dict or kind is list:
            # deepcopy preserves aliases, but adapting one JSON path must never
            # change another path that happens to share the same Python object.
            if id(value) in seen:
                return False
            seen.add(id(value))
            if kind is dict:
                return all(type(k) is str and plain(v) for k, v in value.items())
            return all(plain(item) for item in value)
        return kind is str or kind is int or kind is float or value is None or kind is bool

    return body if plain(body) else json.loads(json.dumps(body))


def compatible_open(opener, request, *, json_body=None, timeout=20, memory=None, scope=(),
                    automatic=(), records=None, cancelled=None, http_retries=2):
    """Open a model request, recovering one named rejection before streaming.

    json_body overrides request.data and accepts a dict or encoded JSON (str
    or bytes). Only JSON objects are adapted. Each HTTP attempt has its own
    diagnostics record. A response already being consumed is never replayed.
    """
    cancelled = cancelled if cancelled is not None else current_request_cancelled()
    if json_body is not None and not isinstance(json_body, (dict, str, bytes)):
        raise TypeError('json_body must be a dict, str or bytes')
    source = request.data if json_body is None else json_body
    original = _structured_payload(source) if isinstance(source, dict) else _payload(source)
    automatic = set(automatic) if isinstance(original, dict) else set()
    body, remembered = memory.apply_with_details(scope, original, automatic) if memory and isinstance(original, dict) else (copy.deepcopy(original), [])
    rejected_once, retries = False, 0
    data = None if isinstance(body, dict) else source
    if json_body is not None and isinstance(data, str):
        data = data.encode()
    method = request.get_method() if json_body is None else getattr(request, 'method', 'POST')
    headers = dict(request.header_items())
    if isinstance(body, dict) or json_body is not None:
        # Let urllib compute the length again after normalization or adaptation.
        headers.pop('Content-length', None)
    while True:
        check_cancelled(cancelled)
        if isinstance(body, dict) and data is None:
            try:
                data = json.dumps(body, ensure_ascii=False).encode()
            except UnicodeEncodeError:
                # The former ASCII round trip combined explicit surrogate pairs.
                if not isinstance(source, dict):
                    raise
                body = json.loads(json.dumps(body))
                data = json.dumps(body, ensure_ascii=False).encode()
        outgoing = urllib.request.Request(request.full_url, data=data, headers=headers, method=method)
        record = {'request': {'url': request.full_url, 'method': method,
                             'headers': headers.copy(), 'body': copy.deepcopy(body) if isinstance(body, dict) else None},
                  'response': {'status': None, 'headers': {}, 'body': ''}}
        if remembered:
            record['compatibility'] = copy.deepcopy(remembered)
        if records is not None:
            records.append(record)
        started_mono = time.monotonic()
        started_at = datetime.now(timezone.utc).isoformat()
        try:
            response = opener.open(outgoing, timeout=timeout)
            headers_mono = time.monotonic()
            headers_at = datetime.now(timezone.utc).isoformat()
            record['response'].update(status=response.status, headers=dict(response.headers))
            return TracedResponse(
                response, record,
                started_mono=started_mono, started_at=started_at,
                headers_mono=headers_mono, headers_at=headers_at,
            ) if records is not None else response
        except urllib.error.HTTPError as error:
            try:
                raw = error.read()
            finally:
                error.close()
            check_cancelled(cancelled)
            now_mono = time.monotonic()
            now_iso = datetime.now(timezone.utc).isoformat()
            elapsed_ms = max(0, round((now_mono - started_mono) * 1000))
            record['response'].update(status=error.code, headers=dict(error.headers), body=raw.decode('utf-8', 'replace'))
            record['timing'] = {
                'phase': 'http_error',
                'requestStartedAt': started_at,
                'headersReceivedAt': now_iso,
                'headersMs': elapsed_ms,
                'firstEventAt': None,
                'firstEventMs': None,
                'lastDataAt': now_iso,
                'lastDataToErrorMs': 0,
                'totalMs': elapsed_ms,
                'bytesReceived': len(raw),
                'sseEvents': 0,
                'heartbeatCount': 0,
                'completedNormally': False,
            }
            names = rejected_parameters(error.code, raw, automatic) if not rejected_once else set()
            if names and isinstance(body, dict):
                changed = {name for name in names if _adapt(body, name)}
                if changed:
                    data = None
                    record['parameterRetry'] = sorted(changed)
                    if memory:
                        memory.remember(scope, changed)
                    rejected_once = True
                    continue
            if error.code in (429, 503) and retries < http_retries:
                delay = retry_delay(error.headers, retries)
                if delay is not None:
                    retries += 1
                    cancelled.wait(delay)
                    check_cancelled(cancelled)
                    continue
            record['httpRetryManaged'] = bool(http_retries) and error.code in (429, 503)
            raise urllib.error.HTTPError(error.url, error.code, error.msg, error.headers, io.BytesIO(raw)) from None
        except OSError as error:
            check_cancelled(cancelled)
            elapsed_ms = max(0, round((time.monotonic() - started_mono) * 1000))
            record['exception'] = str(error)
            record['timing'] = {
                'phase': 'waiting_headers',
                'requestStartedAt': started_at,
                'headersReceivedAt': None,
                'headersMs': None,
                'firstEventAt': None,
                'firstEventMs': None,
                'lastDataAt': None,
                'lastDataToErrorMs': elapsed_ms,
                'totalMs': elapsed_ms,
                'bytesReceived': 0,
                'sseEvents': 0,
                'heartbeatCount': 0,
                'completedNormally': False,
            }
            raise
