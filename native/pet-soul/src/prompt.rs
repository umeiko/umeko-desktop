//! Zero-Label dynamic prompt assembler, resilient LLM JSON parser,
//! hard disgust/inertia state-delta clamps, and Sleep-Time consolidation codec.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::gate::GateDecision;
use crate::hooks::ProactiveCandidate;
use crate::model::{
    clamp_i32, ActionTier, Emotion, Episode, MemoryItem, SoulState, StateDelta,
};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PreparedPrompt {
    pub system_prompt: String,
    pub user_prompt: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NormalizedReply {
    pub inner_thought: String,
    pub action: ActionTier,
    pub whisper_icon: String,
    pub whisper_hint: String,
    pub emotion: Emotion,
    pub bubbles: Vec<String>,
    pub quick_replies: Vec<String>,
    pub state_delta: StateDelta,
    pub resolved_disgust: bool,
    pub memory_note: String,
    /// True when the raw LLM response could not be parsed cleanly (host may retry once).
    pub needs_retry: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SleepOutcome {
    pub updated_user_md: Option<String>,
    pub new_memories: Vec<SleepMemoryCandidate>,
    pub diary_title: String,
    pub diary_body: String,
    pub wake_bubble: String,
    pub needs_retry: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SleepMemoryCandidate {
    pub text: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub emotion: String,
    #[serde(default)]
    pub valid_until: String,
}

pub fn natural_time_word(local_hour: u8) -> &'static str {
    match local_hour {
        6..=10 => "早上",
        11..=16 => "下午",
        17..=20 => "傍晚天快黑了",
        _ => "大半夜了",
    }
}

/// Assemble the Zero-Label system prompt for direct chat or proactive wakeup.
pub fn assemble_system_prompt(
    soul_md: &str,
    user_md: &str,
    memories: &[MemoryItem],
    state: &SoulState,
    local_hour: u8,
    extra_cue: &str,
) -> String {
    let mem_block = if memories.is_empty() {
        "（还没积攒多少共同记忆）".to_string()
    } else {
        memories
            .iter()
            .rev()
            .take(16)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .enumerate()
            .map(|(i, m)| format!("{}. {}", i + 1, m.text))
            .collect::<Vec<_>>()
            .join("\n")
    };

    let backoff_note = if state.backoff_level > 0 {
        "\n- 刚才对方表示在忙，说话轻一点、别粘人。"
    } else {
        ""
    };

    let extra_block = if extra_cue.trim().is_empty() {
        String::new()
    } else {
        format!("\n### 刚刚发生的小细节\n{}\n", extra_cue.trim())
    };

    format!(
        r#"{soul_md}

---
## 此刻眼前的情况（纯客观事实，不要把这些词直接念出来）
- 时间：现在是{time_word}
- 你此刻的感受：{feeling}
- 你和眼前这个人的熟络程度：{rel_ctx}{backoff_note}

### 你对这个人的了解
{user_md}

### 你们之间真实发生过的事
{mem_block}
{extra_block}
---
## 输出格式（仅输出单个合法 JSON，无 Markdown 代码块）
{{
  "inner_thought": "这一秒脑海里闪过的真实念头（10-45字，第一人称口语）",
  "action": "speak | whisper_l1 | silent_l0",
  "whisper_icon": "仅 whisper_l1 时填单个 emoji（如 🍵 💭 🌙）",
  "whisper_hint": "仅 whisper_l1 时填 3-6 字轻提示",
  "emotion": "warm | happy | playful | shy | care | worry | pout | disgust | sleepy | proud",
  "bubbles": ["按真人聊天随口说 1 到 3 条极短句子，平时一句够说就只放 1 条"],
  "quick_replies": ["给对方的 2-3 个自然接话选项（每条4-10字）；如果是 disgust 拒聊状态，必须返回 []"],
  "state_delta": {{ "mood": 0, "energy": 0, "bond": 0 }},
  "resolved_disgust": false,
  "memory_note": "仅当本轮出现值得长期记住的新事实且上面尚未记录时用一句话记下，否则空串"
}}
约束：
- 对方直接发消息时，action 必须为 speak 且 bubbles 至少 1 条。
- 遇到变态/恶心/下流内容时：emotion 必须设为 disgust，quick_replies 必须为 []，state_delta.mood 给 -15 到 -22，bond 给 -8 到 -12，直接鲜明厌恶并斩断话题，绝不追问细节、绝不讲大道理、绝不顺着聊下去。
- 只有在此前处于极度反感状态、且对方刚刚真正把误会解释清楚或诚恳道歉时，才把 resolved_disgust 设为 true；仅仅说「你听我说」「别生气」远远不够。"#,
        soul_md = soul_md.trim(),
        time_word = natural_time_word(local_hour),
        feeling = state.llm_feeling_text(),
        rel_ctx = state.stage.llm_context(),
        backoff_note = backoff_note,
        user_md = user_md.trim(),
        mem_block = mem_block,
        extra_block = extra_block,
    )
}

/// Build the final user-turn prompt for a proactive trigger so the LLM responds to
/// the new event instead of echoing the previous chat topic.
pub fn build_proactive_user_prompt(candidate: &ProactiveCandidate, gate: &GateDecision) -> String {
    let tier_hint = match gate.tier {
        ActionTier::SilentL0 => "此刻打扰成本偏高，建议选择 silent_l0 静默陪伴。",
        ActionTier::WhisperL1 => {
            "对方正在专注中，请把 action 设为 whisper_l1（只挂肩旁轻提示，不弹气泡打断；bubbles 里写等对方点开再看的话）。"
        }
        ActionTier::Speak => {
            "此刻是自然的任务切换间隙，可以用 speak 轻声冒 1–2 句短气泡，也可以视情况选择 silent_l0。"
        }
    };
    format!(
        "【此刻桌面刚发生的新事件】\n{}\n{}\n\n请完全针对这个新事件自然反应（不要重复上一轮聊过的话题），仅输出单个合法 JSON。",
        candidate.scene_cue, tier_hint
    )
}

/// Build the Sleep-Time Consolidation ("Agent Dreaming") prompt.
pub fn build_sleep_prompt(
    soul_md: &str,
    user_md: &str,
    memories: &[MemoryItem],
    episodes: &[Episode],
    recent_transcript: &str,
) -> String {
    let mem_lines = if memories.is_empty() {
        "（暂无）".to_string()
    } else {
        memories
            .iter()
            .map(|m| format!("- {}", m.text))
            .collect::<Vec<_>>()
            .join("\n")
    };
    let ep_lines = episodes
        .iter()
        .rev()
        .take(20)
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .map(|e| format!("- {}", e.summary))
        .collect::<Vec<_>>()
        .join("\n");

    format!(
        r#"{soul_md}

---
此刻你在空闲时安静回顾了今天和眼前这个人的相处，完成三件事：
1. 更新 USER.md（只写近期互动里真实发生过的事实，绝不编造没聊过的事；全程纯自然中文。如果对方已经说了名字或昵称，把「称呼」更新成真实称呼；如果对方明确不想透露名字，把「称呼」改为「对方不想说名字，平时直接叫『你』『喂』，不再追问」）。
2. 从今天提炼最多 3 条不与已有记忆重复的新长期记忆卡片。
3. 以你的第一人称口吻写一篇 60–120 字的简短手账（纯中文，有生活质感，无 AI 总结腔）。

当前 USER.md：
{user_md}

已有记忆：
{mem_lines}

近期相处片段：
{ep_lines}

近期对话摘录：
{transcript}

严格输出单个合法 JSON 对象（无 Markdown 代码块）：
{{
  "updated_user_md": "更新后的完整 USER.md",
  "new_memories": [
    {{ "text": "简洁记忆句", "category": "偏好|工作近况|情绪规律|共同经历", "emotion": "warm|happy|care|playful", "valid_until": "长期|本周|近期" }}
  ],
  "diary_title": "手账小标题（4-12字）",
  "diary_body": "手账正文（60-120字）",
  "wake_bubble": "整理完后的一句极简短状态语（可选，10-25字）"
}}"#,
        soul_md = soul_md.trim(),
        user_md = user_md.trim(),
        mem_lines = mem_lines,
        ep_lines = if ep_lines.is_empty() { "（暂无）" } else { &ep_lines },
        transcript = if recent_transcript.trim().is_empty() {
            "（暂无）"
        } else {
            recent_transcript.trim()
        },
    )
}

/// Extract a JSON object from raw LLM output (handles accidental code fences or prose prefix).
pub fn extract_json_object(raw: &str) -> Option<Value> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return None;
    }

    // Try fenced block first if present
    let candidate = if let Some(start) = trimmed.find("```") {
        let after = &trimmed[start + 3..];
        let body_start = after.find('\n').map(|i| i + 1).unwrap_or(0);
        let rest = &after[body_start..];
        if let Some(end) = rest.find("```") {
            rest[..end].trim()
        } else {
            rest.trim()
        }
    } else {
        trimmed
    };

    if let Ok(v) = serde_json::from_str::<Value>(candidate) {
        if v.is_object() {
            return Some(v);
        }
    }

    let first = candidate.find('{')?;
    let last = candidate.rfind('}')?;
    if last <= first {
        return None;
    }
    let slice = &candidate[first..=last];
    let v = serde_json::from_str::<Value>(slice).ok()?;
    if v.is_object() {
        Some(v)
    } else {
        None
    }
}

