//! Pure Umeko-internal & time-based Hook Aggregator.
//!
//! Strictly scoped to:
//! 1. Umeko internal session/UI events (task finished, frustration streaks,
//!    stuck approvals, typing/focus state, user backoff).
//! 2. Wall-clock time signals (first arrival of the day, late-night active work,
//!    continuous Umeko work streak pause, quiet hours).
//!
//! Zero OS-level hooks, zero keystroke/mouse/window inspection.

use serde::{Deserialize, Serialize};

use crate::model::SoulConfig;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SuppressReason {
    UserDnd,
    QuietHours,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TaskStatus {
    Success,
    Failed,
    Cancelled,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum UserPhase {
    Typing,
    Active,
    Idle,
    Frustrated,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum HookEvent {
    /// Periodic wall-clock tick from Umeko host (e.g. every 15-60s).
    TimeTick {
        now_ms: u64,
        local_hour: u8,
        day_key: String,
        /// Whether user has interacted with Umeko recently (within last few minutes).
        #[serde(default)]
        umeko_active_recently: bool,
        /// Whether user is actively typing in Umeko right now.
        #[serde(default)]
        user_typing: bool,
        /// User-toggled Do Not Disturb inside Umeko.
        #[serde(default)]
        dnd: bool,
    },
    /// Umeko internal agent task completion event (from controller_runtime._finish_turn).
    UmekoTaskFinished {
        now_ms: u64,
        local_hour: u8,
        day_key: String,
        session_id: String,
        title: String,
        elapsed_sec: u64,
        status: TaskStatus,
        #[serde(default)]
        summary: String,
    },
    /// Umeko session waiting on user approval.
    UmekoApprovalWaiting {
        now_ms: u64,
        local_hour: u8,
        day_key: String,
        session_id: String,
        title: String,
        waiting_sec: u64,
    },
    /// Umeko main window gained/lost focus.
    UmekoAppFocus {
        now_ms: u64,
        local_hour: u8,
        day_key: String,
        focused: bool,
    },
    /// User explicitly dismissed a bubble or asked to focus ("先忙一会").
    UserBackoff { now_ms: u64 },
    /// Explicit scenario trigger for tests / previews.
    ManualTrigger {
        now_ms: u64,
        local_hour: u8,
        day_key: String,
        kind: TriggerKind,
        #[serde(default)]
        detail: String,
        #[serde(default)]
        user_typing: bool,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TriggerKind {
    FrustrationStreak,
    LongTaskSuccess,
    LongTaskFailed,
    ApprovalStuck,
    DailyFirstVisit,
    ReturnToUmeko,
    LateNightWork,
    LongSessionPause,
    FocusWhisper,
    Custom,
}

impl TriggerKind {
    pub fn base_care_value(self) -> i32 {
        match self {
            Self::FrustrationStreak => 88,
            Self::ApprovalStuck => 84,
            Self::LateNightWork => 82,
            Self::LongTaskFailed => 80,
            Self::LongTaskSuccess => 74,
            Self::DailyFirstVisit => 74,
            Self::ReturnToUmeko => 70,
            Self::LongSessionPause => 68,
            Self::FocusWhisper => 66,
            Self::Custom => 68,
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::FrustrationStreak => "连续受挫",
            Self::LongTaskSuccess => "长任务完成",
            Self::LongTaskFailed => "长任务失败",
            Self::ApprovalStuck => "审批待确认",
            Self::DailyFirstVisit => "今日初见",
            Self::ReturnToUmeko => "回到 Umeko",
            Self::LateNightWork => "深夜还在忙",
            Self::LongSessionPause => "连续工作停顿",
            Self::FocusWhisper => "专注轻信号",
            Self::Custom => "手动触发",
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AggregatedContext {
    pub phase: UserPhase,
    pub work_streak_sec: u64,
    pub recent_error_count: usize,
    pub suppress_reason: Option<SuppressReason>,
    pub in_flow: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProactiveCandidate {
    pub kind: TriggerKind,
    /// Clean, zero-label natural-language scene cue for the LLM.
    pub scene_cue: String,
    pub manual: bool,
}

#[derive(Debug, Default)]
pub struct HookAggregator {
    last_tick_ms: u64,
    active_streak_sec: u64,
    last_unfocused_ms: u64,
    greeted_day_key: String,
    recent_error_ts: Vec<u64>,
    suppress_reason: Option<SuppressReason>,
    in_flow: bool,
    last_long_work_hint_ms: u64,
    last_late_night_hint_ms: u64,
    last_approval_session: String,
}

impl HookAggregator {
    pub fn snapshot(&self) -> AggregatedContext {
        let phase = if self.recent_error_ts.len() >= 2 {
            UserPhase::Frustrated
        } else if self.in_flow {
            UserPhase::Typing
        } else if self.active_streak_sec > 0 {
            UserPhase::Active
        } else {
            UserPhase::Idle
        };
        AggregatedContext {
            phase,
            work_streak_sec: self.active_streak_sec,
            recent_error_count: self.recent_error_ts.len(),
            suppress_reason: self.suppress_reason,
            in_flow: self.in_flow,
        }
    }

    pub fn ingest(&mut self, event: &HookEvent, cfg: &SoulConfig) -> Option<ProactiveCandidate> {
        match event {
            HookEvent::TimeTick {
                now_ms,
                local_hour,
                day_key,
                umeko_active_recently,
                user_typing,
                dnd,
            } => self.on_time_tick(
                *now_ms,
                *local_hour,
                day_key,
                *umeko_active_recently,
                *user_typing,
                *dnd,
                cfg,
            ),

            HookEvent::UmekoTaskFinished {
                now_ms,
                title,
                elapsed_sec,
                status,
                summary,
                ..
            } => {
                self.recent_error_ts
                    .retain(|&ts| now_ms.saturating_sub(ts) <= 10 * 60 * 1000);

                match status {
                    TaskStatus::Failed | TaskStatus::Cancelled => {
                        self.recent_error_ts.push(*now_ms);
                        if self.recent_error_ts.len() >= 2 {
                            return Some(ProactiveCandidate {
                                kind: TriggerKind::FrustrationStreak,
                                scene_cue: format!(
                                    "对方刚才在「{}」这边接连出错或中断了 {} 次。",
                                    truncate(title, 48),
                                    self.recent_error_ts.len()
                                ),
                                manual: false,
                            });
                        }
                        if *elapsed_sec >= cfg.long_task_sec {
                            return Some(ProactiveCandidate {
                                kind: TriggerKind::LongTaskFailed,
                                scene_cue: format!(
                                    "跑了 {} 秒的任务「{}」最后失败了。结果摘要：{}",
                                    elapsed_sec,
                                    truncate(title, 48),
                                    truncate(summary, 240)
                                ),
                                manual: false,
                            });
                        }
                        None
                    }
                    TaskStatus::Success => {
                        self.recent_error_ts.clear();
                        if *elapsed_sec >= cfg.long_task_sec {
                            return Some(ProactiveCandidate {
                                kind: TriggerKind::LongTaskSuccess,
                                scene_cue: format!(
                                    "跑了 {} 秒的任务「{}」刚刚顺利跑完了。结果摘要：{}",
                                    elapsed_sec,
                                    truncate(title, 48),
                                    truncate(summary, 240)
                                ),
                                manual: false,
                            });
                        }
                        None
                    }
                }
            }

            HookEvent::UmekoApprovalWaiting {
                session_id,
                title,
                waiting_sec,
                ..
            } => {
                if *waiting_sec >= cfg.approval_stuck_sec && self.last_approval_session != *session_id {
                    self.last_approval_session = session_id.clone();
                    return Some(ProactiveCandidate {
                        kind: TriggerKind::ApprovalStuck,
                        scene_cue: format!(
                            "「{}」那边弹出一个等待确认的操作，已经悬着快 {} 分钟没人点。",
                            truncate(title, 48),
                            (waiting_sec / 60).max(1)
                        ),
                        manual: false,
                    });
                }
                None
            }

            HookEvent::UmekoAppFocus {
                now_ms,
                day_key,
                focused,
                ..
            } => {
                if !focused {
                    self.last_unfocused_ms = *now_ms;
                    return None;
                }
                self.last_approval_session.clear();

                // First arrival of the day
                if !day_key.is_empty() && self.greeted_day_key != *day_key {
                    self.greeted_day_key = day_key.clone();
                    self.last_unfocused_ms = 0;
                    return Some(ProactiveCandidate {
                        kind: TriggerKind::DailyFirstVisit,
                        scene_cue: "新的一天第一次和对方碰面。".to_string(),
                        manual: false,
                    });
                }

                // Returning to Umeko after being away for >= afk_return_threshold_sec
                if self.last_unfocused_ms > 0 {
                    let away_sec = now_ms.saturating_sub(self.last_unfocused_ms) / 1000;
                    self.last_unfocused_ms = 0;
                    if away_sec >= cfg.afk_return_threshold_sec {
                        return Some(ProactiveCandidate {
                            kind: TriggerKind::ReturnToUmeko,
                            scene_cue: format!(
                                "对方切走大概 {} 分钟后，刚刚又回到了这边。",
                                (away_sec / 60).max(1)
                            ),
                            manual: false,
                        });
                    }
                }
                None
            }

            HookEvent::UserBackoff { .. } => None,

            HookEvent::ManualTrigger {
                kind,
                detail,
                user_typing,
                ..
            } => {
                self.in_flow = *user_typing;
                let cue = if detail.trim().is_empty() {
                    default_manual_cue(*kind).to_string()
                } else {
                    detail.trim().to_string()
                };
                Some(ProactiveCandidate {
                    kind: *kind,
                    scene_cue: cue,
                    manual: true,
                })
            }
        }
    }

    fn on_time_tick(
        &mut self,
        now_ms: u64,
        local_hour: u8,
        day_key: &str,
        umeko_active_recently: bool,
        user_typing: bool,
        dnd: bool,
        cfg: &SoulConfig,
    ) -> Option<ProactiveCandidate> {
        let raw_dt_sec = if self.last_tick_ms > 0 && now_ms > self.last_tick_ms {
            (now_ms - self.last_tick_ms) / 1000
        } else {
            0
        };
        let dt_sec = if raw_dt_sec > 5 * 60 {
            // Large gap between ticks (e.g. OS sleep/hibernate or app suspend):
            // never carry over a pre-sleep active work streak across the gap.
            self.active_streak_sec = 0;
            0
        } else {
            raw_dt_sec.min(120)
        };
        self.last_tick_ms = now_ms;
        self.in_flow = user_typing;

        self.suppress_reason = if dnd {
            Some(SuppressReason::UserDnd)
        } else if is_quiet_hour(local_hour, cfg.quiet_hours_start, cfg.quiet_hours_end) {
            Some(SuppressReason::QuietHours)
        } else {
            None
        };

        if umeko_active_recently {
            self.active_streak_sec = self.active_streak_sec.saturating_add(dt_sec);
        } else {
            self.active_streak_sec = 0;
            return None;
        }

        // First visit of the day (if app stayed open across midnight)
        if !day_key.is_empty() && self.greeted_day_key != day_key && !user_typing {
            self.greeted_day_key = day_key.to_string();
            return Some(ProactiveCandidate {
                kind: TriggerKind::DailyFirstVisit,
                scene_cue: "新的一天第一次碰见对方开始忙活起来。".to_string(),
                manual: false,
            });
        }

        // Late-night work check (23:00..04:00) when not actively mid-keystroke
        if !user_typing
            && (local_hour >= 23 || local_hour <= 4)
            && self.active_streak_sec >= 25 * 60
            && now_ms.saturating_sub(self.last_late_night_hint_ms) >= 90 * 60 * 1000
        {
            self.last_late_night_hint_ms = now_ms;
            return Some(ProactiveCandidate {
                kind: TriggerKind::LateNightWork,
                scene_cue: format!("已经大半夜 {} 点多了，对方还在一直忙。", local_hour),
                manual: false,
            });
        }

        // Long continuous Umeko work session pause
        if !user_typing
            && self.active_streak_sec >= cfg.long_work_streak_sec
            && now_ms.saturating_sub(self.last_long_work_hint_ms) >= 60 * 60 * 1000
        {
            let mins = self.active_streak_sec / 60;
            self.last_long_work_hint_ms = now_ms;
            return Some(ProactiveCandidate {
                kind: TriggerKind::LongSessionPause,
                scene_cue: format!("对方连续在电脑前忙了差不多 {} 分钟没歇过。", mins),
                manual: false,
            });
        }

        None
    }
}

fn is_quiet_hour(hour: u8, start: u8, end: u8) -> bool {
    if start == end {
        return false;
    }
    if start < end {
        hour >= start && hour < end
    } else {
        hour >= start || hour < end
    }
}

fn default_manual_cue(kind: TriggerKind) -> &'static str {
    match kind {
        TriggerKind::FrustrationStreak => "对方刚才接连遇到好几个报错，停下来盯着屏幕叹了口气。",
        TriggerKind::LongTaskSuccess => "跑了挺久的一个任务刚刚顺利收尾了。",
        TriggerKind::LongTaskFailed => "跑了挺久的一个任务最后还是失败了，气氛有点闷。",
        TriggerKind::ApprovalStuck => "有个待确认弹窗悬在屏幕旁边两分钟没人点。",
        TriggerKind::DailyFirstVisit => "新的一天第一次和对方碰面。",
        TriggerKind::ReturnToUmeko => "对方离开一阵后刚刚又回到了这边。",
        TriggerKind::LateNightWork => "大半夜两点多了，对方居然还在亮着屏幕忙活。",
        TriggerKind::LongSessionPause => "对方已经连续忙了一个多小时，这会儿刚停下手。",
        TriggerKind::FocusWhisper => "对方正高度专注在打字，你想起一句关心的话，但不想直接打断他。",
        TriggerKind::Custom => "安静了一会儿，你顺口看了对方一眼。",
    }
}

fn truncate(s: &str, max_chars: usize) -> String {
    let mut out = String::new();
    for (i, ch) in s.chars().enumerate() {
        if i >= max_chars {
            out.push('…');
            break;
        }
        out.push(ch);
    }
    out
}
