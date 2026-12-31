"""Provider routing and loopback OpenAI / Anthropic protocol endpoints.

No public hosts, provider discovery, inherited proxies, or environment API keys.
Only explicit user-created provider URLs are contacted.
"""
from __future__ import annotations

from contextlib import contextmanager
from .generation_context import GenerationContextRegistry
import hmac
import secrets
import http.client
import ipaddress
import json
import math
import re
import select
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer

from .credentials import cached_provider_key
from .integration import Completion, IntegrationRequired
from .model_capabilities import normalize_audio_input, normalize_capabilities, normalize_video_input, normalize_vision
from .protocols import response_events, collect_openai, anthropic_events_to_openai, openai_events_to_anthropic, chat_completion_messages
from .openai_responses import responses_request, responses_events
from .request_diagnostics import RequestDiagnostics, RequestFailure
from .network_retry import upstream_failure
from .context_images import ContextImageRecovery
from .provider_errors import format_http_error, safe_text
from .model_reasoning import reasoning_levels, reconcile_effort
from .compaction_reasoning import (
    can_retry_with_chat, capability_scope, compaction_parameters, generation_options,
    summary_correction, valid_preference, with_generation_options,
)
from .model_groups import GROUP_MODEL, MAX_MEMBERS, configured_members, descriptor, routing
from .multimodal_settings import (
    MULTIMODAL_APIS, is_embedding_plugin, is_gemini_chat_provider, is_generation_plugin,
    is_openai_chat_provider, provider_models,
)
from .reasoning_detection import allowed_levels, is_effort_rejection, detect_model, PROBE_QUESTION, probe_answer_correct
from .reasoning_observation import observe_reasoning
from .reasoning_activity import ReasoningActivity
from .context_detection import refusal_limits
from .model_context import runtime_caps
from .thinking_formats import format_parameters, valid_format
from umeko_provider_sdk._connection_pool import ConnectionPool
from umeko_provider_sdk.network import (
    DEFAULT_CONNECT_TIMEOUT_SECONDS,
    RequestCancellation,
    RequestCancelled,
    SplitTimeoutHTTPHandler,
    SplitTimeoutHTTPSHandler,
    TracedResponse,
    check_cancelled,
    network_scope,
    proxy_handler,
    set_response_timeout,
    tls_context,
    trace,
)
from umeko_provider_sdk import ProviderError, current_request_cancelled, request_scope
from umeko_provider_sdk.compatibility import (
    ParameterMemory, compatible_open, raise_api_error, rejected_parameters,
)
from umeko_provider_sdk.streaming import normalize_openai_events
from .project_info import VERSION


def _gemini_thinking_config(model, effort):
    """Match Google's OpenAI effort mapping when requesting thought summaries."""
    if effort not in ('minimal', 'low', 'medium', 'high', 'xhigh'):
        return None
    if model.startswith('gemini-2.5-'):
        budget = {'minimal': 1024, 'low': 1024, 'medium': 8192, 'high': 24576}.get(effort)
        return {'thinking_budget': budget, 'include_thoughts': True} if budget else None
    if re.match(r'^gemini-(?:[34](?:[.-]|$)|helium(?:-|$))', model):
        return {'thinking_level': effort, 'include_thoughts': True}
    return None


def validate_base_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("请输入有效的 http(s) API 地址，凭据请填写在 API Key 中")
    if parsed.query or parsed.fragment:
        raise ValueError("API 地址不能包含查询参数或片段")
    return url.strip().rstrip("/")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("供应商返回重定向；请直接填写最终 API 地址")


# Align default idle timeout and retry ceilings with Codex CLI and Pi.
DEFAULT_STREAM_IDLE_TIMEOUT_MS = 300_000
MIN_STREAM_IDLE_TIMEOUT_MS = 10_000
MAX_STREAM_IDLE_TIMEOUT_MS = 1_800_000
DEFAULT_GROUP_FIRST_PACKET_TIMEOUT_MS = 45_000
DEFAULT_STREAM_MAX_RETRIES = 5
MAX_STREAM_MAX_RETRIES = 100
DEFAULT_REQUEST_MAX_RETRIES = 2
MAX_REQUEST_MAX_RETRIES = 100
STREAM_TIMEOUT_ERROR = "等待模型输出超时，请检查网络或在供应商的网络设置中调大流式空闲超时"
STREAM_HEADER_TIMEOUT_ERROR = "发出请求后等待响应头超时，请检查网络或在供应商的网络设置中调大流式空闲超时"
STREAM_FIRST_EVENT_TIMEOUT_ERROR = "收到响应头后等待首条模型输出超时，请检查网络或在供应商的网络设置中调大流式空闲超时"
STREAM_IDLE_TIMEOUT_ERROR = "流式输出中途长时间未收到数据而超时，请检查网络或在供应商的网络设置中调大流式空闲超时"
STREAM_INTERRUPTED_ERROR = "接收模型输出时连接中断，请稍后重试"
STREAM_INCOMPLETE_ERROR = "接收模型输出时未收到正常结束标记即断流，请稍后重试"


def normalize_stream_idle_timeout_ms(value):
    if value is None or value == "":
        return DEFAULT_STREAM_IDLE_TIMEOUT_MS
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return DEFAULT_STREAM_IDLE_TIMEOUT_MS
    ms = int(round(value))
    if not MIN_STREAM_IDLE_TIMEOUT_MS <= ms <= MAX_STREAM_IDLE_TIMEOUT_MS:
        return DEFAULT_STREAM_IDLE_TIMEOUT_MS
    return ms


def validate_stream_idle_timeout_seconds(raw):
    text = str("" if raw is None else raw).strip()
    if not text:
        return None
    if not re.fullmatch(r"\d+", text):
        raise ValueError("流式空闲超时须为 10 到 1800 之间的整数（秒），留空则使用默认值 300 秒")
    seconds = int(text)
    min_s, max_s = MIN_STREAM_IDLE_TIMEOUT_MS // 1000, MAX_STREAM_IDLE_TIMEOUT_MS // 1000
    if not min_s <= seconds <= max_s:
        raise ValueError("流式空闲超时须为 10 到 1800 之间的整数（秒），留空则使用默认值 300 秒")
    return seconds * 1000


def provider_stream_idle_timeout_seconds(provider):
    return normalize_stream_idle_timeout_ms((provider or {}).get("streamIdleTimeoutMs")) / 1000.0


def normalize_stream_max_retries(value):
    if value is None or value == "":
        return DEFAULT_STREAM_MAX_RETRIES
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return DEFAULT_STREAM_MAX_RETRIES
    count = int(round(value))
    return count if 0 <= count <= MAX_STREAM_MAX_RETRIES else DEFAULT_STREAM_MAX_RETRIES


def validate_stream_max_retries(raw):
    text = str("" if raw is None else raw).strip()
    if not text:
        return None
    if not re.fullmatch(r"\d+", text):
        raise ValueError(f"流式重连次数须为 0 到 {MAX_STREAM_MAX_RETRIES} 之间的整数，留空则使用默认值 {DEFAULT_STREAM_MAX_RETRIES}")
    count = int(text)
    if not 0 <= count <= MAX_STREAM_MAX_RETRIES:
        raise ValueError(f"流式重连次数须为 0 到 {MAX_STREAM_MAX_RETRIES} 之间的整数，留空则使用默认值 {DEFAULT_STREAM_MAX_RETRIES}")
    return count


def provider_stream_max_retries(provider):
    return normalize_stream_max_retries((provider or {}).get("streamMaxRetries"))


def normalize_request_max_retries(value):
    if value is None or value == "":
        return DEFAULT_REQUEST_MAX_RETRIES
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return DEFAULT_REQUEST_MAX_RETRIES
    count = int(round(value))
    return count if 0 <= count <= MAX_REQUEST_MAX_RETRIES else DEFAULT_REQUEST_MAX_RETRIES


def validate_request_max_retries(raw):
    text = str("" if raw is None else raw).strip()
    if not text:
        return None
    if not re.fullmatch(r"\d+", text):
        raise ValueError(f"请求重试次数须为 0 到 {MAX_REQUEST_MAX_RETRIES} 之间的整数，留空则使用默认值 {DEFAULT_REQUEST_MAX_RETRIES}")
    count = int(text)
    if not 0 <= count <= MAX_REQUEST_MAX_RETRIES:
        raise ValueError(f"请求重试次数须为 0 到 {MAX_REQUEST_MAX_RETRIES} 之间的整数，留空则使用默认值 {DEFAULT_REQUEST_MAX_RETRIES}")
    return count


def provider_request_max_retries(provider):
    return normalize_request_max_retries((provider or {}).get("requestMaxRetries"))


