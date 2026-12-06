"""Incremental SSE and compatible OpenAI/Anthropic message conversion."""
from __future__ import annotations

import json


def chat_completion_messages(messages):
    """Give tool-only assistant turns explicit text for strict compatible APIs.

    Pi emits null content on these turns. Preserve their calls and reasoning,
    and adapt only the outgoing representation, never the stored conversation.
    """
    return [{**message, "content": ""}
            if message.get("role") == "assistant" and message.get("tool_calls")
            and message.get("content") is None else message for message in messages]


from umeko_provider_sdk.streaming import iter_sse, response_events, collect_openai, normalize_openai_events, tool_arguments, upstream_error


def cache_control(block):
    return {"cache_control": block["cache_control"]} if "cache_control" in block else {}


def _blocks(content):
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    return content or []


def _anthropic_top_level_blocks(body):
    yield from body.get("tools") or []
    yield from _blocks(body.get("system"))
    for message in body.get("messages", []):
        yield from _blocks(message.get("content"))


def _with_tool_result_blocks(blocks):
    for block in blocks:
        yield block
        if block.get("type") == "tool_result":
            yield from _with_tool_result_blocks(_blocks(block.get("content")))


def anthropic_cache_blocks(body):
    yield from _with_tool_result_blocks(_anthropic_top_level_blocks(body))


def add_anthropic_cache_control(body):
    if "cache_control" in body:
        return False
    blocks = list(_anthropic_top_level_blocks(body))
    if sum(block.get("cache_control") is not None for block in _with_tool_result_blocks(blocks)) >= 4:
        return False
    last = next((block for block in reversed(blocks)
                 if block.get("type") not in ("thinking", "redacted_thinking")
                 and (block.get("type") != "text" or block.get("text"))), None)
    if last is None or (last.get("cache_control") or {}).get("ttl", "5m") != "5m":
        return False
    body["cache_control"] = {"type": "ephemeral"}
    return True


def anthropic_usage_to_openai(usage):
    read = usage.get("cache_read_input_tokens") or 0
    write = usage.get("cache_creation_input_tokens") or 0
    prompt = (usage.get("input_tokens") or 0) + read + write
    output = usage.get("output_tokens") or 0
    result = {"prompt_tokens": prompt, "completion_tokens": output, "total_tokens": prompt + output}
    if "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage:
        result["prompt_tokens_details"] = {"cached_tokens": read, "cache_write_tokens": write}
    return result


def openai_usage_to_anthropic(usage):
    details = usage.get("prompt_tokens_details") or {}
    read, write = details.get("cached_tokens"), details.get("cache_write_tokens")
    result = {"input_tokens": max(0, (usage.get("prompt_tokens") or 0) - (read or 0) - (write or 0)),
              "output_tokens": usage.get("completion_tokens") or 0}
    if read is not None:
        result["cache_read_input_tokens"] = read
    if write is not None:
        result["cache_creation_input_tokens"] = write
    return result


_ANTHROPIC_COUNTERS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def _merge_cumulative_usage(usage, latest, fields):
    for key in fields:
        value = latest.get(key)
        if isinstance(value, (int, float)):
            usage[key] = max(value, usage.get(key, value))


def anthropic_events_to_openai(events):
    yield from normalize_openai_events(_anthropic_events_to_openai(events))