/// Normalize raw LLM reply, enforcing Zero-JSON-Leakage and `allow_silent`.
pub fn normalize_reply(raw: &str, allow_silent: bool) -> NormalizedReply {
    let parsed_opt = extract_json_object(raw);
    let needs_retry = parsed_opt.is_none();
    let obj = parsed_opt.unwrap_or(Value::Null);

    let mut action = match obj.get("action").and_then(Value::as_str).unwrap_or("speak") {
        "silent_l0" => ActionTier::SilentL0,
        "whisper_l1" => ActionTier::WhisperL1,
        _ => ActionTier::Speak,
    };
    if !allow_silent && action == ActionTier::SilentL0 {
        action = ActionTier::Speak;
    }

    let emotion = Emotion::parse(
        obj.get("emotion")
            .and_then(Value::as_str)
            .unwrap_or("warm"),
    );

    let mut bubbles: Vec<String> = obj
        .get("bubbles")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty() && !s.starts_with('{') && !s.starts_with("```"))
                .take(3)
                .map(ToString::to_string)
                .collect()
        })
        .unwrap_or_default();

    if bubbles.is_empty() && action != ActionTier::SilentL0 {
        let clean = raw.trim();
        if !clean.is_empty()
            && !clean.contains('{')
            && !clean.contains("\"inner_thought\"")
            && !clean.contains("```")
        {
            bubbles.push(clean.chars().take(48).collect());
        } else {
            bubbles.push("……嗯？怎么突然不说话了？".to_string());
        }
    }

    // Never emit eager follow-up pills when disgusted; never emit robotic canned fallback.
    let quick_replies: Vec<String> = if emotion == Emotion::Disgust {
        Vec::new()
    } else {
        obj.get("quick_replies")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(Value::as_str)
                    .map(str::trim)
                    .filter(|s| !s.is_empty() && s.chars().count() <= 16)
                    .take(3)
                    .map(ToString::to_string)
                    .collect()
            })
            .unwrap_or_default()
    };

    let delta_obj = obj.get("state_delta");
    let state_delta = StateDelta {
        mood: delta_obj
            .and_then(|d| d.get("mood"))
            .and_then(Value::as_i64)
            .unwrap_or(0) as i32,
        energy: delta_obj
            .and_then(|d| d.get("energy"))
            .and_then(Value::as_i64)
            .unwrap_or(0) as i32,
        bond: delta_obj
            .and_then(|d| d.get("bond"))
            .and_then(Value::as_i64)
            .unwrap_or(0) as i32,
    };

    NormalizedReply {
        inner_thought: obj
            .get("inner_thought")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("（看了你一眼）")
            .to_string(),
        action,
        whisper_icon: obj
            .get("whisper_icon")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("💭")
            .to_string(),
        whisper_hint: obj
            .get("whisper_hint")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("有句悄悄话")
            .to_string(),
        emotion,
        bubbles,
        quick_replies,
        state_delta,
        resolved_disgust: obj
            .get("resolved_disgust")
            .and_then(Value::as_bool)
            .unwrap_or(false),
        memory_note: obj
            .get("memory_note")
            .and_then(Value::as_str)
            .map(str::trim)
            .unwrap_or("")
            .to_string(),
        needs_retry,
    }
}