def _phase_timeout_error(records):
    phase = (records[-1].get("timing") or {}).get("phase") if records else ""
    if phase == "waiting_headers":
        return STREAM_HEADER_TIMEOUT_ERROR
    if phase == "waiting_first_sse":
        return STREAM_FIRST_EVENT_TIMEOUT_ERROR
    if phase == "stream_idle":
        return STREAM_IDLE_TIMEOUT_ERROR
    return STREAM_TIMEOUT_ERROR


def _quota_exhausted(error, response):
    status = str(response.get("status", ""))
    if status == "402":
        return True
    return bool(re.search(
        r"insufficient[ _-]?(?:quota|balance)|quota.{0,20}(?:exceed|exhaust)|out of budget|"
        r"billing.hard.limit|usage limit reached|额度不足|余额不足|配额.{0,8}(?:不足|用尽)",
        str(error) + " " + str(response.get("body", "")), re.I))


def _member_unavailable(error, records):
    response = next((row.get("response", {}) for row in reversed(records) if row.get("response")), {})
    raw_status = response.get("status")
    status = int(raw_status) if str(raw_status).isdigit() else 0
    detail = str(error) + (" " + str(response.get("body", "")) if status >= 400 else "")
    return status in (401, 402, 403, 404, 408, 425, 429) or status >= 500 or bool(re.search(
        r"insufficient[ _-]?(?:quota|balance)|quota.{0,20}(?:exceed|exhaust)|rate[ _-]?limit|out of budget|"
        r"billing|usage limit reached|model_not_found|限流|额度不足|余额不足|配额.{0,8}(?:不足|用尽)|"
        r"供应商正在登录或刷新|无法连接供应商|供应商请求超时|等待模型输出超时|"
        r"发出请求后等待响应头超时|收到响应头后等待首条模型输出超时|流式输出中途长时间未收到数据而超时|"
        r"接收模型输出时连接中断|接收模型输出时未收到正常结束标记即断流|"
        r"Upstream stream ended before completion", detail, re.I))


