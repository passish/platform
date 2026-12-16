//! Wire contract p03.runner.v1: validate replay input and encode output envelopes.
//!
//! Validation order is part of the contract so that every implementation reports the same
//! first error: object type, smallest unknown key, missing keys in declared order, then
//! values in declared order. Header fields precede sequence checks, which precede payload.

use std::collections::BTreeMap;

use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde_json::{Map, Number, Value, json};

use crate::domain::{Fact, Facts, Goal, Observation, Product, Status, Task, actions};
use crate::run::Event;

pub const SCHEMA_VERSION: &str = "p03.runner.v2";
pub const MAX_INPUT_BYTES: usize = 65_536;
const MAX_ENVELOPES: usize = 64;
const MAX_ATTEMPT: i128 = 10;
const MAX_STEP: i128 = 1_000;
const MAX_ACTIONS: i128 = 30;
const MAX_ELAPSED_MS: i128 = 120_000;
const MAX_ALLOWED_ACTIONS: usize = 8;
const MAX_FACTS: usize = 8;
const MAX_FACT_INT: i128 = 1_000_000;
const MAX_DEPTH: usize = 16;

const ENVELOPE_FIELDS: &[&str] = &[
    "schema_version",
    "run_id",
    "case_id",
    "product",
    "attempt",
    "step",
    "kind",
    "payload",
];
const TASK_FIELDS: &[&str] = &[
    "goal",
    "target",
    "allowed_actions",
    "max_actions",
    "max_elapsed_ms",
];
const OBSERVATION_FIELDS: &[&str] = &["status", "elapsed_ms", "facts"];

pub struct ContractError {
    code: &'static str,
    index: Option<usize>,
    field: Option<String>,
}

impl ContractError {
    fn new(code: &'static str, index: Option<usize>, field: Option<&str>) -> Self {
        Self {
            code,
            index,
            field: field.map(str::to_string),
        }
    }

    pub fn encode(&self) -> String {
        line(&json!({"error": {"code": self.code, "field": self.field, "index": self.index}}))
    }
}

type Result<T> = std::result::Result<T, ContractError>;

fn err<T>(code: &'static str, index: usize, field: &str) -> Result<T> {
    Err(ContractError::new(code, Some(index), Some(field)))
}

#[derive(Clone, PartialEq)]
pub struct Header {
    pub run_id: String,
    pub case_id: String,
    pub product: Product,
    pub attempt: u64,
}

pub struct Replay {
    pub header: Header,
    pub task: Task,
    pub observations: BTreeMap<u64, Observation>,
}

/// A JSON value whose objects reject duplicate keys after unescaping, at any depth.
///
/// The duplicate is reported when its object closes, as Python's object_pairs_hook does, so a
/// syntax error inside the same object wins in both implementations.
struct Strict(Value);

impl<'de> Deserialize<'de> for Strict {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        deserializer.deserialize_any(StrictVisitor)
    }
}

struct StrictVisitor;

impl<'de> Visitor<'de> for StrictVisitor {
    type Value = Strict;

    fn expecting(&self, formatter: &mut std::fmt::Formatter) -> std::fmt::Result {
        formatter.write_str("a JSON value")
    }

    fn visit_bool<E>(self, value: bool) -> std::result::Result<Strict, E> {
        Ok(Strict(Value::Bool(value)))
    }

    fn visit_i64<E>(self, value: i64) -> std::result::Result<Strict, E> {
        Ok(Strict(Value::from(value)))
    }

    fn visit_u64<E>(self, value: u64) -> std::result::Result<Strict, E> {
        Ok(Strict(Value::from(value)))
    }

    fn visit_f64<E: de::Error>(self, value: f64) -> std::result::Result<Strict, E> {
        Number::from_f64(value)
            .map(|n| Strict(Value::Number(n)))
            .ok_or_else(|| E::custom("non-finite number"))
    }

    fn visit_str<E>(self, value: &str) -> std::result::Result<Strict, E> {
        Ok(Strict(Value::String(value.to_string())))
    }