def _anthropic_events_to_openai(events):
    tool_indices, next_tool = {}, 0
    usage, finish = {}, None
    for event in events:
        kind = event.get("type")
        if kind == "error":
            raise upstream_error(event)
        delta = {}
        if kind == "message_start":
            _merge_cumulative_usage(usage, event["message"].get("usage") or {}, _ANTHROPIC_COUNTERS)
            delta = {"role": "assistant"}
        elif kind == "content_block_start" and event["content_block"]["type"] == "tool_use":
            block = event["content_block"]
            tool_indices[event["index"]] = next_tool
            delta = {"tool_calls": [{"index": next_tool, "id": block["id"], "type": "function", "function": {"name": block["name"], "arguments": tool_arguments(block['input']) if block.get('input') else ""}}]}
            next_tool += 1
        elif kind == "content_block_start" and event["content_block"]["type"] == "thinking":
            delta = {"reasoning_content": event["content_block"].get("thinking", "")}
        elif kind == "content_block_delta":
            part = event["delta"]
            if part["type"] == "text_delta":
                delta = {"content": part["text"]}
            elif part["type"] == "thinking_delta":
                delta = {"reasoning_content": part["thinking"]}
            elif part["type"] == "input_json_delta":
                delta = {"tool_calls": [{"index": tool_indices[event["index"]], "function": {"arguments": part["partial_json"]}}]}
        elif kind == "message_delta":
            reason = event["delta"].get("stop_reason")
            if reason or finish is None:
                finish = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length", "tool_use": "tool_calls"}.get(reason, "stop")
            _merge_cumulative_usage(usage, event.get("usage") or {}, _ANTHROPIC_COUNTERS)
        elif kind == "message_stop":
            break
        elif event.get("content") is not None:
            calls, text, thinking = [], [], []
            for block in event["content"]:
                if block["type"] == "text":
                    text.append(block["text"])
                elif block["type"] == "thinking":
                    thinking.append(block.get("thinking", ""))
                elif block["type"] == "tool_use":
                    calls.append({"id": block["id"], "type": "function", "function": {"name": block["name"], "arguments": json.dumps(block["input"])}})
            yield {"choices": [{"message": {"role": "assistant", "content": "".join(text), "tool_calls": calls, **({"reasoning_content": "".join(thinking)} if thinking else {})}, "finish_reason": {"tool_use": "tool_calls", "max_tokens": "length"}.get(event.get("stop_reason"), "stop")}],
                   "usage": anthropic_usage_to_openai(event.get("usage") or {})}
            continue
        if delta:
            yield {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
    if finish is not None:
        yield {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
               "usage": anthropic_usage_to_openai(usage)}


def openai_events_to_anthropic(events, model, message_id):
    yield {"type": "message_start", "message": {"id": message_id, "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 0, "output_tokens": 0}}}
    blocks, tools, next_index, text_index, thinking_index = [], {}, 0, None, None
    finish, usage, cache_details = "end_turn", {}, {}
    for event in normalize_openai_events(events):
        latest = event.get("usage") or {}
        _merge_cumulative_usage(usage, latest, ("prompt_tokens", "completion_tokens"))
        _merge_cumulative_usage(cache_details, latest.get("prompt_tokens_details") or {}, ("cached_tokens", "cache_write_tokens"))
        for choice in event.get("choices", []):
            delta = choice.get("delta") or choice.get("message") or {}
            thinking = delta.get("reasoning_content") or delta.get("reasoning") or delta.get("reasoning_text")
            if thinking:
                if thinking_index is None:
                    thinking_index = next_index; next_index += 1; blocks.append(thinking_index)
                    yield {"type": "content_block_start", "index": thinking_index, "content_block": {"type": "thinking", "thinking": ""}}
                yield {"type": "content_block_delta", "index": thinking_index, "delta": {"type": "thinking_delta", "thinking": thinking}}
            if delta.get("content"):
                if text_index is None:
                    text_index = next_index; next_index += 1; blocks.append(text_index)
                    yield {"type": "content_block_start", "index": text_index, "content_block": {"type": "text", "text": ""}}
                yield {"type": "content_block_delta", "index": text_index, "delta": {"type": "text_delta", "text": delta["content"]}}
            for fallback_index, call in enumerate(delta.get("tool_calls", [])):
                key = call.get("index", fallback_index)
                if key not in tools:
                    tools[key] = next_index; next_index += 1; blocks.append(tools[key])
                    yield {"type": "content_block_start", "index": tools[key], "content_block": {"type": "tool_use", "id": call["id"], "name": call["function"]["name"], "input": {}}}
                arguments = call.get("function", {}).get("arguments")
                if arguments:
                    yield {"type": "content_block_delta", "index": tools[key], "delta": {"type": "input_json_delta", "partial_json": arguments}}
            if choice.get("finish_reason"):
                finish = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use"}.get(choice["finish_reason"], "end_turn")
    for index in blocks:
        yield {"type": "content_block_stop", "index": index}
    yield {"type": "message_delta", "delta": {"stop_reason": finish, "stop_sequence": None},
           "usage": openai_usage_to_anthropic({**usage, "prompt_tokens_details": cache_details})}
    yield {"type": "message_stop"}