class Gateway:
    def __init__(self, store, adapter, plugins=None, reasoning_rejected=None):
        self.store, self.adapter, self.plugins = store, adapter, plugins
        self.reasoning_rejected = reasoning_rejected
        self.context_observed = None
        self.generation_contexts = GenerationContextRegistry(store)
        self._http_lock = threading.Lock()
        self._http_active = {}
        self._group_lock = threading.Lock()
        self._group_cooldown = {}
        self._group_next = {False: 0, True: 0}
        self.reasoning_activity = ReasoningActivity()
        self.diagnostics = RequestDiagnostics(store.directory)
        self.context_images = ContextImageRecovery(store.directory)
        self.compatibility = ParameterMemory(store.directory, app_version=VERSION)
        self._summary_policies = {}
        self._chat_profiles = {}
        self._pool = ConnectionPool()

    def close(self):
        self._summary_policies.clear()
        self._chat_profiles.clear()
        self._pool.close()

    def provider(self, provider_id):
        return next((p for p in self.store.data["providers"] if p["id"] == provider_id), None)

    def generate(self, body, on_progress=None, *, poll_interval=2.0):
        from .generation import generate
        selected = None
        if isinstance(body, dict) and body.get('kind') in ('image', 'speech', 'video'):
            selected = self.generation_contexts.request_data(body.get('generationContextId'), body['kind'])
        return generate(self, body, on_progress, poll_interval=poll_interval, selected=selected)

    def multimodal_request(self, body, kind, handler):
        data = self.generation_contexts.request_data(body.get('generationContextId'), kind)
        if kind == 'transcription':
            from .transcription import transcription_selection
            return handler(self, body, selected=transcription_selection(data))
        return handler(self, body, selected=data)

    def provider_in_flight(self, provider_id):
        with self._http_lock:
            return provider_id in self._http_active

    @contextmanager
    def http_multimodal(self, provider):
        pid = provider['id']
        with self._http_lock:
            self._http_active[pid] = self._http_active.get(pid, 0) + 1
        try:
            yield
        finally:
            with self._http_lock:
                self._http_active[pid] -= 1
                if not self._http_active[pid]:
                    del self._http_active[pid]

    def embedding_models(self):
        rows = [
            {"id": model["alias"], "object": "model", "owned_by": provider["name"]}
            for provider in self.store.data["providers"] if is_embedding_plugin(provider)
            for model in provider["models"] if model.get("hidden") is not True
        ]
        seen = {row["id"] for row in rows}
        for provider in self.store.data["providers"]:
            if provider.get("api") == "embedding":
                for model_id in provider.get("generationModels", []):
                    if model_id and model_id not in seen:
                        rows.append({"id": model_id, "object": "model", "owned_by": provider["name"]})
                        seen.add(model_id)
        emb_sel = (self.store.data.get("multimodal") or {}).get("embedding") or {}
        if emb_sel.get("providerId") and emb_sel.get("model") and emb_sel["model"] not in seen:
            provider = self.provider(emb_sel["providerId"])
            if provider and (is_openai_chat_provider(provider) or is_gemini_chat_provider(provider)):
                rows.append({"id": emb_sel["model"], "object": "model", "owned_by": provider["name"]})
        return rows

    def embeddings(self, body, *, provider_id=None):
        if not isinstance(body, dict) or not isinstance(body.get("model"), str) or not body["model"]:
            raise ValueError("An embedding model ID is required")
        inputs = body.get("input")

        def token_ids(item):
            return isinstance(item, list) and bool(item) and all(
                type(token) is int and 0 <= token < 2**32 for token in item
            )

        if not isinstance(inputs, str) and not (
            isinstance(inputs, list) and bool(inputs) and (
                all(isinstance(text, str) for text in inputs)
                or token_ids(inputs)
                or all(token_ids(item) for item in inputs)
            )
        ):
            raise ValueError("input must contain text or token IDs")
        dimensions = body.get("dimensions")
        if "dimensions" in body and (type(dimensions) is not int or dimensions <= 0):
            raise ValueError("dimensions must be a positive integer")
        if body.get("encoding_format", "float") not in ("float", "base64"):
            raise ValueError("encoding_format must be float or base64")
        parameters = {key: body[key] for key in ("dimensions", "encoding_format") if key in body}
        alias = body["model"]
        emb_sel = (self.store.data.get("multimodal") or {}).get("embedding") or {}
        # A host integration can bind a request to the account selected in the
        # embedding hub. Never honor a provider override from an HTTP body.
        providers = self.store.data["providers"]
        if provider_id is not None:
            providers = [provider for provider in providers if provider["id"] == provider_id]
            if not providers:
                raise ValueError("Embedding provider is unavailable")
        for provider in providers:
            if is_embedding_plugin(provider):
                for model in provider["models"]:
                    if model["alias"] != alias:
                        continue
                    if self.plugins is None:
                        raise ProviderError("向量嵌入供应商当前不可用")
                    with network_scope(provider.get("proxy"), [], pool=self._pool):
                        result = self.plugins.embeddings(provider["id"], model["upstream"], inputs, parameters)
                    if not isinstance(result, dict) or result.get("object") != "list" or not isinstance(result.get("data"), list):
                        raise ProviderError("供应商返回了无效的向量嵌入响应")
                    return {**result, "model": alias}
        from .multimodal_understanding import openai_embeddings_request
        for provider in providers:
            if provider.get("api") == "embedding" and (alias in provider.get("generationModels", [])
                    or (provider_id is not None and provider_id == emb_sel.get("providerId") and alias == emb_sel.get("model"))):
                return openai_embeddings_request(self, provider, alias, inputs, parameters)
        if emb_sel.get("providerId") and provider_id in (None, emb_sel["providerId"]):
            provider = self.provider(emb_sel["providerId"])
            if provider and (is_openai_chat_provider(provider) or is_gemini_chat_provider(provider)):
                if alias == emb_sel.get("model") or alias in provider_models(provider, "embedding"):
                    if "dimensions" not in parameters and emb_sel.get("dimensions"):
                        try:
                            parameters["dimensions"] = int(emb_sel["dimensions"])
                        except ValueError:
                            pass
                    return openai_embeddings_request(self, provider, alias, inputs, parameters)
        for provider in providers:
            if (is_openai_chat_provider(provider) or is_gemini_chat_provider(provider)) and alias in provider_models(provider, "embedding"):
                return openai_embeddings_request(self, provider, alias, inputs, parameters)
        raise ValueError("Embedding model ID does not exist")

    def models(self, *, include_hidden=False):
        rows = []
        for p in self.store.data["providers"]:
            if p["api"] in MULTIMODAL_APIS or is_generation_plugin(p):
                continue
            if p["api"] == "internal" and getattr(self.adapter, "ready", True) is False:
                continue
            for model in p["models"]:
                if not include_hidden and model.get("hidden") is True:
                    continue
                metadata = normalize_capabilities(model)
                input_modalities = ["text"]
                if metadata["vision"]:
                    input_modalities.append("image")
                if normalize_audio_input(model)["audioInput"]:
                    input_modalities.append("audio")
                if normalize_video_input(model)["videoInput"]:
                    input_modalities.append("video")
                rows.append({"id": model["alias"], "object": "model", "owned_by": p["name"], "providerID": p.get("id", ""),
                             "contextWindow": metadata["contextWindow"],
                             **({"contextWindowAuto": False} if not metadata["contextWindowAuto"] else {}),
                             **runtime_caps(metadata),
                             **{key: metadata[key] for key in ("providerContextWindow",) if key in metadata},
                             "input": input_modalities,
                             "streamMaxRetries": provider_stream_max_retries(p),
                             "applyPatch": metadata.get("applyPatch", True),
                             "reasoningLevels": reasoning_levels(model),
                             "reasoningFormat": model.get("reasoningFormat", "openai"),
                             "reasoningState": (model.get("reasoningDetection", {}).get("state", "unknown")
                                                if model.get("reasoningLevelsAuto", "reasoningLevels" not in model) else "manual"),
                             "reasoningFormatState": (model.get("reasoningFormatDetection", {}).get("state", "unknown")
                                                      if model.get("reasoningFormatAuto", True) else "manual")})
        return rows

    def model_group_descriptor(self):
        return descriptor(self.store.data, internal_ready=getattr(self.adapter, "ready", True))

    def reset_model_group(self):
        with self._group_lock:
            self._group_cooldown.clear()
            self._group_next = {False: 0, True: 0}

    def _chat_sent(self, session, provider_id, alias):
        notify = getattr(self, 'chat_sent', None)
        if session and notify:
            try:
                notify(session, provider_id, alias)
            except RuntimeError:
                pass  # Closing the Qt application may invalidate the receiver.

    def group_events(self, messages, tools=None, max_tokens=None, parameters=None, *, title=False, auxiliary=False):
        if not self.store.data.get("modelGroup", {}).get("enabled"):
            raise ValueError("模型组未启用")
        images = any(isinstance(message.get("content"), list)
                     and any(block.get("type") == "image_url" for block in message["content"])
                     for message in messages)
        candidates = [(member, p, model) for member, p, model in configured_members(
            self.store.data, internal_ready=getattr(self.adapter, "ready", True))
            if model and (not images or normalize_vision(model)["vision"])]
        if title:
            # Use only the group member that actually received the main request.
            for _, provider, model in candidates:
                if (provider['id'], model['alias']) == title:
                    yield from self.events(model['alias'], messages, max_tokens=max_tokens,
                                           provider_id=provider['id'], title=True)
                    return
            return
        if not candidates:
            raise ValueError("模型组没有可用的兼容模型")
        now = time.monotonic()
        with self._group_lock:
            if routing(self.store.data) == "round-robin":
                start = self._group_next[images] % len(candidates)
                self._group_next[images] = (start + 1) % len(candidates)
                candidates = candidates[start:] + candidates[:start]
            candidates.sort(key=lambda row: self._group_cooldown.get((row[1]["id"], row[2]["alias"]), 0) > now)
        cancelled = current_request_cancelled()
        inputs = {key: value for key, value in (parameters or {}).items()
                  if key not in ("reasoning_effort", "enable_thinking", "enable_reasoning", "chat_template_kwargs", "thinking", "reasoning",
                                 "_umeko_reasoning_effort", "_umeko_reasoning_format")}
        last_report = ""
        last_summary = ""
        any_retryable = False
        for index, (member, provider, model) in enumerate(candidates):
            check_cancelled(cancelled)
            key = (provider["id"], model["alias"])
            effort = reconcile_effort(member.get("effort", "off"), reasoning_levels(model))
            options = {**inputs, "_umeko_reasoning_effort": effort}
            if "_umeko_compaction" in inputs:
                # Resolve against this member, never the chat model or a previous candidate.
                options = {**parameters, "_umeko_compaction": member.get("effort", "off")}
            # Only apply the shorter first-packet failover timeout when another backup candidate exists.
            # Once streaming starts (or on the final candidate), use the provider's full streamIdleTimeoutMs.
            first_packet = (DEFAULT_GROUP_FIRST_PACKET_TIMEOUT_MS / 1000.0) if index < len(candidates) - 1 else None
            committed = False
            preamble = None
            try:
                for event in self.events(model["alias"], messages, tools, max_tokens, provider["id"],
                                         options, group=True,
                                         first_packet_timeout=first_packet, auxiliary=auxiliary):
                    if not committed:
                        if not any(choice.get("finish_reason") or any((choice.get("delta") or choice.get("message") or {}).get(name)
                                   for name in ("content", "reasoning_content", "tool_calls", "refusal"))
                                   for choice in event.get("choices", ())):
                            preamble = event
                            continue
                        committed = True
                        self._chat_sent(inputs.get('_umeko_image_session'), *key)
                        with self._group_lock:
                            self._group_cooldown.pop(key, None)
                        if preamble is not None:
                            yield preamble
                    yield event
                return
            except RequestFailure as failure:
                check_cancelled(cancelled)
                if not (failure.retryable or getattr(failure, "failover_eligible", False)):
                    raise
                if failure.retryable:
                    any_retryable = True
                with self._group_lock:
                    if key not in self._group_cooldown and len(self._group_cooldown) >= MAX_MEMBERS:
                        del self._group_cooldown[next(iter(self._group_cooldown))]
                    self._group_cooldown[key] = time.monotonic() + (30 if failure.retryable else 60)
                if committed:
                    # Pi discards the interrupted assistant attempt before retrying.
                    if len(candidates) > 1:
                        failure.retryable = True
                    raise
                text = str(failure)
                report = re.search(r" \[Umeko:[a-f0-9-]{36}\]$", text)
                last_report = report[0] if report else ""
                last_summary = text[:report.start()].strip() if report else text.strip()
        check_cancelled(cancelled)
        detail = f"（最后一次失败：{last_summary}）" if last_summary else ""
        raise RequestFailure("模型组中的可用模型均请求失败" + detail + last_report, retryable=any_retryable)

    def detect_reasoning(self, alias, provider_id=None, advertised_levels=None):
        """Use the normal mapper/transport, with ephemeral probe observations only."""
        provider, _ = self.resolve(alias, provider_id)
        configured = next(model for model in provider["models"] if model["alias"] == alias)

        def request(effort, format, max_tokens):
            records = []
            try:
                with self.reasoning_activity.probe({(provider['id'], configured['upstream'])}), network_scope(provider.get("proxy"), records, pool=self._pool):
                    return observe_reasoning(self._events(
                        alias, [{"role": "user", "content": PROBE_QUESTION}],
                        max_tokens=max_tokens, provider_id=provider["id"],
                        parameters={"_umeko_reasoning_effort": effort,
                                    "_umeko_reasoning_format": format}), probe_answer_correct)
            except Exception as error:
                response = records[-1].get("response", {}) if records else {}
                failure = ValueError(safe_text(response.get("body") or str(error), [cached_provider_key(provider)]))
                failure.status_code = response.get("status")
                raise failure from None

        protocol = "anthropic" if provider["api"] == "anthropic" else (
            "responses" if provider.get("wireApi") == "responses" else "openai")
        return detect_model(request, advertised_levels=advertised_levels,
                            manual_levels=None if configured.get("reasoningLevelsAuto", "reasoningLevels" not in configured)
                            else reasoning_levels(configured),
                            manual_format=None if configured.get("reasoningFormatAuto", True)
                            else configured.get("reasoningFormat", "openai"), protocol=protocol)

    def detect_reasoning_levels(self, alias, provider_id=None):
        return self.detect_reasoning(alias, provider_id)["levels"]

    def supports_vision(self, alias, provider_id=None):
        return any(m["alias"] == alias and normalize_vision(m)["vision"]
                   for p in self.store.data["providers"]
                   if (provider_id is None or p["id"] == provider_id) and not is_generation_plugin(p)
                   for m in p["models"])

    def resolve(self, alias, provider_id=None):
        providers = [self.provider(provider_id)] if provider_id else self.store.data["providers"]
        for p in providers:
            if p and p["api"] not in MULTIMODAL_APIS and not is_generation_plugin(p):
                for m in p["models"]:
                    if m["alias"] == alias:
                        return p, m["upstream"]
        raise ValueError("模型别名不存在，请检查模型映射")

    def complete(self, alias, messages, tools=None, max_tokens=None, provider_id=None, parameters=None, *, auxiliary=False):
        return self._completion(self.events(alias, messages, tools, max_tokens, provider_id, parameters,
                                            auxiliary=auxiliary))

    @staticmethod
    def _completion(events):
        iterator = iter(events)
        try:
            data = collect_openai(iterator)
        finally:
            if hasattr(iterator, "close"):
                iterator.close()
        msg, usage = data["choices"][0]["message"], data.get("usage", {})
        calls = [
            {"id": c["id"], "name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"]),
             **({"extra_content": c["extra_content"]} if "extra_content" in c else {})}
            for c in msg.get("tool_calls") or []
        ]
        return Completion(msg.get("content") or "", calls, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0), data["choices"][0]["finish_reason"], msg.get("reasoning_content") or "")

    def events(self, alias, messages, tools=None, max_tokens=None, provider_id=None, parameters=None,
               *, group=False, first_packet_timeout=None, title=False, prefer_no_thinking=False, auxiliary=False):
        cancelled = current_request_cancelled()
        check_cancelled(cancelled)
        p, model = self.resolve(alias, provider_id)
        if title:
            # Title failures must never alter reasoning discovery or diagnostics.
            from .conversation_titles import title_events
            with network_scope(p.get('proxy'), pool=self._pool):
                yield from title_events(self, p, alias, messages, max_tokens)
            return
        compact = "_umeko_compaction" in (parameters or {}) and "_umeko_reasoning_format" not in parameters
        chat = (not compact and not auxiliary and not prefer_no_thinking
                and "_umeko_reasoning_effort" in (parameters or {})
                and "_umeko_reasoning_format" not in parameters
                and not parameters.get("_umeko_gateway_continuation"))
        correction = replay = last_chat = None
        has_text = has_calls = False
        finish = None
        sdk_options = {} if (compact or chat) and p["api"] in ("plugin", "internal") else None
        if compact or chat:
            row = next(m for m in p["models"] if m["alias"] == alias)
            route = (p["id"], alias)
            scope = capability_scope(p, row)
        if compact:
            with self._http_lock:
                saved_scope, saved = self._chat_profiles.get(route, (None, None))
                if saved_scope == scope:
                    last_chat = saved
            learned_scope, policy = self._summary_policies.get(route, (None, None))
            if learned_scope != scope:
                policy = None
                self._summary_policies.pop(route, None)
            # Match the HTTP transport's per-provider, per-endpoint, per-model key.
            http_route = None
            if p["api"] not in ("internal", "plugin"):
                http_route = (p["id"], validate_base_url(p["baseUrl"]), model)
            parameters = compaction_parameters(row, parameters, policy=policy, scope=http_route,
                                               memory=self.compatibility if http_route else None)
            auxiliary = True
        records = []
        request_headers = self.store.data.get('requestHeaders')
        request = {'transport': p['api'], 'model': model, 'messages': messages,
                   'tools': tools or [], 'max_tokens': max_tokens, 'parameters': parameters or {}}
        streamed = False
        try:
            with self.reasoning_activity.chat((p.get('id', ''), model)), network_scope(p.get('proxy'), records, pool=self._pool):
                def effective_options():
                    if sdk_options is not None:
                        return sdk_options
                    if records:
                        return generation_options(records[-1]["request"]["body"] or {})
                    return None

                def summary_events(projected, extra):
                    nonlocal parameters, correction, replay, last_chat
                    while True:
                        start = len(records)
                        source = self._events(alias, projected, tools, max_tokens, p["id"], parameters,
                                              replay=replay, **extra)
                        try:
                            # Even a role or tool frame commits this attempt. Never
                            # restart a stream once the provider has produced output.
                            first = next(source, None)
                            if isinstance(first, dict) and first.get("error") and not first.get("choices"):
                                raise_api_error(first)
                        except (ValueError, ProviderError) as error:
                            source.close()
                            check_cancelled(cancelled)
                            if replay is not None or parameters.get("_umeko_gateway_continuation"):
                                raise
                            attempts = records[start:]
                            if last_chat is not None and effective_options() == last_chat:
                                last_chat = None  # Already tried this exact profile.
                            if correction is None:
                                correction = summary_correction(parameters, error, attempts)
                                if correction:
                                    parameters = compaction_parameters(row, parameters, policy=correction)
                                    request["parameters"] = parameters
                                    continue
                            if (last_chat is None or not can_retry_with_chat(error, attempts)
                                    or self.provider(p["id"]) is not p
                                    or not any(m is row and m["alias"] == alias for m in p["models"])
                                    or capability_scope(p, row) != scope):
                                raise
                            replay = last_chat
                            continue
                        try:
                            if first is not None:
                                yield first
                            yield from source
                        finally:
                            source.close()
                        return

                def open_events(projected, **extra):
                    nonlocal streamed, has_text, has_calls, finish
                    if sdk_options is not None:
                        extra["capture"] = sdk_options
                    streamed = False
                    if group:
                        extra["group"] = True
                    if first_packet_timeout is not None:
                        extra["first_packet_timeout"] = first_packet_timeout
                    transport = (summary_events(projected, extra) if compact else
                                 self._events(alias, projected, tools, max_tokens, provider_id, parameters, **extra))
                    try:
                        for event in normalize_openai_events(transport):
                            check_cancelled(cancelled)
                            if event.get('error'):
                                raise ValueError(json.dumps(event, ensure_ascii=False))
                            if chat or correction:
                                for choice in event.get("choices", ()):
                                    part = choice.get("delta") or choice.get("message") or {}
                                    content = part.get("content")
                                    has_text |= isinstance(content, str) and bool(content.strip())
                                    has_calls |= bool(part.get("tool_calls"))
                                    if choice.get("finish_reason"):
                                        finish = choice["finish_reason"]
                            streamed = True
                            yield event
                    finally:
                        transport.close()
                image_session = (parameters or {}).get('_umeko_image_session')
                if image_session:
                    yield from self.context_images.events(image_session, messages, records, open_events)
                elif prefer_no_thinking:
                    # A background preference must not change chat's reasoning capabilities.
                    fields = set()
                    started = False
                    try:
                        for event in open_events(messages, optional_off=fields):
                            started = True
                            yield event
                    except (ValueError, ProviderError) as error:
                        check_cancelled(cancelled)
                        response = records[-1]['response'] if records else {}
                        status = response.get('status')
                        detail = response.get('body') or str(error)
                        if started or not fields or status not in (None, 200, 400, 422):
                            raise
                        # An error envelope can also arrive in a successful HTTP response.
                        if not (is_effort_rejection(detail) or rejected_parameters(400, detail, fields)):
                            raise
                        yield from open_events(messages)
                else:
                    yield from open_events(messages)
            check_cancelled(cancelled)
            if correction and replay is None and has_text and finish == "stop":
                self._summary_policies[route] = (scope, correction)
            if chat and ((has_text and finish == "stop") or (has_calls and finish == "tool_calls")):
                options = effective_options()
                if options is not None and capability_scope(p, row) == scope:
                    with self._http_lock:
                        self._chat_profiles.pop(route, None)
                        if len(self._chat_profiles) >= 128:
                            self._chat_profiles.pop(next(iter(self._chat_profiles)))
                        self._chat_profiles[route] = (scope, options)
            # Background requests do not establish whether the chat parameters recovered.
            if not auxiliary:
                self.diagnostics.compatibility(p, request, records)
        except (IntegrationRequired, PermissionError, RequestCancelled):
            raise
        except Exception as error:
            check_cancelled(cancelled)
            if not auxiliary and self.context_observed:
                limits = refusal_limits(error, records[-1].get("response") if records else None)
                if limits and request_headers is self.store.data.get('requestHeaders'):
                    self.context_observed(p, model, limits)
            effort = None if compact else (parameters or {}).get("_umeko_reasoning_effort", (parameters or {}).get("reasoning_effort"))
            rejection = self._reasoning_rejection(p, model, effort, error, records)
            if rejection is not None:
                raise rejection from None
            failure = self.diagnostics.failure(p, request, records[-1]['response'] if records else {}, error, records,
                                               update_notice=not auxiliary)
            # Preserve transport identity across the sanitized diagnostics boundary.
            # A reset can arrive inside the first SSE frame, before normalization.
            # The transport counts even partial reads, but never response headers.
            timing = records[-1].get("timing", {}) if records else {}
            if timing.get("headersReceivedAt"):
                streamed = streamed or timing.get("bytesReceived", 0) > 0
            failure.stream_disconnect = failure.retryable and streamed and isinstance(
                error, (http.client.IncompleteRead, ConnectionError))
            if group:
                failure.failover_eligible = bool(failure.tls_code) or _member_unavailable(error, records)
            elif _quota_exhausted(error, records[-1].get('response', {}) if records else {}):
                failure.quota_exhausted = True
                failure.retryable = False
            raise failure from None

    def _reasoning_rejection(self, provider, model, effort, error, records):
        if effort is None:
            return None
        response = records[-1].get("response", {}) if records else {}
        status = response.get("status")
        if status in (401, 403, 408, 425, 429) or (isinstance(status, int) and status >= 500):
            return None
        detail = response.get("body") or str(error)
        if not is_effort_rejection(detail):
            return None
        levels = allowed_levels(detail)
        if callable(self.reasoning_rejected):
            self.reasoning_rejected(provider["id"], model, effort, levels)
        if levels is None:
            configured = next((item for item in provider["models"] if item["upstream"] == model), {})
            levels = reasoning_levels(configured)
        supported = ["off"] + [item for item in levels if item not in (effort, "off")]
        message = safe_text(str(error), self.diagnostics._secrets(provider, {"http": records}))
        return RequestFailure(f'{message}\n当前可选推理档位：{", ".join(supported)}。请调整档位后重新发送。', retryable=False)

    def _events(self, alias, messages, tools=None, max_tokens=None, provider_id=None, parameters=None,
                *, group=False, first_packet_timeout=None, title=False, optional_off=None, context_probe=False,
                capture=None, replay=None):
        cancelled = current_request_cancelled()
        p, model = self.resolve(alias, provider_id)
        if any(isinstance(m.get("content"), list) and any(block.get("type") == "image_url" for block in m["content"]) for m in messages) and not self.supports_vision(alias, p["id"]):
            raise ValueError("当前模型未启用视觉，请在模型配置中勾选“视觉”或切换支持图片的模型")
        session = (parameters or {}).get('_umeko_image_session')
        notify = not group and session
        def sent():
            if notify:
                self._chat_sent(session, p['id'], alias)
        tools = tools or []
        automatic = set((parameters or {}).get('_umeko_auto_parameters', ()))
        default_tokens = max_tokens is None
        max_tokens = 4096 if default_tokens else max_tokens
        parameters = dict(parameters or {})
        if optional_off is not None:
            parameters["_umeko_reasoning_effort"] = "off"
        # Capture provenance before the reasoning mapper consumes private intent.
        user_parameters = {key: value for key, value in parameters.items()
                           if not key.startswith('_umeko_') and key not in automatic}
        if '_umeko_reasoning_effort' in parameters:
            user_parameters.pop('reasoning_effort', None)
        private_intent = "_umeko_reasoning_effort" in parameters
        continuation = parameters.get("_umeko_gateway_continuation") is True
        probe_override = "_umeko_reasoning_format" in parameters
        format_override = parameters.pop("_umeko_reasoning_format", None)
        already_formatted = any(key in parameters for key in
                                ("enable_thinking", "enable_reasoning", "chat_template_kwargs", "thinking", "reasoning"))
        intent = parameters.pop("_umeko_reasoning_effort", None) if private_intent else (
            parameters.get("reasoning_effort") if format_override or not already_formatted else None)
        if "_umeko_compaction" in parameters and not probe_override:
            # Already mapped against the selected summary route in events().
            intent = None
            private_intent = True
        parameters = {key: value for key, value in parameters.items() if not key.startswith("_umeko_")}
        if intent is not None:
            configured = next(m for m in p["models"] if m["alias"] == alias)
            format = format_override or configured.get("reasoningFormat") or (
                "anthropic" if p["api"] == "anthropic" else "responses" if p.get("wireApi") == "responses" else "openai")
            detection = configured.get("reasoningFormatDetection", {})
            if (not probe_override and private_intent and intent == "off"
                    and configured.get("reasoningFormatAuto", True) is not False
                    and isinstance(detection, dict) and detection.get("state") == "known"
                    and detection.get("offVerified") is True and valid_format(detection.get("offFormat"))):
                format = detection["offFormat"]
            for key in ("reasoning_effort", "enable_thinking", "enable_reasoning", "chat_template_kwargs", "thinking", "reasoning"):
                parameters.pop(key, None)
            if optional_off is None or valid_format(format):
                mapped = format_parameters(format, intent)
                parameters.update(mapped)
                if optional_off is not None:
                    optional_off.update(mapped.keys() - user_parameters.keys())
        if not probe_override:
            automatic.update(set(parameters) - set(user_parameters))
            if optional_off is not None:
                # Keep a rejected switch out of the shared parameter cache.
                automatic.difference_update(optional_off)
            parameters.update(user_parameters)
        else:
            automatic.clear()
        if capture is not None:
            # Plugins receive SDK parameters, not necessarily an OpenAI wire body.
            if replay is not None:
                parameters = with_generation_options(parameters, replay)
                max_tokens = parameters.pop("max_tokens", max_tokens)
            capture.clear()
            capture.update(generation_options(parameters), max_tokens=max_tokens)
        if p["api"] == "plugin":
            if self.plugins is None:
                raise IntegrationRequired("请先导入供应商实现")
            sent()
            yield from self.plugins.events(p["id"], model, chat_completion_messages(messages), tools, max_tokens, parameters)
            return
        if p["api"] == "internal":
            sent()
            if callable(getattr(self.adapter, "events", None)):
                yield from self.adapter.events(model, messages, tools, max_tokens, parameters)
                return
            result = self.adapter.complete(model, messages, tools, max_tokens)
            if not isinstance(result, Completion):
                raise TypeError("内部适配器必须返回 Completion")
            yield openai_response(result, model)
            return
        base = validate_base_url(p["baseUrl"])
        if p["api"] == "anthropic":
            url = base + ("/messages" if base.endswith("/v1") else "/v1/messages")
            parameters = dict(parameters)
            if "reasoning_effort" in parameters:
                parameters["output_config"] = {"effort": parameters.pop("reasoning_effort")}
            if "stop" in parameters:
                stop = parameters.pop("stop")
                parameters["stop_sequences"] = [stop] if isinstance(stop, str) else stop
            choice = parameters.get("tool_choice")
            if isinstance(choice, str):
                parameters["tool_choice"] = {"type": {"required": "any"}.get(choice, choice)}
            elif isinstance(choice, dict) and choice.get("type") == "function":
                parameters["tool_choice"] = {"type": "tool", "name": choice["function"]["name"]}
            parallel = parameters.pop("parallel_tool_calls", None)
            if parallel is not None:
                parameters.setdefault("tool_choice", {"type": "auto"})["disable_parallel_tool_use"] = not parallel
            body = {**parameters, "model": model, "max_tokens": max_tokens, "stream": parameters.get('stream', True),
                    "messages": [self.to_anthropic_message(m) for m in messages if m["role"] != "system"]}
            system = "\n".join(str(m.get("content", "")) for m in messages if m["role"] == "system")
            if system:
                body["system"] = system
            if tools:
                body["tools"] = [{"name": t["name"], "description": t.get("description", ""), "input_schema": t["parameters"]} for t in tools]
        elif p.get('wireApi') == 'responses':
            url = base + '/responses'
            body = {**responses_request(messages, tools, max_tokens, parameters), 'model': model}
            if "reasoning" in parameters:
                body["reasoning"] = parameters["reasoning"]
        else:
            url = base + "/chat/completions"
            body = {**parameters, "model": model, "messages": chat_completion_messages(messages), "stream": parameters.get('stream', True)}
            if (private_intent and not probe_override and is_gemini_chat_provider(p)
                    and 'extra_body' not in body and 'reasoning_effort' in body):
                # The compatibility endpoint rejects requests containing both.
                config = _gemini_thinking_config(model, body['reasoning_effort'])
                if config:
                    del body['reasoning_effort']
                    body['extra_body'] = {'google': {'thinking_config': config}}
            if 'max_completion_tokens' not in body:
                body.setdefault('max_tokens', max_tokens)
            if tools:
                body["tools"] = [{"type": "function", "function": t} for t in tools]
        if default_tokens and not probe_override:
            automatic.add('max_output_tokens' if p.get('wireApi') == 'responses' else 'max_tokens')
        if not probe_override and 'stream' not in user_parameters:
            automatic.add('stream')
        if p.get('wireApi') == 'responses' and not probe_override:
            automatic.update(name for name in ('store',) if name not in user_parameters)
            if 'reasoning_effort' in automatic:
                automatic.add('reasoning')
            if 'tools' not in user_parameters:
                automatic.update(f'tools.{index}.strict' for index, tool in enumerate(tools)
                                 if 'strict' not in tool)
        if replay is not None:
            body = with_generation_options(body, replay)
            automatic.difference_update(replay)
        from .request_headers import build, OmitHeaders
        headers, omitted = build(self.store.data.get('requestHeaders'), p)
        secrets = [cached_provider_key(p), *headers.values()]
        idle_timeout = provider_stream_idle_timeout_seconds(p)
        if title:
            idle_timeout = min(first_packet_timeout, idle_timeout)
        if probe_override:
            header_timeout = min(90.0, idle_timeout)
        elif first_packet_timeout is not None:
            header_timeout = min(float(first_packet_timeout), idle_timeout)
        else:
            header_timeout = idle_timeout
        connect_timeout = min(DEFAULT_CONNECT_TIMEOUT_SECONDS, header_timeout)
        request = urllib.request.Request(url, headers=headers, method="POST")
        http_handler = SplitTimeoutHTTPHandler(connect_timeout=connect_timeout)
        https = SplitTimeoutHTTPSHandler(context=tls_context(p.get('proxy'), pool=self._pool),
                                        connect_timeout=connect_timeout)
        if notify:
            http_handler.request_sent = https.request_sent = sent
        opener = urllib.request.build_opener(
            proxy_handler(p.get('proxy')), http_handler, https,
            NoRedirect(),
            OmitHeaders(omitted),
        )
        http_retries = 0 if title or group or probe_override or continuation or context_probe else provider_request_max_retries(p)
        records = trace.get()
        try:
            with compatible_open(opener, request, json_body=body, timeout=header_timeout,
                                 memory=None if title or context_probe else self.compatibility,
                                 scope=(p['id'], base, model), automatic=() if title or context_probe else automatic,
                                 records=records, cancelled=cancelled, http_retries=http_retries) as response:
                check_cancelled(cancelled)
                try:
                    def checked_events():
                        switched_timeout = False
                        for event in response_events(response):
                            check_cancelled(cancelled)
                            if event is None:
                                continue
                            if hasattr(response, 'mark_event') and 'event-stream' not in response.headers.get('Content-Type', '').lower():
                                response.mark_event()
                            if not switched_timeout and header_timeout != idle_timeout:
                                set_response_timeout(response, idle_timeout)
                                switched_timeout = True
                            try:
                                raise_api_error(event)
                            except ValueError:
                                # Retain both SSE bytes and a structured error for
                                # the existing reasoning capability reader.
                                active_records = trace.get()
                                if active_records:
                                    failure = active_records[-1]['response']
                                    failure['streamBody'] = failure.get('body', '')
                                    failure['body'] = json.dumps(event, ensure_ascii=False)
                                raise
                            yield event
                    events = checked_events()
                    stream = (anthropic_events_to_openai(events) if p["api"] == "anthropic"
                              else responses_events(events) if p.get('wireApi') == 'responses'
                              else events if probe_override
                              else normalize_openai_events(events))
                    yield from stream
                    check_cancelled(cancelled)
                    if hasattr(response, 'mark_completed'):
                        response.mark_completed()
                except Exception as exc:
                    check_cancelled(cancelled)
                    if hasattr(response, 'mark_failed'):
                        response.mark_failed(exc)
                    raise
        except urllib.error.HTTPError as exc:
            try:
                raise ValueError(format_http_error(exc.code, exc.read(), exc.headers, secrets)) from None
            finally:
                exc.close()
        except (urllib.error.URLError, TimeoutError) as exc:
            if isinstance(exc, TimeoutError) or isinstance(getattr(exc, 'reason', None), TimeoutError):
                raise TimeoutError(_phase_timeout_error(records)) from None
            raise ValueError('无法连接供应商：' + safe_text(str(exc), secrets)) from None
        except (http.client.IncompleteRead, http.client.RemoteDisconnected, ConnectionError) as exc:
            raise ConnectionError(STREAM_INTERRUPTED_ERROR) from exc
        except ValueError as exc:
            if 'Upstream stream ended before completion' in str(exc):
                raise ConnectionError(STREAM_INCOMPLETE_ERROR) from exc
            raise

    @staticmethod
    def to_anthropic_message(m):
        if m["role"] == "tool":
            return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m.get("content", "")}]}
        value = m.get("content")
        content = []
        if isinstance(value, str) and value:
            content.append({"type": "text", "text": value})
        elif isinstance(value, list):
            for block in value:
                if block.get("type") == "text":
                    content.append(block)
                elif block.get("type") == "image_url":
                    url = block["image_url"]["url"]
                    if not url.startswith("data:") or ";base64," not in url:
                        raise ValueError("图片必须以本机附件的 base64 数据提供")
                    head, data = url.split(",", 1)
                    content.append({"type": "image", "source": {"type": "base64", "media_type": head[5:].split(";")[0], "data": data}})
        for call in m.get("tool_calls", []):
            arguments = call['function']['arguments']
            content.append({"type": "tool_use", "id": call["id"], "name": call["function"]["name"], "input": json.loads(arguments) if isinstance(arguments, str) else arguments})
        return {"role": m["role"], "content": content or [{"type": "text", "text": " "}]}

