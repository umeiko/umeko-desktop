//! Core domain models for the Umeko Pet Soul & Persona Engine.
//!
//! Strictly separates UI telemetry (scores, stage badges) from LLM phenomenal
//! context (Zero-Label Context principle) and excludes gimmicky tamagotchi stats.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Emotion {
    Warm,
    Happy,
    Playful,
    Shy,
    Care,
    Worry,
    Pout,
    Disgust,
    Sleepy,
    Proud,
}

impl Default for Emotion {
    fn default() -> Self {
        Self::Warm
    }
}

impl Emotion {
    pub fn parse(s: &str) -> Self {
        match s.trim().to_ascii_lowercase().as_str() {
            "warm" => Self::Warm,
            "happy" => Self::Happy,
            "playful" => Self::Playful,
            "shy" => Self::Shy,
            "care" => Self::Care,
            "worry" => Self::Worry,
            "pout" => Self::Pout,
            "disgust" => Self::Disgust,
            "sleepy" => Self::Sleepy,
            "proud" => Self::Proud,
            _ => Self::Warm,
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Warm => "warm",
            Self::Happy => "happy",
            Self::Playful => "playful",
            Self::Shy => "shy",
            Self::Care => "care",
            Self::Worry => "worry",
            Self::Pout => "pout",
            Self::Disgust => "disgust",
            Self::Sleepy => "sleepy",
            Self::Proud => "proud",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Intensity {
    Quiet,
    Restrained,
    Warm,
    Lively,
}

impl Default for Intensity {
    fn default() -> Self {
        Self::Warm
    }
}

impl Intensity {
    pub fn gate_bias(self) -> i32 {
        match self {
            Self::Quiet => -28,
            Self::Restrained => -12,
            Self::Warm => 4,
            Self::Lively => 16,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ActionTier {
    #[serde(rename = "silent_l0")]
    SilentL0,
    #[serde(rename = "whisper_l1")]
    WhisperL1,
    #[serde(rename = "speak")]
    Speak,
}

impl Default for ActionTier {
    fn default() -> Self {
        Self::Speak
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RelationshipStage {
    Acquaintance,
    Familiar,
    Close,
    Trusted,
}

impl RelationshipStage {
    pub fn from_bond(bond: i32) -> Self {
        if bond < 30 {
            Self::Acquaintance
        } else if bond < 55 {
            Self::Familiar
        } else if bond < 80 {
            Self::Close
        } else {
            Self::Trusted
        }
    }

    /// UI display label only — NEVER injected into the LLM system prompt.
    pub fn ui_label(self) -> &'static str {
        match self {
            Self::Acquaintance => "初识",
            Self::Familiar => "熟悉伙伴",
            Self::Close => "默契好友",
            Self::Trusted => "深厚信赖",
        }
    }

    /// Plain behavioral reality for the LLM (Zero-Label Context).
    pub fn llm_context(self) -> &'static str {
        match self {
            Self::Acquaintance => {
                "你们才刚认识没几天，还不熟。对方如果突然说喜欢、提出交往或过度亲密，只会觉得莫名其妙，绝不轻易答应。"
            }
            Self::Familiar => {
                "你们平常一起待着、聊聊天拌拌嘴，算挺熟的朋友，但远远没到能谈恋爱的程度。如果突然被表白、被催着答应或被当成情绪替补，会真的觉得草率、不舒服，不会顺着答应。"
            }
            Self::Close => {
                "你们已经很熟了，你其实挺在意对方，偶尔会有点别扭和嘴硬，但真遇到表白也不会三句话就草率点头，需要慢慢看清楚对方是不是认真。"
            }
            Self::Trusted => {
                "你们相处了很久，彼此很信任也很在意对方，但你依然有自己的脾气、自尊和主见，不会变成百依百顺的迎合型。"
            }
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct SoulConfig {
    pub daily_proactive_budget: u32,
    pub min_proactive_interval_sec: u64,
    pub max_memories: usize,
    pub max_thoughts: usize,
    pub max_episodes: usize,
    pub max_diary_entries: usize,
    pub dedup_threshold: f64,
    pub long_work_streak_sec: u64,
    pub afk_return_threshold_sec: u64,
    pub approval_stuck_sec: u64,
    pub long_task_sec: u64,
    pub quiet_hours_start: u8,
    pub quiet_hours_end: u8,
}

impl Default for SoulConfig {
    fn default() -> Self {
        Self {
            daily_proactive_budget: 5,
            min_proactive_interval_sec: 45 * 60,
            max_memories: 48,
            max_thoughts: 64,
            max_episodes: 80,
            max_diary_entries: 30,
            dedup_threshold: 0.48,
            long_work_streak_sec: 75 * 60,
            afk_return_threshold_sec: 30 * 60,
            approval_stuck_sec: 120,
            long_task_sec: 90,
            quiet_hours_start: 1,
            quiet_hours_end: 6,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct SoulState {
    pub session_id: String,
    pub mood: i32,
    pub energy: i32,
    pub bond: i32,
    pub stage: RelationshipStage,
    pub stage_label: String,
    pub intensity: Intensity,
    pub backoff_level: u8,
    pub upset_turns: u8,
    pub disgust_turns: u8,
    pub last_emotion: Emotion,
    pub last_proactive_ms: u64,
    pub proactive_count_today: u32,
    pub proactive_day_key: String,
}

impl Default for SoulState {
    fn default() -> Self {
        let bond = 35;
        let stage = RelationshipStage::from_bond(bond);
        Self {
            session_id: String::new(),
            mood: 76,
            energy: 80,
            bond,
            stage,
            stage_label: stage.ui_label().to_string(),
            intensity: Intensity::Warm,
            backoff_level: 0,
            upset_turns: 0,
            disgust_turns: 0,
            last_emotion: Emotion::Warm,
            last_proactive_ms: 0,
            proactive_count_today: 0,
            proactive_day_key: String::new(),
        }
    }
}

impl SoulState {
    pub fn sync_stage(&mut self) {
        self.stage = RelationshipStage::from_bond(self.bond);
        self.stage_label = self.stage.ui_label().to_string();
    }

    /// Pure sensory feeling description for the LLM — zero scores, zero labels.
    pub fn llm_feeling_text(&self) -> String {
        let mut parts = Vec::new();
        if self.disgust_turns > 0 || self.last_emotion == Emotion::Disgust {
            parts.push(
                "刚才被对方说的话严重恶心到了，心里极度反感、戒备心拉满。在对方真正把误会彻底解释清楚并诚恳道歉之前，你依然非常嫌弃和抗拒：哪怕对方只是说「你听我说」「等等」，你也绝不会温柔说「嗯我在听」，顶多冷着脸不耐烦地防备或直接拒绝听，绝不给好脸色",
            );
        } else if self.mood <= 48 || self.upset_turns > 0 {
            parts.push(
                "刚才被惹得有点不高兴，气还没完全消，说话带点冷淡或别扭，不会马上笑嘻嘻翻篇",
            );
        } else if self.mood >= 82 {
            parts.push("心情挺不错");
        } else if self.mood >= 62 {
            parts.push("心情挺平静");
        } else {
            parts.push("心里有点闷闷的");
        }

        if self.energy <= 40 {
            parts.push("稍微有点困");
        }
        format!("{}。", parts.join("；"))
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct StateDelta {
    pub mood: i32,
    pub energy: i32,
    pub bond: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryItem {
    pub id: String,
    pub text: String,
    pub category: String,
    pub emotion: Emotion,
    pub valid_until: String,
    pub created_at_ms: u64,
    #[serde(default)]
    pub expires_at_ms: Option<u64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ThoughtRecord {
    pub id: String,
    pub ts_ms: u64,
    pub trigger: String,
    pub thought: String,
    pub care_value: i32,
    pub interruption_cost: i32,
    pub decision: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiaryEntry {
    pub id: String,
    pub ts_ms: u64,
    pub title: String,
    pub body: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Episode {
    pub ts_ms: u64,
    pub summary: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EngineSnapshot {
    pub state: SoulState,
    pub soul_md: String,
    pub user_md: String,
    pub memories: Vec<MemoryItem>,
    pub thoughts: Vec<ThoughtRecord>,
    pub diary: Vec<DiaryEntry>,
    pub episode_count: usize,
}

pub fn clamp_i32(v: i32, lo: i32, hi: i32) -> i32 {
    v.max(lo).min(hi)
}