/// Apply state delta with hard emotional-inertia & disgust locks.
pub fn apply_state_delta(
    state: &mut SoulState,
    delta: &StateDelta,
    emotion: Emotion,
    resolved_disgust: bool,
) {
    let mut d_mood = clamp_i32(delta.mood, -22, 6);
    let d_energy = clamp_i32(delta.energy, -5, 5);
    let mut d_bond = clamp_i32(delta.bond, -12, 2);

    // Ensure disgust always applies meaningful penalty even if model forgot delta
    if emotion == Emotion::Disgust {
        d_mood = d_mood.min(-14);
        d_bond = d_bond.min(-8);
    }

    // Hard emotional-inertia lock: while disgust_turns > 0, vague pleas cannot boost mood/bond
    if state.disgust_turns > 0 {
        if emotion == Emotion::Disgust {
            d_mood = d_mood.min(-4);
            d_bond = d_bond.min(-2);
        } else if !resolved_disgust {
            d_mood = d_mood.min(0);
            d_bond = d_bond.min(0);
        } else {
            // Even a sincere clear-up only eases mood slightly; bond recovers slowly later
            d_mood = d_mood.min(3);
            d_bond = d_bond.min(0);
        }
    }

    state.mood = clamp_i32(state.mood + d_mood, 0, 100);
    state.energy = clamp_i32(state.energy + d_energy, 0, 100);
    state.bond = clamp_i32(state.bond + d_bond, 0, 100);
    state.last_emotion = emotion;
    state.sync_stage();

    if emotion == Emotion::Disgust || d_mood <= -12 {
        state.disgust_turns = (state.disgust_turns + 3).min(5);
        state.upset_turns = (state.upset_turns + 2).min(4);
    } else if resolved_disgust && state.disgust_turns > 0 {
        state.disgust_turns = state.disgust_turns.saturating_sub(2);
    } else if d_mood <= -4 {
        state.upset_turns = (state.upset_turns + 2).min(3);
    } else {
        state.disgust_turns = state.disgust_turns.saturating_sub(1);
        state.upset_turns = state.upset_turns.saturating_sub(1);
    }
}

