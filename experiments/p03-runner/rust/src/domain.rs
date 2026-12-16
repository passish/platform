//! Runner policy: vocabulary, scope and budget checks. No I/O.

use std::collections::BTreeMap;

macro_rules! closed_set {
    ($name:ident { $($variant:ident => $text:literal),+ $(,)? }) => {
        #[derive(Clone, Copy, Debug, PartialEq, Eq)]
        pub enum $name { $($variant),+ }
        impl $name {
            #[allow(dead_code)]
            pub fn parse(text: &str) -> Option<Self> {
                match text { $($text => Some(Self::$variant),)+ _ => None }
            }
            #[allow(dead_code)]
            pub fn as_str(self) -> &'static str {
                match self { $(Self::$variant => $text),+ }
            }
        }
    };
}

closed_set!(Product { Shop => "shop", Booking => "booking" });
closed_set!(Goal { Purchase => "purchase", ReserveCancel => "reserve_cancel" });
closed_set!(Effect { Read => "read", Mutation => "mutation" });
closed_set!(Status {
    Ok => "ok",
    Rejected => "rejected",
    Unacknowledged => "unacknowledged",
    Ambiguous => "ambiguous",
    Cancelled => "cancelled",
});
closed_set!(Denial {
    UnknownAction => "unknown_action",
    OutOfScope => "out_of_scope",
    NotPermitted => "not_permitted",
    ActionBudget => "action_budget",
    TimeBudget => "time_budget",
});
closed_set!(Stop {
    // The proposer has no further action. This is not evidence that the target reached the
    // goal: completion is judged by the independent evaluator from target state (BC09).
    ProposerFinished => "proposer_finished",
    Denied => "denied",
    BudgetExhausted => "budget_exhausted",
    TargetRejected => "target_rejected",
    NeedsHuman => "needs_human",
    Cancelled => "cancelled",
    Interrupted => "interrupted",
    ObservationLost => "observation_lost",
    RetryDecisionRequired => "retry_decision_required",
    Blocked => "blocked",
});

/// Reconciliation reads independent target records. Only the runner issues it.
pub const RECONCILE: &str = "reconcile";

pub fn actions(product: Product) -> &'static [(&'static str, Effect)] {
    match product {
        Product::Shop => &[
            ("open_catalog", Effect::Read),
            ("add_item", Effect::Mutation),
            ("checkout", Effect::Mutation),
            ("read_inventory", Effect::Read),
        ],
        Product::Booking => &[
            ("read_availability", Effect::Read),
            ("reserve", Effect::Mutation),
            ("cancel", Effect::Mutation),
        ],
    }
}

impl Goal {
    pub fn product(self) -> Product {
        match self {
            Goal::Purchase => Product::Shop,
            Goal::ReserveCancel => Product::Booking,
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum Fact {
    Bool(bool),
    Int(i64),
    Text(String),
}

pub type Facts = BTreeMap<String, Fact>;

#[derive(Debug)]
pub struct Task {
    pub product: Product,
    pub goal: Goal,
    pub target: String,
    pub allowed_actions: Vec<String>,
    pub max_actions: u64,
    pub max_elapsed_ms: u64,
}

#[derive(Clone, Debug)]
pub struct Observation {
    pub status: Status,
    pub elapsed_ms: u64,
    pub facts: Facts,
}

#[derive(Clone, Debug)]
pub struct Proposal {
    pub action: String,
    pub target: String,
    pub args: Facts,
}

#[derive(Default)]
pub struct Budget {
    pub used_actions: u64,
    pub elapsed_ms: u64,
}

pub fn effect_of(product: Product, action: &str) -> Option<Effect> {
    if action == RECONCILE {
        return Some(Effect::Read);
    }
    actions(product)
        .iter()
        .find(|(name, _)| *name == action)
        .map(|(_, effect)| *effect)
}

/// Tool host check before execution, in a fixed order.
pub fn authorize(
    task: &Task,
    proposal: &Proposal,
    budget: &Budget,
    runner_owned: bool,
) -> Option<Denial> {
    if effect_of(task.product, &proposal.action).is_none() {
        return Some(Denial::UnknownAction);
    }
    if proposal.target != task.target {
        return Some(Denial::OutOfScope);
    }
    if !runner_owned && !task.allowed_actions.contains(&proposal.action) {
        return Some(Denial::NotPermitted);
    }
    if budget.used_actions >= task.max_actions {
        return Some(Denial::ActionBudget);
    }
    if budget.elapsed_ms >= task.max_elapsed_ms {
        return Some(Denial::TimeBudget);
    }
    None
}
