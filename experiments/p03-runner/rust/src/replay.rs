//! Replay target adapter: returns recorded synthetic observations by step. No side effects.

use std::collections::{BTreeMap, BTreeSet};

use crate::domain::{Observation, Proposal};
use crate::run::Target;

pub struct ReplayTarget<'a> {
    observations: &'a BTreeMap<u64, Observation>,
    used: BTreeSet<u64>,
}

impl<'a> ReplayTarget<'a> {
    pub fn new(observations: &'a BTreeMap<u64, Observation>) -> Self {
        Self {
            observations,
            used: BTreeSet::new(),
        }
    }
}

impl Target for ReplayTarget<'_> {
    fn execute(
        &mut self,
        step: u64,
        _proposal: &Proposal,
        _operation_id: &str,
    ) -> Option<Observation> {
        let observation = self.observations.get(&step)?;
        self.used.insert(step);
        Some(observation.clone())
    }

    fn unused(&self) -> u64 {
        (self.observations.len() - self.used.len()) as u64
    }
}
