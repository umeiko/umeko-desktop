# Context windows and compaction

Automatic compaction uses Pi’s native policy and the current model’s effective
context window. The Agent settings toggle controls whether it runs. Pi’s
reserve and retention settings apply as configured in Pi.

## Provider-reported limits

For OpenAI-compatible and Anthropic-compatible accounts, save the account, open
its model mappings and select **Refresh model information**. This reads the
provider's `/models` catalog (Anthropic uses `/v1/models` unless the configured
base already ends in `/v1`) and updates metadata for matching model IDs while
keeping your mappings. Anthropic-style `has_more` / `last_id` pagination is
supported. Imported providers supply the same information during their normal
model refresh.

Recognized fields are `max_model_len`, `context_length`, `context_window`,
`max_context_length`, `max_input_tokens`, `contextWindow` and `inputTokenLimit`.
The same fields are recognized inside `top_provider`, `limits`, `capabilities`,
`model_info`, `metadata` and `parameters` (up to three nested containers), for
example `top_provider.context_length` and `model_info.max_input_tokens`. If
several input/context capacities are reported, the smallest one is used;
output-only limits are skipped. Without valid metadata, the model-name
suggestion applies.

An example of a nested catalog field is documented in the
[OpenRouter model-list response](https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties).

The saved `providerContextWindow` is read-only metadata. In automatic mode it
takes precedence over model-name suggestions and the 128,000-token fallback.
A context window you set yourself takes precedence over both.

## Manual compaction and history

Hover over the context-usage circle below the composer to inspect usage. Click
the circle and choose **Compact context**. The action is available while the
current conversation is idle. It uses Pi’s compaction and keeps the composer
draft. The Agent can also run native commands through `umeko_desktop` with operation `pi.run`.

**Choose compaction model** in the same menu sets the summarizer for this
conversation only. **Follow main chat** is the default. A specific choice
persists across restarts and chat model changes. Manual, automatic and background
compaction send the history to that model starting with the next summary.
The main model still determines the context window and compaction threshold.

Automatic and manual compaction create a muted, collapsible event at their
chronological position in history. The event updates from progress to success
or failure. Expand it to inspect the summary, errors and before/after token
estimates. These events are shown locally only; the model does not receive them.
They survive reopening and history paging. The temporary composer status
clears when compaction finishes. Post-compaction token counts are Pi estimates.

## Experimental async auto-compaction

Open the context-usage circle menu below the composer to enable **Async auto-compaction**
(opt-in, off by default). When enabled alongside automatic compaction, Umeko triggers
background summarization ahead of Pi’s blocking synchronous threshold using an adaptive
ratio scaled to the active model’s context window (62% for ≤64k, 68% for ≤128k, 72% for
≤256k, 75% for ≤512k, 78% for >512k, clamped safely below `contextWindow - reserveTokens`).
While summarizing in the background, the context ring pulses softly and the chat displays
a muted **Compacting in background** tag while normal messages continue unimpeded. Once
summarization completes, Umeko commits a native Pi compaction entry at the current leaf so
newly added messages are spliced cleanly at the bottom, and displays a muted
**Compaction completed** tag.

---

自动压缩沿用 Pi 原生策略，使用当前模型的有效上下文窗口；Pi 的预留和近期保留设置
照常生效。供应商报告的窗口可单独刷新；没有手动设置时优先使用服务端值，没有服务端
值时按模型名匹配或使用 128000 默认值。

悬停输入框底部的上下文圆环可查看用量，点击后选择“压缩上下文”。该操作在当前会话
空闲时可用，输入框草稿保持不变。Agent 也可以通过 `umeko_desktop` 的 `pi.run` 使用原生命令。

同一菜单的“选择压缩模型”默认“跟随主会话”。单独选择后，从下一次压缩起，手动、自动和
后台压缩都会将待压缩的历史消息发送给所选模型。设置只保存在当前会话中，更换聊天模型或
重启后仍然有效。上下文窗口和触发阈值仍由主模型决定。再次选择“跟随主会话”即可恢复默认。

自动和手动压缩均在历史中显示可展开事件，从进行中更新为成功或失败；展开可查看
摘要、错误和压缩前后 token 估计值。这些事件只在本地显示，模型收不到；重开会话和
分页后仍保留。

点击输入框底部的上下文圆环可开启实验性的“异步自动压缩”（默认关闭）。开启后，
系统按当前模型的上下文窗口自适应提前触发后台压缩（≤64k 约 62%、≤128k 约 68%、
≤256k 约 72%、≤512k 约 75%、>512k 约 78%，并始终预留低于 Pi 同步阈值的安全余量）。
后台压缩进行时圆环呈现呼吸效果，聊天区域插入灰色“正在后台压缩中”标签且不打断对话；
完成后自动将期间产生的新上下文拼接在底部，并显示“已完成压缩”标签。
