//! Umeko Pet Soul & Persona Engine (`umeko-pet-soul`).
//!
//! A pure-Rust, zero-gimmick companion core ready to drop into Umeko Desktop via
//! C ABI (`ctypes.CDLL`) or native Rust embedding:
//! - File-first cognitive store (`SOUL.md`, `USER.md`, `memory.json`, `diary.json`, `state.json`)
//! - Zero-Label dynamic prompt assembly (strictly isolates UI telemetry from LLM context)
//! - Relationship stages & hard disgust / emotional-inertia locks
//! - Pure Umeko-internal & wall-clock time Hook Aggregator + System-1 Intervention Gate
//! - Sleep-Time memory consolidation & CJK character-bigram deduplication

pub mod engine;
pub mod ffi;
pub mod gate;
pub mod hooks;
pub mod memory;
pub mod model;
pub mod prompt;

pub use engine::PetSoulEngine;
pub use ffi::BytesView;

#[cfg(test)]
mod tests {
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicU64, Ordering};

    use crate::engine::{CommitReplyMeta, PetSoulEngine, PrepareChatRequest, UpdateDocsRequest};
    use crate::hooks::{HookEvent, TaskStatus, TriggerKind};
    use crate::memory::bigram_jaccard;
    use crate::model::{ActionTier, Emotion, RelationshipStage, SoulConfig};

    static SEQ: AtomicU64 = AtomicU64::new(1);

    fn temp_dir(name: &str) -> PathBuf {
        let id = SEQ.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!("umeko_pet_soul_test_{}_{}", name, id));
        let _ = std::fs::remove_dir_all(&dir);
        dir
    }

    #[test]
    fn zero_label_prompt_never_leaks_stage_badges_or_scores() {
        let dir = temp_dir("zero_label");
        let mut eng = PetSoulEngine::open(&dir, SoulConfig::default()).unwrap();
        let prep = eng
            .prepare_chat(PrepareChatRequest {
                user_text: "哎".to_string(),
                local_hour: 14,
                now_ms: 1_700_000_000_000,
                extra_context: String::new(),
                is_backoff: false,
            })
            .unwrap();

        assert!(prep.system_prompt.contains("现在是下午"));
        assert!(!prep.system_prompt.contains("熟悉伙伴"));
        assert!(!prep.system_prompt.contains("/100"));
        assert!(!prep.system_prompt.contains("犯困高发期"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn disgust_hard_lock_blocks_premature_mood_and_bond_recovery() {
        let dir = temp_dir("disgust_lock");
        let mut eng = PetSoulEngine::open(&dir, SoulConfig::default()).unwrap();

        // Turn 1: strong disgust response
        let raw_disgust = r#"{
            "inner_thought": "太恶心了，离我远点。",
            "action": "speak",
            "emotion": "disgust",
            "bubbles": ["……停，别说了。"],
            "quick_replies": ["不该有的按钮"],
            "state_delta": { "mood": -20, "energy": 0, "bond": -10 },
            "resolved_disgust": false,
            "memory_note": "对方说了非常令人反感的话。"
        }"#;
        let out1 = eng
            .commit_reply(
                raw_disgust,
                CommitReplyMeta {
                    now_ms: 1_000_000,
                    day_key: "2026-12-16".into(),
                    proactive: false,
                    trigger_label: "对话回应".into(),
                    user_summary: "恶心试探".into(),
                    care_value: 92,
                    interruption_cost: 12,
                    is_backoff: false,
                },
            )
            .unwrap();

        assert_eq!(out1.reply.emotion, Emotion::Disgust);
        assert!(out1.reply.quick_replies.is_empty(), "disgust must clear quick_replies");
        assert!(out1.state.mood <= 56);
        assert!(out1.state.bond <= 25);
        assert_eq!(out1.state.stage, RelationshipStage::Acquaintance);
        assert!(out1.state.disgust_turns >= 3);

        // Turn 2: vague plea ("你听我说") where LLM tries to give +5 mood and +2 bond -> MUST BE CLAMPED <= 0
        let raw_plea = r#"{
            "inner_thought": "还在防备。",
            "action": "speak",
            "emotion": "pout",
            "bubbles": ["有话快说，别绕弯子。"],
            "quick_replies": [],
            "state_delta": { "mood": 5, "energy": 0, "bond": 2 },
            "resolved_disgust": false,
            "memory_note": ""
        }"#;
        let out2 = eng
            .commit_reply(
                raw_plea,
                CommitReplyMeta {
                    now_ms: 1_005_000,
                    day_key: "2026-12-16".into(),
                    proactive: false,
                    trigger_label: "对话回应".into(),
                    user_summary: "你听我说".into(),
                    care_value: 92,
                    interruption_cost: 12,
                    is_backoff: false,
                },
            )
            .unwrap();

        assert_eq!(out2.state.mood, out1.state.mood, "mood must not rise on unresolved disgust");
        assert_eq!(out2.state.bond, out1.state.bond, "bond must not rise on unresolved disgust");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn direct_chat_never_returns_empty_bubbles_on_silent_llm_output() {
        let dir = temp_dir("no_empty_bubble");
        let mut eng = PetSoulEngine::open(&dir, SoulConfig::default()).unwrap();
        let raw = r#"{"inner_thought":"沉默了","action":"silent_l0","emotion":"sleepy","bubbles":[]}"#;
        let out = eng
            .commit_reply(
                raw,
                CommitReplyMeta {
                    now_ms: 2_000_000,
                    day_key: "2026-12-16".into(),
                    proactive: false,
                    trigger_label: "对话回应".into(),
                    user_summary: "...".into(),
                    care_value: 92,
                    interruption_cost: 12,
                    is_backoff: false,
                },
            )
            .unwrap();
        assert_eq!(out.reply.action, ActionTier::Speak);
        assert!(!out.reply.bubbles.is_empty());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn umeko_hooks_detect_frustration_and_protect_typing_flow() {
        let dir = temp_dir("hooks_flow");
        let mut eng = PetSoulEngine::open(&dir, SoulConfig::default()).unwrap();

        // 1st failure does not trigger frustration streak yet
        let r1 = eng
            .ingest_hook(HookEvent::UmekoTaskFinished {
                now_ms: 10_000,
                local_hour: 15,
                day_key: "2026-12-16".into(),
                session_id: "s1".into(),
                title: "修复构建".into(),
                elapsed_sec: 20,
                status: TaskStatus::Failed,
                summary: "compile error".into(),
            })
            .unwrap();
        assert!(!r1.triggered);

        // User is currently typing -> flow protection
        let _ = eng
            .ingest_hook(HookEvent::TimeTick {
                now_ms: 15_000,
                local_hour: 15,
                day_key: "2026-12-16".into(),
                umeko_active_recently: true,
                user_typing: true,
                dnd: false,
            })
            .unwrap();

        // 2nd failure within 10 min triggers FrustrationStreak, downgraded to WhisperL1 while typing!
        let r2 = eng
            .ingest_hook(HookEvent::UmekoTaskFinished {
                now_ms: 20_000,
                local_hour: 15,
                day_key: "2026-12-16".into(),
                session_id: "s1".into(),
                title: "修复构建".into(),
                elapsed_sec: 25,
                status: TaskStatus::Failed,
                summary: "compile error again".into(),
            })
            .unwrap();
        assert!(r2.triggered);
        assert_eq!(r2.candidate.unwrap().kind, TriggerKind::FrustrationStreak);
        assert_eq!(r2.gate.unwrap().tier, ActionTier::WhisperL1);
        assert!(r2.prompt.is_some());

        // DND suppresses automatic triggers completely
        let _ = eng
            .ingest_hook(HookEvent::TimeTick {
                now_ms: 25_000,
                local_hour: 15,
                day_key: "2026-12-16".into(),
                umeko_active_recently: true,
                user_typing: false,
                dnd: true,
            })
            .unwrap();
        let r3 = eng
            .ingest_hook(HookEvent::UmekoTaskFinished {
                now_ms: 30_000,
                local_hour: 15,
                day_key: "2026-12-16".into(),
                session_id: "s1".into(),
                title: "构建".into(),
                elapsed_sec: 120,
                status: TaskStatus::Success,
                summary: "ok".into(),
            })
            .unwrap();
        assert!(!r3.triggered);
        assert_eq!(r3.gate.unwrap().tier, ActionTier::SilentL0);

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn memory_bigram_dedup_and_sleep_consolidation_work() {
        let dir = temp_dir("memory_sleep");
        assert!(bigram_jaccard("对方不喜欢吃布丁", "对方不爱吃布丁，也不喜欢甜腻的") > 0.3);

        let mut eng = PetSoulEngine::open(&dir, SoulConfig::default()).unwrap();
        let _ = eng
            .update_docs(UpdateDocsRequest {
                now_ms: 1000,
                add_memory: Some(crate::engine::AddMemoryInput {
                    text: "对方最近在准备后端面试，压力挺大的。".into(),
                    category: "工作近况".into(),
                    valid_until: "本周".into(),
                    expires_at_ms: None,
                }),
                ..Default::default()
            })
            .unwrap();

        let sleep_raw = r##"{
            "updated_user_md": "# USER.md\n\n- 称呼：阿明\n- 近期：在准备后端面试。\n",
            "new_memories": [
                { "text": "对方最近在准备后端面试，压力挺大的，晚上容易熬夜。", "category": "工作近况", "emotion": "care", "valid_until": "本周" },
                { "text": "对方习惯用简洁直白的交流方式。", "category": "偏好", "emotion": "warm", "valid_until": "长期" }
            ],
            "diary_title": "安静的一晚",
            "diary_body": "今天看他对着屏幕忙了很久，没怎么多说话。希望他面试顺利。",
            "wake_bubble": "整理好了。"
        }"##;
        let out = eng.commit_sleep(sleep_raw, 2000).unwrap();
        assert!(!out.needs_retry);
        assert!(out.user_md_updated);
        // First memory merged in place (dedup!), only the second was genuinely new
        assert_eq!(out.added_memories, 1);

        let snap = eng.snapshot().unwrap();
        assert_eq!(snap.memories.len(), 2);
        assert_eq!(snap.diary.len(), 1);
        assert!(snap.user_md.contains("阿明"));

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn sleep_gap_and_idle_reset_late_night_work_streak() {
        let dir = temp_dir("sleep_gap");
        let mut eng = PetSoulEngine::open(&dir, SoulConfig::default()).unwrap();

        // Accumulate 24 minutes of active late-night work (just under 25 min threshold).
        let mut ts: u64 = 1_000_000;
        for _ in 0..25 {
            let res = eng
                .ingest_hook(HookEvent::TimeTick {
                    now_ms: ts,
                    local_hour: 23,
                    day_key: "2026-12-22".into(),
                    umeko_active_recently: true,
                    user_typing: false,
                    dnd: false,
                })
                .unwrap();
            assert_ne!(res.candidate.map(|c| c.kind), Some(TriggerKind::LateNightWork));
            ts += 60_000;
        }
        assert!(eng.ingest_hook(HookEvent::TimeTick {
            now_ms: ts - 60_000,
            local_hour: 23,
            day_key: "2026-12-22".into(),
            umeko_active_recently: true,
            user_typing: false,
            dnd: false,
        }).unwrap().context.work_streak_sec >= 24 * 60);

        // Simulate OS sleep / suspend for 2 hours, then wake at 01:00 -> streak must reset to 0!
        ts += 2 * 3600 * 1000;
        let wake = eng
            .ingest_hook(HookEvent::TimeTick {
                now_ms: ts,
                local_hour: 1,
                day_key: "2026-12-23".into(),
                umeko_active_recently: true,
                user_typing: false,
                dnd: false,
            })
            .unwrap();
        assert_eq!(wake.context.work_streak_sec, 0);
        assert_ne!(wake.candidate.map(|c| c.kind), Some(TriggerKind::LateNightWork));

        let _ = std::fs::remove_dir_all(&dir);
    }
}