class GatewayHttpServer(ThreadingHTTPServer):
    request_queue_size = 128

    def server_bind(self):
        # The endpoints bind numeric IPv4 addresses. Reverse DNS on startup
        # can block the desktop or CLI host while the resolver is unavailable.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class ConversationGrants:
    """Private, renewable 15-minute admission leases. Active requests stay cancellable."""
    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}

    def issue(self, session, provider, model):
        if not session or not model or (not provider and model != GROUP_MODEL):
            raise ValueError("请先选择模型再发送，刚才的内容已保留。")
        self.revoke(session)
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.entries[session] = (token, provider, model, time.monotonic() + 900, set())
        return token

    def resolve(self, token):
        with self.lock:
            for session, (key, provider, model, end, _) in self.entries.items():
                if time.monotonic() < end and hmac.compare_digest(key.encode(), token.encode()):
                    return session, provider, model
        return None

    def renew(self, session, token):
        with self.lock:
            row = self.entries.get(session)
            now = time.monotonic()
            if not row or row[0] != token or row[3] <= now:
                return False
            self.entries[session] = (*row[:3], now + 900, row[4])
            return True

    def cancel(self, session):
        with self.lock:
            row = self.entries.get(session)
            active = tuple(row[4]) if row else ()
        for request in active:
            request.set()

    def attach(self, session, token, request):
        with self.lock:
            row = self.entries.get(session)
            if not row or row[0] != token or row[3] <= time.monotonic():
                raise RequestCancelled()
            self.entries[session] = (*row[:3], time.monotonic() + 900, row[4])
            row[4].add(request)

    def detach(self, session, request):
        with self.lock:
            if session in self.entries:
                self.entries[session][4].discard(request)

    def revoke(self, session):
        with self.lock:
            row = self.entries.pop(session, None)
        if row:
            for active in row[4]:
                active.set()

    def close(self):
        for session in list(self.entries):
            self.revoke(session)


