//! Deterministic proposer adapter: a fixed plan per goal. It stands in for an agent; no model.

use crate::domain::{Fact, Facts, Goal, Observation, Proposal, Task};
use crate::run::Proposer;

fn args(pairs: &[(&str, Fact)]) -> Facts {
    pairs
        .iter()
        .map(|(k, v)| (k.to_string(), v.clone()))
        .collect()
}

fn plan(goal: Goal, index: usize) -> Option<(&'static str, Facts)> {
    let text = |s: &str| Fact::Text(s.to_string());
    let step = match (goal, index) {
        (Goal::Purchase, 0) => ("open_catalog", args(&[])),
        (Goal::Purchase, 1) => (
            "add_item",
            args(&[("quantity", Fact::Int(2)), ("sku", text("mug"))]),
        ),
        (Goal::Purchase, 2) => ("checkout", args(&[])),
        (Goal::Purchase, 3) => ("read_inventory", args(&[("sku", text("mug"))])),
        (Goal::ReserveCancel, 0) => ("read_availability", args(&[])),
        (Goal::ReserveCancel, 1) => ("reserve", args(&[("slot", text("slot-09"))])),
        (Goal::ReserveCancel, 2) => ("cancel", args(&[("slot", text("slot-09"))])),
        (Goal::ReserveCancel, 3) => ("read_availability", args(&[])),
        _ => return None,
    };
    Some(step)
}

pub struct ScriptedProposer;

impl Proposer for ScriptedProposer {
    fn propose(
        &mut self,
        task: &Task,
        completed: usize,
        _last: Option<&Observation>,
    ) -> Option<Proposal> {
        let (action, args) = plan(task.goal, completed)?;
        Some(Proposal {
            action: action.to_string(),
            target: task.target.clone(),
            args,
        })
    }
}