pub fn parse_sleep_outcome(raw: &str) -> SleepOutcome {
    let parsed_opt = extract_json_object(raw);
    let needs_retry = parsed_opt.is_none();
    let obj = parsed_opt.unwrap_or(Value::Null);

    let updated_user_md = obj
        .get("updated_user_md")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| s.chars().count() > 12)
        .map(|s| format!("{}\n", s));

    let new_memories = obj
        .get("new_memories")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(|item| {
                    let text = item.get("text").and_then(Value::as_str)?.trim();
                    if text.is_empty() {
                        return None;
                    }
                    Some(SleepMemoryCandidate {
                        text: text.to_string(),
                        category: item
                            .get("category")
                            .and_then(Value::as_str)
                            .unwrap_or("记忆整理")
                            .to_string(),
                        emotion: item
                            .get("emotion")
                            .and_then(Value::as_str)
                            .unwrap_or("warm")
                            .to_string(),
                        valid_until: item
                            .get("valid_until")
                            .and_then(Value::as_str)
                            .unwrap_or("近期有效")
                            .to_string(),
                    })
                })
                .take(3)
                .collect()
        })
        .unwrap_or_default();

    SleepOutcome {
        updated_user_md,
        new_memories,
        diary_title: obj
            .get("diary_title")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("今日小记")
            .to_string(),
        diary_body: obj
            .get("diary_body")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("今天安静整理好了近期的点滴记忆。")
            .to_string(),
        wake_bubble: obj
            .get("wake_bubble")
            .and_then(Value::as_str)
            .map(str::trim)
            .unwrap_or("")
            .to_string(),
        needs_retry,
    }
}