    fn visit_string<E>(self, value: String) -> std::result::Result<Strict, E> {
        Ok(Strict(Value::String(value)))
    }

    fn visit_unit<E>(self) -> std::result::Result<Strict, E> {
        Ok(Strict(Value::Null))
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> std::result::Result<Strict, A::Error> {
        let mut items = Vec::new();
        while let Some(Strict(item)) = seq.next_element()? {
            items.push(item);
        }
        Ok(Strict(Value::Array(items)))
    }

    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> std::result::Result<Strict, A::Error> {
        let mut object = Map::new();
        let mut duplicate = false;
        while let Some(key) = map.next_key::<String>()? {
            let Strict(value) = map.next_value()?;
            duplicate |= object.insert(key, value).is_some();
        }
        if duplicate {
            return Err(de::Error::custom("duplicate object key"));
        }
        Ok(Strict(Value::Object(object)))
    }
}

/// Reject nesting beyond MAX_DEPTH. serde_json itself stops at 128 and rejects strings that
/// are not Unicode scalar values, which the Python implementation checks explicitly.
fn within_depth(value: &Value, depth: usize) -> bool {
    match value {
        Value::Array(items) => {
            depth <= MAX_DEPTH && items.iter().all(|v| within_depth(v, depth + 1))
        }
        Value::Object(map) => {
            depth <= MAX_DEPTH && map.values().all(|v| within_depth(v, depth + 1))
        }
        _ => true,
    }
}

fn is_identifier(text: &str) -> bool {
    let bytes = text.as_bytes();
    (1..=64).contains(&bytes.len())
        && matches!(bytes[0], b'a'..=b'z' | b'0'..=b'9')
        && bytes[1..]
            .iter()
            .all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'-'))
}

fn is_fact_key(text: &str) -> bool {
    let bytes = text.as_bytes();
    (1..=32).contains(&bytes.len())
        && bytes[0].is_ascii_lowercase()
        && bytes[1..]
            .iter()
            .all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'_'))
}

fn object<'v>(
    raw: &'v Value,
    fields: &[&str],
    index: Option<usize>,
    prefix: &str,
) -> Result<&'v Map<String, Value>> {
    let Value::Object(map) = raw else {
        let field = prefix.trim_end_matches('.');
        return Err(ContractError::new(
            "type",
            index,
            (!field.is_empty()).then_some(field),
        ));
    };
    // serde_json's default Map is a BTreeMap, so the first unknown key is the smallest one.
    if let Some(unknown) = map.keys().find(|key| !fields.contains(&key.as_str())) {
        return Err(ContractError::new(
            "unknown_field",
            index,
            Some(&format!("{prefix}{unknown}")),
        ));
    }
    if let Some(missing) = fields.iter().find(|name| !map.contains_key(**name)) {
        return Err(ContractError::new(
            "missing_field",
            index,
            Some(&format!("{prefix}{missing}")),
        ));
    }
    Ok(map)
}

fn string<'v>(value: &'v Value, index: usize, field: &str) -> Result<&'v str> {
    value.as_str().map_or_else(|| err("type", index, field), Ok)
}

fn identifier(value: &Value, index: usize, field: &str) -> Result<String> {
    let text = string(value, index, field)?;
    if !is_identifier(text) {
        return err("value", index, field);
    }
    Ok(text.to_string())
}

fn integer(value: &Value, index: usize, field: &str, low: i128, high: i128) -> Result<i128> {
    let number = match value {
        Value::Number(n) => n
            .as_i64()
            .map(i128::from)
            .or_else(|| n.as_u64().map(i128::from)),
        _ => None,
    };
    let Some(number) = number else {
        return err("type", index, field);
    };
    if !(low..=high).contains(&number) {
        return err("value", index, field);
    }
    Ok(number)
}

fn member<E>(parse: fn(&str) -> Option<E>, value: &Value, index: usize, field: &str) -> Result<E> {
    parse(string(value, index, field)?).map_or_else(|| err("value", index, field), Ok)
}

