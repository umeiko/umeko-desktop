//! Stateful orchestrator combining File-First Store, HookAggregator,
//! System-1 Intervention Gate, Zero-Label Prompt Assembler, and Sleep-Time Consolidation.

use std::io;
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

use crate::gate::{evaluate_gate, GateDecision};
use crate::hooks::{AggregatedContext, HookAggregator, HookEvent, ProactiveCandidate};
use crate::memory::{prune_expired_memories, upsert_memory, SoulStore};
use crate::model::{
    ActionTier, DiaryEntry, Emotion, EngineSnapshot, Episode, Intensity, MemoryItem, SoulConfig,
    SoulState, ThoughtRecord,
};
use crate::prompt::{
    apply_state_delta, assemble_system_prompt, build_proactive_user_prompt, build_sleep_prompt,
    normalize_reply, parse_sleep_outcome, NormalizedReply, PreparedPrompt,
};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HookOutcome {
    pub triggered: bool,
    pub context: AggregatedContext,
    pub candidate: Option<ProactiveCandidate>,
    pub gate: Option<GateDecision>,
    pub prompt: Option<PreparedPrompt>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PrepareChatRequest {
    pub user_text: String,
    pub local_hour: u8,
    #[serde(default)]
    pub now_ms: u64,
    #[serde(default)]
    pub extra_context: String,
    #[serde(default)]
    pub is_backoff: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PrepareChatOutcome {
    pub system_prompt: String,
    pub is_backoff: bool,
    pub state: SoulState,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CommitReplyMeta {
    #[serde(default)]
    pub now_ms: u64,
    #[serde(default)]
    pub day_key: String,
    #[serde(default)]
    pub proactive: bool,
    #[serde(default)]
    pub trigger_label: String,
    #[serde(default)]
    pub user_summary: String,
    #[serde(default)]
    pub care_value: i32,
    #[serde(default)]
    pub interruption_cost: i32,
    #[serde(default)]
    pub is_backoff: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CommitReplyOutcome {
    pub reply: NormalizedReply,
    pub state: SoulState,
    pub memory_added: bool,
    pub memories_count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CommitSleepOutcome {
    pub diary_entry: DiaryEntry,
    pub wake_bubble: String,
    pub added_memories: usize,
    pub user_md_updated: bool,
    pub needs_retry: bool,
    pub state: SoulState,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct UpdateDocsRequest {
    pub now_ms: u64,
    pub soul_md: Option<String>,
    pub user_md: Option<String>,
    pub add_memory: Option<AddMemoryInput>,
    pub delete_memory_id: Option<String>,
    pub intensity: Option<Intensity>,
    pub reset_backoff: bool,
    pub reset_all: bool,
    pub keep_soul_on_reset: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AddMemoryInput {
    pub text: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub valid_until: String,
    #[serde(default)]
    pub expires_at_ms: Option<u64>,
}

pub struct PetSoulEngine {
    store: SoulStore,
    config: SoulConfig,
    state: SoulState,
    memories: Vec<MemoryItem>,
    thoughts: Vec<ThoughtRecord>,
    diary: Vec<DiaryEntry>,
    episodes: Vec<Episode>,
    hooks: HookAggregator,
}

impl PetSoulEngine {
    pub fn open(dir: impl AsRef<Path>, config: SoulConfig) -> io::Result<Self> {
        let now_ms = current_epoch_ms();
        let store = SoulStore::open(dir, now_ms)?;
        let mut state: SoulState = store.read_json("state.json");
        if state.session_id.is_empty() {
            state.session_id = format!("soul_{}", now_ms);
        }
        state.sync_stage();

        let mut memories: Vec<MemoryItem> = store.read_json("memory.json");
        if prune_expired_memories(&mut memories, now_ms) > 0 {
            let _ = store.write_json("memory.json", &memories);
        }
        let thoughts: Vec<ThoughtRecord> = store.read_json("thoughts.json");
        let diary: Vec<DiaryEntry> = store.read_json("diary.json");
        let episodes: Vec<Episode> = store.read_json("episodes.json");

        Ok(Self {
            store,
            config,
            state,
            memories,
            thoughts,
            diary,
            episodes,
            hooks: HookAggregator::default(),
        })
    }

    pub fn snapshot(&self) -> io::Result<EngineSnapshot> {
        Ok(EngineSnapshot {
            state: self.state.clone(),
            soul_md: self.store.read_text("SOUL.md").unwrap_or_default(),
            user_md: self.store.read_text("USER.md").unwrap_or_default(),
            memories: self.memories.clone(),
            thoughts: self.thoughts.clone(),
            diary: self.diary.clone(),
            episode_count: self.episodes.len(),
        })
    }

    pub fn ingest_hook(&mut self, event: HookEvent) -> io::Result<HookOutcome> {
        if let HookEvent::UserBackoff { .. } = event {
            self.state.backoff_level = self.state.backoff_level.saturating_add(1).min(4);
            self.store.write_json("state.json", &self.state)?;
            return Ok(HookOutcome {
                triggered: false,
                context: self.hooks.snapshot(),
                candidate: None,
                gate: None,
                prompt: None,
            });
        }

        let (now_ms, local_hour, day_key) = extract_event_time(&event);
        let candidate = self.hooks.ingest(&event, &self.config);
        let context = self.hooks.snapshot();

        let Some(cand) = candidate else {
            return Ok(HookOutcome {
                triggered: false,
                context,
                candidate: None,
                gate: None,
                prompt: None,
            });
        };

        let gate = evaluate_gate(&self.state, &context, &cand, &self.config, now_ms, &day_key);
        let prompt = if gate.should_wake_llm {
            let soul_md = self.store.read_text("SOUL.md").unwrap_or_default();
            let user_md = self.store.read_text("USER.md").unwrap_or_default();
            prune_expired_memories(&mut self.memories, now_ms);
            let system_prompt = assemble_system_prompt(
                &soul_md,
                &user_md,
                &self.memories,
                &self.state,
                local_hour,
                "",
            );
            let user_prompt = build_proactive_user_prompt(&cand, &gate);
            Some(PreparedPrompt {
                system_prompt,
                user_prompt,
            })
        } else {
            None
        };

        Ok(HookOutcome {
            triggered: gate.should_wake_llm,
            context,
            candidate: Some(cand),
            gate: Some(gate),
            prompt,
        })
    }

    pub fn prepare_chat(&mut self, req: PrepareChatRequest) -> io::Result<PrepareChatOutcome> {
        let now_ms = if req.now_ms > 0 {
            req.now_ms
        } else {
            current_epoch_ms()
        };
        prune_expired_memories(&mut self.memories, now_ms);

        let is_backoff = req.is_backoff || looks_like_backoff(&req.user_text);
        if is_backoff {
            self.state.backoff_level = self.state.backoff_level.saturating_add(1).min(4);
        } else {
            self.state.backoff_level = self.state.backoff_level.saturating_sub(1);
        }
        self.store.write_json("state.json", &self.state)?;

        let soul_md = self.store.read_text("SOUL.md").unwrap_or_default();
        let user_md = self.store.read_text("USER.md").unwrap_or_default();
        let mut extra = req.extra_context.trim().to_string();
        if is_backoff {
            if !extra.is_empty() {
                extra.push('\n');
            }
            extra.push_str("对方刚刚表示想先专心忙一会。");
        }

        let system_prompt = assemble_system_prompt(
            &soul_md,
            &user_md,
            &self.memories,
            &self.state,
            req.local_hour,
            &extra,
        );

        Ok(PrepareChatOutcome {
            system_prompt,
            is_backoff,
            state: self.state.clone(),
        })
    }

    pub fn commit_reply(
        &mut self,
        raw_llm_output: &str,
        meta: CommitReplyMeta,
    ) -> io::Result<CommitReplyOutcome> {
        let now_ms = if meta.now_ms > 0 {
            meta.now_ms
        } else {
            current_epoch_ms()
        };
        let allow_silent = meta.proactive;
        let reply = normalize_reply(raw_llm_output, allow_silent);

        apply_state_delta(
            &mut self.state,
            &reply.state_delta,
            reply.emotion,
            reply.resolved_disgust,
        );

        if meta.proactive && reply.action == ActionTier::Speak {
            self.state.last_proactive_ms = now_ms;
            if !meta.day_key.is_empty() && self.state.proactive_day_key != meta.day_key {
                self.state.proactive_day_key = meta.day_key.clone();
                self.state.proactive_count_today = 1;
            } else {
                self.state.proactive_count_today = self.state.proactive_count_today.saturating_add(1);
            }
        }
        self.store.write_json("state.json", &self.state)?;

        let memory_added = if !reply.memory_note.is_empty() {
            let added = upsert_memory(
                &mut self.memories,
                &reply.memory_note,
                if reply.emotion == Emotion::Disgust {
                    "情绪边界"
                } else {
                    "日常记忆"
                },
                reply.emotion,
                "近期有效",
                now_ms,
                None,
                &self.config,
            );
            self.store.write_json("memory.json", &self.memories)?;
            added
        } else {
            false
        };

        let decision = if meta.proactive {
            match reply.action {
                ActionTier::SilentL0 => "L0 静默克制".to_string(),
                ActionTier::WhisperL1 => {
                    format!("L1 零打扰微信号 ({} {})", reply.whisper_icon, reply.whisper_hint)
                }
                ActionTier::Speak => "L2 轻声主动冒泡".to_string(),
            }
        } else if reply.emotion == Emotion::Disgust {
            "L3 嫌弃拒聊".to_string()
        } else if meta.is_backoff {
            "L2 退避回应".to_string()
        } else {
            "L3 实时对话".to_string()
        };

        self.thoughts.insert(
            0,
            ThoughtRecord {
                id: format!("th_{}_{}", now_ms, self.thoughts.len()),
                ts_ms: now_ms,
                trigger: if meta.trigger_label.is_empty() {
                    if meta.proactive {
                        "主动触发".to_string()
                    } else {
                        "对话回应".to_string()
                    }
                } else {
                    meta.trigger_label.clone()
                },
                thought: reply.inner_thought.clone(),
                care_value: if meta.care_value > 0 {
                    meta.care_value
                } else {
                    92
                },
                interruption_cost: if meta.interruption_cost > 0 {
                    meta.interruption_cost
                } else {
                    12
                },
                decision,
            },
        );
        if self.thoughts.len() > self.config.max_thoughts {
            self.thoughts.truncate(self.config.max_thoughts);
        }
        self.store.write_json("thoughts.json", &self.thoughts)?;

        let ep_summary = if meta.proactive {
            format!(
                "[{}] 动作={:?}，回复「{}」",
                meta.trigger_label,
                reply.action,
                reply.bubbles.join(" / ")
            )
        } else {
            format!(
                "对方说「{}」，回应({})「{}」",
                meta.user_summary,
                reply.emotion.as_str(),
                reply.bubbles.join(" / ")
            )
        };
        self.episodes.push(Episode {
            ts_ms: now_ms,
            summary: ep_summary,
        });
        if self.episodes.len() > self.config.max_episodes {
            let drop_n = self.episodes.len() - self.config.max_episodes;
            self.episodes.drain(0..drop_n);
        }
        self.store.write_json("episodes.json", &self.episodes)?;

        Ok(CommitReplyOutcome {
            reply,
            state: self.state.clone(),
            memory_added,
            memories_count: self.memories.len(),
        })
    }

    pub fn prepare_sleep(&self, recent_transcript: &str) -> io::Result<String> {
        let soul_md = self.store.read_text("SOUL.md").unwrap_or_default();
        let user_md = self.store.read_text("USER.md").unwrap_or_default();
        Ok(build_sleep_prompt(
            &soul_md,
            &user_md,
            &self.memories,
            &self.episodes,
            recent_transcript,
        ))
    }

    pub fn commit_sleep(&mut self, raw_llm_output: &str, now_ms: u64) -> io::Result<CommitSleepOutcome> {
        let now_ms = if now_ms > 0 { now_ms } else { current_epoch_ms() };
        let parsed = parse_sleep_outcome(raw_llm_output);

        let mut user_md_updated = false;
        if let Some(ref updated) = parsed.updated_user_md {
            self.store.write_text("USER.md", updated)?;
            user_md_updated = true;
        }

        let mut added_memories = 0usize;
        for nm in &parsed.new_memories {
            if upsert_memory(
                &mut self.memories,
                &nm.text,
                &nm.category,
                Emotion::parse(&nm.emotion),
                &nm.valid_until,
                now_ms,
                None,
                &self.config,
            ) {
                added_memories += 1;
            }
        }
        if added_memories > 0 {
            self.store.write_json("memory.json", &self.memories)?;
        }

        let entry = DiaryEntry {
            id: format!("diary_{}", now_ms),
            ts_ms: now_ms,
            title: parsed.diary_title,
            body: parsed.diary_body,
        };
        self.diary.insert(0, entry.clone());
        if self.diary.len() > self.config.max_diary_entries {
            self.diary.truncate(self.config.max_diary_entries);
        }
        self.store.write_json("diary.json", &self.diary)?;

        // Restorative idle consolidation gently refreshes energy without bypassing disgust locks.
        self.state.energy = (self.state.energy + 12).min(100);
        self.store.write_json("state.json", &self.state)?;

        Ok(CommitSleepOutcome {
            diary_entry: entry,
            wake_bubble: parsed.wake_bubble,
            added_memories,
            user_md_updated,
            needs_retry: parsed.needs_retry,
            state: self.state.clone(),
        })
    }

    pub fn update_docs(&mut self, req: UpdateDocsRequest) -> io::Result<EngineSnapshot> {
        let now_ms = if req.now_ms > 0 {
            req.now_ms
        } else {
            current_epoch_ms()
        };

        if req.reset_all {
            self.store.reset_all(now_ms, req.keep_soul_on_reset)?;
            self.state = self.store.read_json("state.json");
            self.state.sync_stage();
            self.memories = self.store.read_json("memory.json");
            self.thoughts = self.store.read_json("thoughts.json");
            self.diary = self.store.read_json("diary.json");
            self.episodes = self.store.read_json("episodes.json");
            self.hooks = HookAggregator::default();
            return self.snapshot();
        }

        if let Some(soul) = req.soul_md {
            self.store.write_text("SOUL.md", &soul)?;
        }
        if let Some(user) = req.user_md {
            self.store.write_text("USER.md", &user)?;
        }
        if let Some(add) = req.add_memory {
            upsert_memory(
                &mut self.memories,
                &add.text,
                &add.category,
                Emotion::Warm,
                &add.valid_until,
                now_ms,
                add.expires_at_ms,
                &self.config,
            );
            self.store.write_json("memory.json", &self.memories)?;
        }
        if let Some(del_id) = req.delete_memory_id {
            let before = self.memories.len();
            self.memories.retain(|m| m.id != del_id);
            if self.memories.len() != before {
                self.store.write_json("memory.json", &self.memories)?;
            }
        }
        let mut state_dirty = false;
        if let Some(intensity) = req.intensity {
            self.state.intensity = intensity;
            state_dirty = true;
        }
        if req.reset_backoff {
            self.state.backoff_level = 0;
            state_dirty = true;
        }
        if state_dirty {
            self.store.write_json("state.json", &self.state)?;
        }

        self.snapshot()
    }
}

fn extract_event_time(ev: &HookEvent) -> (u64, u8, String) {
    match ev {
        HookEvent::TimeTick {
            now_ms,
            local_hour,
            day_key,
            ..
        }
        | HookEvent::UmekoTaskFinished {
            now_ms,
            local_hour,
            day_key,
            ..
        }
        | HookEvent::UmekoApprovalWaiting {
            now_ms,
            local_hour,
            day_key,
            ..
        }
        | HookEvent::UmekoAppFocus {
            now_ms,
            local_hour,
            day_key,
            ..
        }
        | HookEvent::ManualTrigger {
            now_ms,
            local_hour,
            day_key,
            ..
        } => (*now_ms, *local_hour, day_key.clone()),
        HookEvent::UserBackoff { now_ms } => (*now_ms, 12, String::new()),
    }
}

fn looks_like_backoff(text: &str) -> bool {
    let t = text.trim();
    ["先忙", "先别吵", "让我专心", "安静一会", "待会儿聊", "先别打扰"]
        .iter()
        .any(|p| t.starts_with(p))
}

pub fn current_epoch_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}
