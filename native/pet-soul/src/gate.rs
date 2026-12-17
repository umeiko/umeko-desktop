//! System-1 Intervention Gate (MemoProAgent / SIMPL inspired cost-benefit gate).
//!
//! Decides locally at zero LLM cost whether a proactive candidate should:
//! - stay completely silent (`SilentL0`),
//! - surface as a non-intrusive badge (`WhisperL1`), or
//! - wake System-2 LLM for a gentle bubble (`Speak`).

use serde::{Deserialize, Serialize};

use crate::hooks::{AggregatedContext, ProactiveCandidate, SuppressReason, TriggerKind};
use crate::model::{clamp_i32, ActionTier, Intensity, SoulConfig, SoulState};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GateDecision {
    pub tier: ActionTier,
    pub care_value: i32,
    pub interruption_cost: i32,
    pub should_wake_llm: bool,
    pub reason: String,
}

pub fn evaluate_gate(
    state: &SoulState,
    ctx: &AggregatedContext,
    candidate: &ProactiveCandidate,
    cfg: &SoulConfig,
    now_ms: u64,
    day_key: &str,
) -> GateDecision {
    let care_value = clamp_i32(
        candidate.kind.base_care_value() + state.intensity.gate_bias(),
        5,
        98,
    );

    // 1. Hard veto: User DND always blocks; QuietHours blocks non-late-night triggers.
    if let Some(suppress) = ctx.suppress_reason {
        let hard_veto = matches!(suppress, SuppressReason::UserDnd)
            || candidate.kind != TriggerKind::LateNightWork;
        if hard_veto && !candidate.manual {
            return GateDecision {
                tier: ActionTier::SilentL0,
                care_value,
                interruption_cost: 99,
                should_wake_llm: false,
                reason: format!("suppressed:{:?}", suppress),
            };
        }
    }

    // 2. While deeply disgusted, never proactively reach out warmly.
    if state.disgust_turns > 0 && !candidate.manual {
        return GateDecision {
            tier: ActionTier::SilentL0,
            care_value: clamp_i32(care_value - 40, 5, 95),
            interruption_cost: 90,
            should_wake_llm: false,
            reason: "disgust_cooldown".to_string(),
        };
    }

    // 3. Budget & cooldown check (for automatic triggers).
    let count_today = if state.proactive_day_key == day_key {
        state.proactive_count_today
    } else {
        0
    };
    let since_last_sec = now_ms.saturating_sub(state.last_proactive_ms) / 1000;
    let backoff_mult = 1u64 << (state.backoff_level.min(3) as u64);
    let effective_cooldown = cfg.min_proactive_interval_sec.saturating_mul(backoff_mult);

    if !candidate.manual {
        if count_today >= cfg.daily_proactive_budget {
            return GateDecision {
                tier: ActionTier::SilentL0,
                care_value,
                interruption_cost: 95,
                should_wake_llm: false,
                reason: "daily_budget_exhausted".to_string(),
            };
        }
        if state.last_proactive_ms > 0 && since_last_sec < effective_cooldown {
            return GateDecision {
                tier: ActionTier::SilentL0,
                care_value,
                interruption_cost: 88,
                should_wake_llm: false,
                reason: "cooldown_active".to_string(),
            };
        }
    }

    // 4. Compute InterruptionCost.
    let mut interruption_cost = 26;
    if ctx.in_flow {
        interruption_cost += 48;
    }
    if state.intensity == Intensity::Quiet {
        interruption_cost += 34;
    }
    interruption_cost += (state.backoff_level as i32 * 14).min(36);
    interruption_cost = clamp_i32(interruption_cost, 8, 99);

    // 5. Tier selection.
    if candidate.kind == TriggerKind::FocusWhisper || ctx.in_flow {
        return GateDecision {
            tier: ActionTier::WhisperL1,
            care_value,
            interruption_cost: interruption_cost.max(care_value + 2),
            should_wake_llm: true,
            reason: "flow_protected_whisper".to_string(),
        };
    }

    if interruption_cost - care_value >= 20 && !candidate.manual {
        GateDecision {
            tier: ActionTier::SilentL0,
            care_value,
            interruption_cost,
            should_wake_llm: false,
            reason: "cost_exceeds_care".to_string(),
        }
    } else if interruption_cost > care_value {
        GateDecision {
            tier: ActionTier::WhisperL1,
            care_value,
            interruption_cost,
            should_wake_llm: true,
            reason: "borderline_whisper".to_string(),
        }
    } else {
        GateDecision {
            tier: ActionTier::Speak,
            care_value,
            interruption_cost,
            should_wake_llm: true,
            reason: "task_boundary_clear".to_string(),
        }
    }
}