fn task(raw: &Value, index: usize, product: Product) -> Result<Task> {
    let payload = object(raw, TASK_FIELDS, Some(index), "payload.")?;
    let goal = member(Goal::parse, &payload["goal"], index, "payload.goal")?;
    if goal.product() != product {
        return err("mismatch", index, "payload.goal");
    }
    let target = identifier(&payload["target"], index, "payload.target")?;
    let field = "payload.allowed_actions";
    let Value::Array(allowed) = &payload["allowed_actions"] else {
        return err("type", index, field);
    };
    if !(1..=MAX_ALLOWED_ACTIONS).contains(&allowed.len()) {
        return err("value", index, field);
    }
    let mut allowed_actions: Vec<String> = Vec::with_capacity(allowed.len());
    for item in allowed {
        let action = string(item, index, field)?;
        let known = actions(product).iter().any(|(name, _)| *name == action);
        if !known || allowed_actions.iter().any(|a| a == action) {
            return err("value", index, field);
        }
        allowed_actions.push(action.to_string());
    }
    let max_actions = integer(
        &payload["max_actions"],
        index,
        "payload.max_actions",
        1,
        MAX_ACTIONS,
    )?;
    let max_elapsed = integer(
        &payload["max_elapsed_ms"],
        index,
        "payload.max_elapsed_ms",
        1,
        MAX_ELAPSED_MS,
    )?;
    Ok(Task {
        product,
        goal,
        target,
        allowed_actions,
        max_actions: max_actions as u64,
        max_elapsed_ms: max_elapsed as u64,
    })
}

fn fact(value: &Value, index: usize, field: &str) -> Result<Fact> {
    match value {
        Value::Bool(flag) => Ok(Fact::Bool(*flag)),
        Value::Number(_) => Ok(Fact::Int(
            integer(value, index, field, 0, MAX_FACT_INT)? as i64
        )),
        Value::String(_) => Ok(Fact::Text(identifier(value, index, field)?)),
        _ => err("type", index, field),
    }
}

fn observation(raw: &Value, index: usize) -> Result<Observation> {
    let payload = object(raw, OBSERVATION_FIELDS, Some(index), "payload.")?;
    let status = member(Status::parse, &payload["status"], index, "payload.status")?;
    let elapsed = integer(
        &payload["elapsed_ms"],
        index,
        "payload.elapsed_ms",
        0,
        MAX_ELAPSED_MS,
    )?;
    let Value::Object(raw_facts) = &payload["facts"] else {
        return err("type", index, "payload.facts");
    };
    if raw_facts.len() > MAX_FACTS {
        return err("too_many", index, "payload.facts");
    }
    let mut facts = Facts::new();
    for (key, value) in raw_facts {
        if !is_fact_key(key) {
            return err("value", index, "payload.facts");
        }
        facts.insert(
            key.clone(),
            fact(value, index, &format!("payload.facts.{key}"))?,
        );
    }
    Ok(Observation {
        status,
        elapsed_ms: elapsed as u64,
        facts,
    })
}

