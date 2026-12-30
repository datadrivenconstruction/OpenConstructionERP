//! Who is told of an incident of each severity and how fast, under one of the four regimes.
//! `escalation.json` is the table of `service.py`; the comparison reads every regime.

use std::sync::LazyLock;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask};
use serde::{Deserialize, Serialize};

#[derive(Deserialize, Serialize)]
struct Entry {
    severity: String,
    notify_roles: Vec<String>,
    notify_within_hours: i64,
    regulation_ref: Option<String>,
}

#[derive(Deserialize)]
struct Table {
    osha: Vec<Entry>,
    hse_uk: Vec<Entry>,
    dguv: Vec<Entry>,
    iso45001: Vec<Entry>,
}

static TABLE: LazyLock<Table> =
    LazyLock::new(|| serde_json::from_str(include_str!("escalation.json")).expect("the comparison reads it"));

#[derive(Serialize)]
struct Matrix {
    regime: &'static str,
    entries: &'static [Entry],
}

pub(crate) async fn matrix(ctx: Ctx, _: Principal) -> Outcome {
    let (regime, entries) = match ask::one_of(&ctx, "regime", &["osha", "hse_uk", "dguv", "iso45001"])? {
        Some("osha") => ("osha", &TABLE.osha),
        Some("hse_uk") => ("hse_uk", &TABLE.hse_uk),
        Some("dguv") => ("dguv", &TABLE.dguv),
        Some("iso45001") | None => ("iso45001", &TABLE.iso45001),
        Some(_) => return Err(Stop::Forward("a regime Python refuses")),
    };
    Reply::json(&Matrix { regime, entries })
}
