//! Application loop: propose, authorize, execute, reconcile, stop. Ports are traits.

use crate::domain::{
    Budget, Denial, Effect, Fact, Observation, Proposal, RECONCILE, Status, Stop, Task, authorize,
    effect_of,
};

/// Proposes one action at a time. It cannot authorize, retry or reconcile.
pub trait Proposer {
    fn propose(
        &mut self,
        task: &Task,
        completed: usize,
        last: Option<&Observation>,
    ) -> Option<Proposal>;
}

/// Executes an authorized action and returns its observation, or None if none arrived.
pub trait Target {
    fn execute(
        &mut self,
        step: u64,
        proposal: &Proposal,
        operation_id: &str,
    ) -> Option<Observation>;
    fn unused(&self) -> u64;
}

pub enum Event {
    Action {
        step: u64,
        proposal: Proposal,
        effect: Option<Effect>,
        operation_id: String,
    },
    Decision {
        step: u64,
        denial: Option<Denial>,
        actions_remaining: u64,
    },
    Outcome {
        step: u64,
        stop: Stop,
        reason: Option<Denial>,
        actions_used: u64,
        elapsed_ms: u64,
        committed: Vec<String>,
        pending: Option<String>,
        unused_observations: u64,
    },
}

struct Run<'t, T: Target> {
    task: &'t Task,
    target: T,
    attempt: u64,
    events: Vec<Event>,
    budget: Budget,
    committed: Vec<String>,
    step: u64,
    completed: usize,
}

/// What one executed action returned.
struct Executed {
    operation_id: String,
    effect: Option<Effect>,
    observation: Observation,
}

impl<T: Target> Run<'_, T> {
    fn finish(mut self, stop: Stop, pending: Option<String>, reason: Option<Denial>) -> Vec<Event> {
        self.events.push(Event::Outcome {
            step: self.step + 1,
            stop,
            reason,
            actions_used: self.budget.used_actions,
            elapsed_ms: self.budget.elapsed_ms,
            committed: self.committed.clone(),
            pending,
            unused_observations: self.target.unused(),
        });
        self.events
    }

    fn execute(
        &mut self,
        proposal: Proposal,
        runner_owned: bool,
        pending: Option<&str>,
    ) -> Result<Executed, (Stop, Option<String>, Option<Denial>)> {
        self.step += 1;
        let effect = effect_of(self.task.product, &proposal.action);
        let operation_id = format!("op-{}-{:04}", self.attempt, self.step);
        let denial = authorize(self.task, &proposal, &self.budget, runner_owned);
        let remaining = self.task.max_actions - self.budget.used_actions;
        let step = self.step;
        self.events.push(Event::Action {
            step,
            proposal: proposal.clone(),
            effect,
            operation_id: operation_id.clone(),
        });
        self.events.push(Event::Decision {
            step,
            denial,
            actions_remaining: remaining,
        });
        if let Some(denial) = denial {
            let stop = match denial {
                Denial::ActionBudget | Denial::TimeBudget => Stop::BudgetExhausted,
                _ => Stop::Denied,
            };
            return Err((stop, pending.map(str::to_string), Some(denial)));
        }
        self.budget.used_actions += 1;
        let Some(observation) = self.target.execute(step, &proposal, &operation_id) else {
            let pending = if effect == Some(Effect::Mutation) {
                Some(operation_id)
            } else {
                pending.map(str::to_string)
            };
            return Err((Stop::Interrupted, pending, None));
        };
        self.budget.elapsed_ms += observation.elapsed_ms;
        Ok(Executed {
            operation_id,
            effect,
            observation,
        })
    }
}

pub fn run<T: Target>(
    task: &Task,
    proposer: &mut impl Proposer,
    target: T,
    attempt: u64,
) -> Vec<Event> {
    let mut state = Run {
        task,
        target,
        attempt,
        events: Vec::new(),
        budget: Budget::default(),
        committed: Vec::new(),
        step: 0,
        completed: 0,
    };
    let mut last: Option<Observation> = None;
    loop {
        let Some(proposal) = proposer.propose(task, state.completed, last.as_ref()) else {
            return state.finish(Stop::ProposerFinished, None, None);
        };
        let mut executed = match state.execute(proposal, false, None) {
            Ok(executed) => executed,
            Err((stop, pending, reason)) => return state.finish(stop, pending, reason),
        };
        let terminal = match executed.observation.status {
            Status::Rejected => Some(Stop::TargetRejected),
            Status::Ambiguous => Some(Stop::NeedsHuman),
            Status::Cancelled => Some(Stop::Cancelled),
            _ => None,
        };
        if let Some(stop) = terminal {
            // A cancelled or ambiguous mutation has an unknown effect and stays pending.
            let uncertain = executed.effect == Some(Effect::Mutation)
                && executed.observation.status != Status::Rejected;
            return state.finish(stop, uncertain.then_some(executed.operation_id), None);
        }
        if executed.observation.status == Status::Unacknowledged {
            if executed.effect != Some(Effect::Mutation) {
                return state.finish(Stop::ObservationLost, None, None);
            }
            // A lost acknowledgement is reconciled, never retried by the runner or proposer.
            let op = executed.operation_id.clone();
            let mut args = crate::domain::Facts::new();
            args.insert("operation_id".to_string(), Fact::Text(op.clone()));
            let check = Proposal {
                action: RECONCILE.to_string(),
                target: task.target.clone(),
                args,
            };
            let reconciled = match state.execute(check, true, Some(&op)) {
                Ok(reconciled) => reconciled,
                Err((stop, pending, reason)) => return state.finish(stop, pending, reason),
            };
            if reconciled.observation.status == Status::Cancelled {
                return state.finish(Stop::Cancelled, Some(op), None);
            }
            let ok = reconciled.observation.status == Status::Ok;
            let outcome = if ok {
                reconciled.observation.facts.get("effect")
            } else {
                None
            };
            match outcome {
                Some(Fact::Text(text)) if text == "committed" => {}
                Some(Fact::Text(text)) if text == "absent" => {
                    return state.finish(Stop::RetryDecisionRequired, Some(op), None);
                }
                _ => return state.finish(Stop::Blocked, Some(op), None),
            }
            executed.observation = reconciled.observation;
        }
        if executed.effect == Some(Effect::Mutation) {
            state.committed.push(executed.operation_id);
        }
        state.completed += 1;
        last = Some(executed.observation);
    }
}