pub fn parse(data: &[u8]) -> Result<Replay> {
    if data.len() > MAX_INPUT_BYTES {
        return Err(ContractError::new("too_large", None, None));
    }
    let Strict(document) =
        serde_json::from_slice(data).map_err(|_| ContractError::new("json", None, None))?;
    if !within_depth(&document, 1) {
        return Err(ContractError::new("json", None, None));
    }
    let Value::Array(envelopes) = document else {
        return Err(ContractError::new("type", None, None));
    };
    if envelopes.is_empty() {
        return Err(ContractError::new("sequence", None, None));
    }
    if envelopes.len() > MAX_ENVELOPES {
        return Err(ContractError::new("too_many", None, None));
    }
    let mut first: Option<Header> = None;
    let mut task_value: Option<Task> = None;
    let mut observations = BTreeMap::new();
    let mut previous: i128 = -1;
    for (index, raw) in envelopes.iter().enumerate() {
        let envelope = object(raw, ENVELOPE_FIELDS, Some(index), "")?;
        let version = string(&envelope["schema_version"], index, "schema_version")?;
        if version != SCHEMA_VERSION {
            return err("schema_version", index, "schema_version");
        }
        let header = Header {
            run_id: identifier(&envelope["run_id"], index, "run_id")?,
            case_id: identifier(&envelope["case_id"], index, "case_id")?,
            product: member(Product::parse, &envelope["product"], index, "product")?,
            attempt: integer(&envelope["attempt"], index, "attempt", 1, MAX_ATTEMPT)? as u64,
        };
        let step = integer(&envelope["step"], index, "step", 0, MAX_STEP)?;
        let kind = string(&envelope["kind"], index, "kind")?;
        // Output kinds (action, decision, outcome) are not valid input.
        if kind != "task" && kind != "observation" {
            return err("value", index, "kind");
        }
        match &first {
            None => {
                if kind != "task" || step != 0 {
                    return err(
                        "sequence",
                        index,
                        if kind == "task" { "step" } else { "kind" },
                    );
                }
                first = Some(header.clone());
            }
            Some(first) => {
                if kind != "observation" {
                    return err("sequence", index, "kind");
                }
                if step <= previous {
                    return err("sequence", index, "step");
                }
                if header.run_id != first.run_id {
                    return err("mismatch", index, "run_id");
                }
                if header.case_id != first.case_id {
                    return err("mismatch", index, "case_id");
                }
                if header.product != first.product {
                    return err("mismatch", index, "product");
                }
                if header.attempt != first.attempt {
                    return err("mismatch", index, "attempt");
                }
            }
        }
        previous = step;
        if kind == "task" {
            task_value = Some(task(&envelope["payload"], index, header.product)?);
        } else {
            observations.insert(step as u64, observation(&envelope["payload"], index)?);
        }
    }
    let (Some(header), Some(task)) = (first, task_value) else {
        unreachable!("first envelope is a task")
    };
    Ok(Replay {
        header,
        task,
        observations,
    })
}

fn line(value: &Value) -> String {
    // Without the preserve_order feature, serde_json objects serialize with sorted keys.
    let mut text = serde_json::to_string(value).expect("serializable value");
    text.push('\n');
    text
}

fn facts_json(facts: &Facts) -> Value {
    let map = facts
        .iter()
        .map(|(key, fact)| {
            let value = match fact {
                Fact::Bool(flag) => json!(flag),
                Fact::Int(number) => json!(number),
                Fact::Text(text) => json!(text),
            };
            (key.clone(), value)
        })
        .collect();
    Value::Object(map)
}

pub fn encode(header: &Header, events: &[Event]) -> String {
    let mut output = String::new();
    for event in events {
        let (step, kind, payload) = match event {
            Event::Action {
                step,
                proposal,
                effect,
                operation_id,
            } => (
                *step,
                "action",
                json!({
                    "action": proposal.action,
                    "args": facts_json(&proposal.args),
                    "effect": effect.map(|e| e.as_str()),
                    "operation_id": operation_id,
                    "target": proposal.target,
                }),
            ),
            Event::Decision {
                step,
                denial,
                actions_remaining,
            } => (
                *step,
                "decision",
                json!({
                    "actions_remaining": actions_remaining,
                    "reason": denial.map(|d| d.as_str()),
                    "verdict": if denial.is_none() { "allowed" } else { "denied" },
                }),
            ),
            Event::Outcome {
                step,
                stop,
                reason,
                actions_used,
                elapsed_ms,
                committed,
                pending,
                unused_observations,
            } => (
                *step,
                "outcome",
                json!({
                    "actions_used": actions_used,
                    "committed_operations": committed,
                    "elapsed_ms": elapsed_ms,
                    "pending_operation": pending,
                    "reason": reason.map(|d| d.as_str()),
                    "status": stop.as_str(),
                    "unused_observations": unused_observations,
                }),
            ),
        };
        output.push_str(&line(&json!({
            "attempt": header.attempt,
            "case_id": header.case_id,
            "kind": kind,
            "payload": payload,
            "product": header.product.as_str(),
            "run_id": header.run_id,
            "schema_version": SCHEMA_VERSION,
            "step": step,
        })));
    }
    output
}