class LocalServer:
    def __init__(self, gateway, port, token="", private=False, protocols=None, host="127.0.0.1", authenticator=None):
        if host not in ("127.0.0.1", "0.0.0.0") or (private and host != "127.0.0.1"):
            raise ValueError("内核通道仅允许本机访问；代理服务只支持本机或局域网监听")
        self.gateway, self.token, self.private = gateway, token, private
        self.data_grants = ConversationGrants()
        self.cowork_web_route = None
        self.cowork_web_tunnel = None
        self.study_tools_route = None
        self.host, self.authenticator = host, authenticator
        self.closed = False
        self.protocols = protocols or {"openai": True, "anthropic": True}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def upstream_error(self, error):
                result = upstream_failure(error)
                if owner.private and getattr(error, "quota_exhausted", False):
                    result.update(code="umeko_model_quota", message="[Umeko:model_quota] " + result["message"])
                elif owner.private and getattr(error, "gateway_timeout", False):
                    result.update(code="umeko_gateway_timeout", message="[Umeko:gateway_timeout] " + result["message"])
                elif owner.private and getattr(error, "stream_disconnect", False) and error.retryable:
                    result.update(code="umeko_stream_interrupted", message="[Umeko:stream_disconnect] " + result["message"])
                return result
            protocol_version = "HTTP/1.1"

            def handle(self):
                try:
                    super().handle()
                except (ConnectionError, TimeoutError):
                    pass

            def log_message(self, *_):
                pass

            def end_headers(self):
                origin = self.headers.get("Origin", "")
                parsed = urllib.parse.urlsplit(origin)
                local_origin = parsed.hostname in ("127.0.0.1", "localhost", "::1")
                if owner.host == "0.0.0.0" and not owner.private:
                    try:
                        local_origin = local_origin or ipaddress.ip_address(parsed.hostname).is_private
                    except ValueError:
                        pass
                if parsed.scheme in ("http", "https") and local_origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                    self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, x-api-key, anthropic-version")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                super().end_headers()

            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def respond(self, code, body):
                raw = json.dumps(body, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def bind_data_request(self, body):
                if not self.data_scope:
                    return
                _, provider, model = self.data_scope
                if not isinstance(body, dict):
                    raise ValueError("Invalid request body")
                for key in list(body):
                    if key.startswith('_umeko_'):
                        del body[key]
                body["model"] = model
                if model != GROUP_MODEL:
                    body["_umeko_provider"] = provider

            def authorized(self):
                self.data_scope = None
                if owner.closed:
                    self.close_connection = True
                    return False
                value = self.headers.get("Authorization", "")
                supplied = value[7:] if value.startswith("Bearer ") else self.headers.get("x-api-key", "")
                if owner.private and self.command == "POST" and self.path == "/v1/chat/completions" and value.startswith("Bearer "):
                    self.data_scope = owner.data_grants.resolve(supplied)
                    if self.data_scope:
                        self.data_token = supplied
                        return True
                if owner.authenticator:
                    return owner.authenticator(supplied)
                return bool(supplied) and hmac.compare_digest(supplied.encode("utf-8"), owner.token.encode("utf-8"))

            def do_CONNECT(self):
                self.close_connection = True
                if not owner.private or not owner.cowork_web_tunnel or self.headers.get("Origin"):
                    return self.send_error(404)
                if not self.authorized():
                    return self.send_error(401)
                owner.cowork_web_tunnel(self)

            def do_GET(self):
                if not self.authorized():
                    return self.respond(401, {"error": {"message": "Invalid API key", "type": "authentication_error"}})
                if self.path in ("/v1/models", "/models"):
                    models = owner.gateway.models(include_hidden=owner.private)
                    if not owner.private and owner.protocols["openai"]:
                        models += owner.gateway.embedding_models()
                    return self.respond(200, {"object": "list", "data": models})
                if self.path == "/":
                    return self.respond(200, {"status": "running", "name": "Umeko"})
                self.respond(404, {"error": {"message": "Not found"}})

            def do_POST(self):
                if not self.authorized():
                    return self.respond(401, {"error": {"message": "Invalid API key", "type": "authentication_error"}})
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    scoped_route = {
                        '/umeko/cowork-web-route': owner.cowork_web_route,
                        '/umeko/study-tools': owner.study_tools_route,
                    }
                    scoped_request = self.path in scoped_route
                    embedding_route = self.path in ("/v1/embeddings", "/embeddings")
                    if scoped_request and (not owner.private or not scoped_route[self.path] or self.headers.get('Origin')):
                        return self.respond(404, {"error": {"message": "Not found"}})
                    if not 0 < size <= (16384 if scoped_request else 4 * 1024 * 1024 if embedding_route else 32_000_000):
                        self.close_connection = True
                        return self.respond(413, {"error": {"message": "Invalid request size"}})
                    self.connection.settimeout(100)
                    try:
                        body = json.loads(self.rfile.read(size))
                    finally:
                        # Only bound reading the local request body; active streams follow the provider's idle timeout.
                        self.connection.settimeout(None)
                    self.bind_data_request(body)
                    if scoped_request:
                        return self.respond(200, scoped_route[self.path](body))
                    if self.path == '/umeko/generate' and owner.private:
                        if isinstance(body, dict) and body.get('kind') == 'video':
                            return self.request_call(lambda: self.stream_generation(body))
                        result = self.request_call(lambda: owner.gateway.generate(body))
                        return self.respond(200, result)
                    if self.path == '/umeko/recognize-audio' and owner.private:
                        from .transcription import recognize_request
                        if not isinstance(body, dict):
                            raise ValueError('无效的音频识别请求')
                        return self.respond(200, self.request_call(lambda: owner.gateway.multimodal_request(body, 'transcription', recognize_request)))
                    if self.path == '/umeko/analyze-video' and owner.private:
                        from .multimodal_understanding import analyze_video_request
                        if not isinstance(body, dict):
                            raise ValueError('无效的视频理解请求')
                        return self.respond(200, self.request_call(lambda: owner.gateway.multimodal_request(body, 'videoUnderstanding', analyze_video_request)))
                    if self.path == '/umeko/analyze-audio' and owner.private:
                        from .multimodal_understanding import analyze_audio_request
                        if not isinstance(body, dict):
                            raise ValueError('无效的音频理解请求')
                        return self.respond(200, self.request_call(lambda: owner.gateway.multimodal_request(body, 'audioUnderstanding', analyze_audio_request)))
                    if self.path == '/umeko/fast-decision' and owner.private:
                        from .multimodal_understanding import fast_decision_request
                        if not isinstance(body, dict):
                            raise ValueError('无效的快速决策请求')
                        return self.respond(200, self.request_call(lambda: owner.gateway.multimodal_request(body, 'decision', fast_decision_request)))
                    if embedding_route:
                        if not owner.protocols["openai"]:
                            return self.respond(404, {"error": {"message": "Protocol disabled"}})
                        try:
                            result = self.request_call(lambda: owner.gateway.embeddings(body))
                        except ProviderError as error:
                            return self.respond(502, {"error": {"type": "upstream_error", "message": str(error)[:300]}})
                        return self.respond(200, result)
                    if self.path not in ("/v1/chat/completions", "/v1/messages", "/chat/completions", "/messages"):
                        return self.respond(404, {"error": {"message": "Not found"}})
                    anth = self.path in ("/v1/messages", "/messages")
                    if not owner.protocols["anthropic" if anth else "openai"]:
                        return self.respond(404, {"error": {"message": "Protocol disabled"}})
                    messages = body["messages"]
                    if not isinstance(messages, list) or not messages:
                        raise ValueError("messages 必须是非空数组")
                    if anth:
                        messages = anthropic_to_openai(messages)
                        if body.get("system"):
                            system = body["system"]
                            if isinstance(system, list):
                                system = "\n".join(c.get("text", "") for c in system)
                            messages.insert(0, {"role": "system", "content": system})
                    tools = body.get("tools", [])
                    tools = [{"name": t["name"], "description": t.get("description", ""), "parameters": t["input_schema"]} for t in tools] if anth else [t["function"] for t in tools]
                    parameters = {key: value for key, value in body.items()
                                  if key not in ('model', 'messages', 'tools', 'max_tokens', 'system', 'output_config', 'stop_sequences')
                                  and not key.startswith('_umeko_')}
                    if owner.private and '_umeko_auto_parameters' in body:
                        automatic = body['_umeko_auto_parameters']
                        allowed = {'tool_choice', 'parallel_tool_calls', 'response_format', 'stream_options',
                                   'temperature', 'top_p', 'top_k', 'seed', 'n', 'user', 'dimensions', 'max_tokens',
                                   'max_completion_tokens', 'stream', 'reasoning_effort', 'thinking', 'reasoning',
                                   'enable_thinking', 'enable_reasoning', 'chat_template_kwargs'}
                        if not isinstance(automatic, list) or any(not isinstance(key, str) or key not in allowed for key in automatic):
                            raise ValueError('Invalid automatic parameter metadata')
                        parameters['_umeko_auto_parameters'] = automatic
                    if owner.private and "_umeko_reasoning_effort" in body:
                        effort = body["_umeko_reasoning_effort"]
                        if not isinstance(effort, str) or not effort:
                            raise ValueError("Invalid private reasoning effort")
                        parameters["_umeko_reasoning_effort"] = effort
                    if owner.private and "_umeko_compaction" in body:
                        preference = body["_umeko_compaction"]
                        if not valid_preference(preference):
                            raise ValueError("Invalid compaction reasoning preference")
                        parameters["_umeko_compaction"] = preference
                    if owner.private and '_umeko_image_session' in body:
                        session = body['_umeko_image_session']
                        if not isinstance(session, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', session):
                            raise ValueError('Invalid private image session identity')
                        parameters['_umeko_image_session'] = session
                    if owner.private and body.get('_umeko_gateway_continuation') is True:
                        parameters['_umeko_gateway_continuation'] = True
                    if anth and "effort" in body.get("output_config", {}):
                        parameters["reasoning_effort"] = body["output_config"]["effort"]
                    if anth and "stop_sequences" in body:
                        parameters["stop"] = body["stop_sequences"]
                    if anth and isinstance(parameters.get("tool_choice"), dict):
                        choice = parameters["tool_choice"]
                        if "disable_parallel_tool_use" in choice:
                            parameters["parallel_tool_calls"] = not choice["disable_parallel_tool_use"]
                        parameters["tool_choice"] = {"type": "function", "function": {"name": choice["name"]}} if choice.get("type") == "tool" else {"any": "required"}.get(choice.get("type"), choice.get("type", "auto"))
                    max_tokens = body.get('max_tokens', body.get('max_completion_tokens'))
                    if max_tokens is not None and (type(max_tokens) is not int or max_tokens <= 0):
                        raise ValueError('max_tokens must be a positive integer')
                    provider_id = body.get('_umeko_provider') if owner.private else None
                    if provider_id is not None and not isinstance(provider_id, str):
                        raise ValueError('Invalid private provider identity')
                    alias = body["model"]
                    # Only the private bridge and scoped data tools can opt out of chat notices.
                    auxiliary = owner.private and (self.data_scope is not None or body.get('_umeko_auxiliary') is True)
                    if owner.private and not provider_id and alias == GROUP_MODEL:
                        events = owner.gateway.group_events(messages, tools, max_tokens, parameters,
                                                            auxiliary=auxiliary)
                        if body.get("stream"):
                            return self.stream_events(events, alias, anth)
                        result = self.request_call(lambda: owner.gateway._completion(events))
                    else:
                        if body.get("stream"):
                            events = owner.gateway.events(alias, messages, tools, max_tokens, provider_id=provider_id,
                                                          parameters=parameters, auxiliary=auxiliary)
                            return self.stream_events(events, alias, anth)
                        result = self.request_call(lambda: owner.gateway.complete(
                            alias, messages, tools, max_tokens, provider_id=provider_id, parameters=parameters,
                            auxiliary=auxiliary))
                    self.respond(200, anthropic_response(result, body["model"]) if anth else openai_response(result, body["model"]))
                except IntegrationRequired as exc:
                    self.respond(422 if owner.private else 503, {"error": {"type": "integration_required", "message": str(exc)}})
                except PermissionError as exc:
                    self.respond(403, {"error": {"type": "permission_error", "message": str(exc)}})
                except RequestFailure as exc:
                    self.respond(503 if exc.retryable else 400, {"error": self.upstream_error(exc)})
                except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                    self.respond(400, {"error": {"type": "invalid_request_error", "message": str(exc)[:300]}})
                except (ConnectionError, RequestCancelled):
                    pass
                except Exception:
                    self.respond(502, {"error": {"type": "upstream_error", "message": "请求失败，请检查适配器或供应商配置"}})

            def stream_generation(self, body):
                # Keep one ordinary tool call alive. Progress travels through
                # Pi's existing tool updates; disconnect uses request_call's
                # cancellation scope, just like other streaming requests.
                from umeko_provider_sdk import current_request_cancelled
                from .generation import GenerationCancelled
                cancelled = current_request_cancelled()
                self.send_response(200)
                self.send_header('Content-Type', 'application/x-ndjson')
                self.send_header('Cache-Control', 'no-cache')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True

                def send(value):
                    if cancelled.is_set():
                        raise GenerationCancelled('生成已取消')
                    try:
                        self.wfile.write((json.dumps(value, ensure_ascii=False) + '\n').encode())
                        self.wfile.flush()
                    except OSError:
                        cancelled.set()
                        raise GenerationCancelled('生成已取消') from None

                try:
                    result = owner.gateway.generate(body, lambda job: send({'type': 'progress', **job}))
                    send({'type': 'result', 'result': result})
                except GenerationCancelled:
                    pass
                except RequestFailure as exc:
                    send({'type': 'error', 'error': upstream_failure(exc)})
                except (ValueError, KeyError, TypeError) as exc:
                    send({'type': 'error', 'error': {'message': str(exc)[:300]}})
                except Exception:
                    send({'type': 'error', 'error': {'message': '请求失败，请检查适配器或供应商配置'}})

            def stream_events(self, events, model, anth):
                return self.request_call(lambda: self._stream_events(events, model, anth))

            def request_call(self, function):
                cancelled, finished = RequestCancellation(), threading.Event()

                def disconnected():
                    # A provider can be quiet before its first token. Detect
                    # peer closure independently of writes to the SSE socket.
                    while not finished.wait(0.1):
                        try:
                            if owner.closed or (select.select([self.connection], [], [], 0)[0]
                                                and not self.connection.recv(1, socket.MSG_PEEK)):
                                cancelled.set()
                                return
                        except (OSError, ValueError):
                            cancelled.set()
                            return

                watcher = threading.Thread(target=disconnected, daemon=True)
                watcher.start()
                try:
                    if self.data_scope:
                        owner.data_grants.attach(self.data_scope[0], self.data_token, cancelled)
                    with request_scope(cancelled):
                        try:
                            result = function()
                        except Exception:
                            check_cancelled(cancelled)
                            raise
                        check_cancelled(cancelled)
                        return result
                finally:
                    if self.data_scope:
                        owner.data_grants.detach(self.data_scope[0], cancelled)
                    finished.set()
                    watcher.join(timeout=1)
                    cancelled.close()
                    if cancelled.is_set():
                        self.close_connection = True

            def _stream_events(self, events, model, anth):
                # Fetch the first event before committing a 200 response, so login errors
                # retain their HTTP status. Later failures become explicit SSE errors.
                iterator = iter(events)
                cancelled = current_request_cancelled()
                started = False

                def event(data, kind=None):
                    check_cancelled(cancelled)
                    raw = (f"event: {kind}\n" if kind else "") + "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"
                    self.wfile.write(raw.encode())
                    self.wfile.flush()
                try:
                    first = next(iterator, None)
                    check_cancelled(cancelled)

                    def source():
                        if first is not None:
                            yield first
                        yield from iterator

                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    started = True
                    if anth:
                        for item in openai_events_to_anthropic(source(), model, "msg_" + uuid.uuid4().hex):
                            event(item, item["type"])
                    else:
                        common = {"id": "chatcmpl-" + uuid.uuid4().hex, "object": "chat.completion.chunk", "created": int(time.time()), "model": model}
                        for item in source():
                            if item.get("error"):
                                raise ValueError("上游流返回错误")
                            if any("message" in c for c in item.get("choices", [])):
                                choice = item["choices"][0]
                                delta = choice["message"]
                                if delta.get("tool_calls"):
                                    delta = {**delta, "tool_calls": [{"index": i, **c} for i, c in enumerate(delta["tool_calls"])]}
                                event({**common, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
                                event({**common, "choices": [{"index": 0, "delta": {}, "finish_reason": choice.get("finish_reason", "stop")}], "usage": item.get("usage", {})})
                            else:
                                event({**item, **common})
                        check_cancelled(cancelled)
                        self.wfile.write(b"data: [DONE]\n\n")
                except ConnectionError:
                    cancelled.set()
                except RequestCancelled:
                    pass
                except Exception as failure:
                    if not started:
                        raise
                    event({"type": "error", "error": self.upstream_error(failure)}, "error" if anth else None)
                finally:
                    iterator.close() if hasattr(iterator, "close") else None
                    self.close_connection = True

        self.httpd = GatewayHttpServer((host, port), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        # The private listener closes synchronously on the UI thread.
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True,
                                       kwargs={'poll_interval': 0.01} if private else {})
        self.thread.start()

    def close(self):
        self.closed = True
        self.data_grants.close()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        if isinstance(self.gateway, Gateway):
            self.gateway.close()


def openai_response(result, model):
    msg = {"role": "assistant", "content": result.text or None}
    if result.thinking:
        msg["reasoning_content"] = result.thinking
    if result.tool_calls:
        msg["tool_calls"] = [
            {"id": t["id"], "type": "function",
             "function": {"name": t["name"], "arguments": json.dumps(t["arguments"])},
             **({"extra_content": t["extra_content"]} if "extra_content" in t else {})}
            for t in result.tool_calls
        ]
    return {"id": "chatcmpl-" + uuid.uuid4().hex, "object": "chat.completion", "created": int(time.time()), "model": model,
            "choices": [{"index": 0, "message": msg, "finish_reason": "length" if result.finish_reason == "length" else "tool_calls" if result.tool_calls else result.finish_reason}],
            "usage": {"prompt_tokens": result.input_tokens, "completion_tokens": result.output_tokens, "total_tokens": result.input_tokens + result.output_tokens}}


def anthropic_response(result, model):
    content = ([{"type": "text", "text": result.text}] if result.text else []) + [{"type": "tool_use", "id": t["id"], "name": t["name"], "input": t["arguments"]} for t in result.tool_calls]
    if result.thinking:
        content.insert(0, {"type": "thinking", "thinking": result.thinking})
    return {"id": "msg_" + uuid.uuid4().hex, "type": "message", "role": "assistant", "model": model, "content": content,
            "stop_reason": "max_tokens" if result.finish_reason == "length" else "tool_use" if result.tool_calls else "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": result.input_tokens, "output_tokens": result.output_tokens}}


def anthropic_to_openai(messages):
    output = []
    for m in messages:
        if isinstance(m.get("content"), str):
            output.append(m)
            continue
        text, calls, results = [], [], []
        for c in m.get("content", []):
            if c["type"] == "text":
                text.append(c["text"])
            elif c["type"] == "tool_use":
                calls.append({"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["input"])}})
            elif c["type"] == "tool_result":
                val = c["content"]
                results.append({"role": "tool", "tool_call_id": c["tool_use_id"], "content": val if isinstance(val, str) else "\n".join(b.get("text", "") for b in val)})
            elif c["type"] == "image" and c["source"]["type"] == "base64":
                source = c["source"]
                text.append({"type": "image_url", "image_url": {"url": "data:" + source["media_type"] + ";base64," + source["data"]}})
            else:
                raise ValueError("当前仅支持文本与工具调用内容")
        if text or calls:
            content = "\n".join(text) if all(isinstance(t, str) for t in text) else [{"type": "text", "text": t} if isinstance(t, str) else t for t in text]
            msg = {"role": m["role"], "content": content}
            if calls:
                msg["tool_calls"] = calls
            output.append(msg)
        output.extend(results)
    return output
