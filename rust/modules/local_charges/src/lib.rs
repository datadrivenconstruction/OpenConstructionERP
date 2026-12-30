//! Local charges: the names to offer for a country. The charges themselves are calculated and
//! validated by Python.

use std::{
    collections::{BTreeSet, HashMap},
    sync::Arc,
};

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, State, Stop, ask,
    num::Num,
    stored::{Record, Stored, failed},
    text::py_strip,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;

#[must_use]
pub fn module() -> Module {
    Module::new("local_charges")
        .get(
            "charge_names",
            "/api/v1/local-charges/charge-names",
            Access::Permission("local_charges.read"),
            State::On,
            charge_names,
        )
        .reading(|ctx| country(ctx).map(drop))
}

#[derive(Clone, Serialize, Deserialize)]
struct Name {
    code: String,
    name: String,
    base: Option<String>,
}

#[derive(Serialize)]
struct Names {
    names: Vec<Name>,
    bases: BTreeSet<String>,
}

#[derive(sqlx::FromRow)]
struct Rule {
    charge_code: String,
    charge_name: String,
    base: String,
    withdrawn: bool,
    brackets: Stored<Option<Vec<Record>>>,
}

fn country(ctx: &Ctx) -> Result<String, Stop> {
    Ok(py_strip(ask::required(ask::text(ctx, "country", 2, 2)?)?).to_uppercase())
}

/// Python reads the brackets of every version, and fails on a limit that is no number.
fn readable(bracket: &Record) -> Result<bool, Stop> {
    for name in ["up_to", "rate_pct"] {
        let known = match bracket.get(name) {
            None | Some(Value::Null | Value::Number(_)) => true,
            Some(Value::String(text)) => Num::read(text)?.is_some(),
            Some(_) => false,
        };
        if !known {
            return Ok(false);
        }
    }
    Ok(true)
}

/// What the packs of the country name, then what was entered, each code once.
async fn charge_names(ctx: Ctx, _: Principal) -> Outcome {
    let country = country(&ctx)?;
    let rules: Vec<Rule> = sqlx::query_as(
        "SELECT charge_code, charge_name, base, withdrawn_at IS NOT NULL AS withdrawn, brackets::text AS brackets \
           FROM oe_local_charges_rule WHERE country = $1 ORDER BY chain_id, version",
    )
    .bind(&country)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    let declared: Arc<HashMap<String, Vec<Name>>> = ctx.registry("tables/local_charge_kinds.json")?;
    let mut names = declared.get(&country).cloned().unwrap_or_default();
    let mut bases = BTreeSet::new();
    for rule in rules {
        for bracket in rule.brackets.0.iter().flatten() {
            if !readable(bracket)? {
                return Err(Stop::Forward("a bracket that is no number"));
            }
        }
        if rule.withdrawn {
            continue;
        }
        bases.insert(rule.base.clone());
        if names.iter().all(|name| name.code != rule.charge_code) {
            names.push(Name { code: rule.charge_code, name: rule.charge_name, base: Some(rule.base) });
        }
    }
    Reply::json(&Names { names, bases })
}
