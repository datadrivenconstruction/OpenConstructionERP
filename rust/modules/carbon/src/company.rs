//! The energy balance of the company's confirmed activities, by site, carrier and month.

use std::collections::BTreeMap;

use oe_core::{Ctx, Outcome, Principal, Reply, Stop, ask, num::Num};
use serde::{Serialize, Serializer, ser::SerializeMap};
use sqlx::FromRow;

/// The carriers in the order the balance lists them.
const CARRIERS: [&str; 5] = ["electricity", "district_heat", "natural_gas", "diesel", "heating_oil"];

const READINGS: &str = "SELECT coalesce(t.project_id::text, '') AS site, coalesce(p.name, '') AS name, \
     t.status, t.carrier, t.period, t.activity_amount::text AS amount, t.activity_unit AS unit, \
     t.energy_kwh::text AS energy, t.co2e_kg::text AS co2e \
     FROM oe_carbon_company_activity t LEFT JOIN oe_projects_project p ON p.id = t.project_id \
     WHERE t.reporting_year = $1 AND ($2 OR t.created_by = $3) ORDER BY t.created_at, t.ctid";

#[derive(FromRow)]
struct Reading {
    site: String,
    name: String,
    status: String,
    carrier: Option<String>,
    period: Option<String>,
    amount: Option<String>,
    unit: Option<String>,
    energy: Option<String>,
    co2e: Option<String>,
}

#[derive(Clone, Copy)]
struct Figures {
    energy: Num,
    co2e: Num,
}

impl Figures {
    const NONE: Self = Self { energy: Num::ZERO, co2e: Num::ZERO };

    fn add(&mut self, other: Self) -> Result<(), Stop> {
        self.energy = self.energy.plus(other.energy)?;
        self.co2e = self.co2e.plus(other.co2e)?;
        Ok(())
    }
}

struct Carrier {
    carrier: String,
    amount: Num,
    unit: Option<String>,
    sums: Figures,
}

struct Site {
    id: String,
    name: String,
    carriers: Vec<Carrier>,
    months: BTreeMap<String, Num>,
}

#[derive(Serialize)]
struct CarrierOut {
    carrier: String,
    amount: Num,
    unit: Option<String>,
    energy_kwh: Num,
    co2e_kg: Num,
}

#[derive(Serialize)]
struct SiteOut {
    site_id: Option<String>,
    site_name: String,
    energy_kwh: Num,
    co2e_kg: Num,
    carriers: Vec<CarrierOut>,
    months: BTreeMap<String, Num>,
}

#[derive(Serialize)]
struct Total {
    energy_kwh: Num,
    co2e_kg: Num,
}

/// The carriers in the order they first appear in the sites.
struct ByCarrier(Vec<(String, Figures)>);

impl Serialize for ByCarrier {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.0.len()))?;
        for (carrier, sums) in &self.0 {
            map.serialize_entry(carrier, &Total { energy_kwh: sums.energy, co2e_kg: sums.co2e })?;
        }
        map.end()
    }
}

#[derive(Serialize)]
struct Balance {
    year: i64,
    pending_confirmation: usize,
    sites: Vec<SiteOut>,
    by_carrier: ByCarrier,
    total: Total,
}

fn amount(text: Option<&str>) -> Result<Num, Stop> {
    Num::read(text.unwrap_or("None"))?.ok_or(Stop::Forward("a reading without a number"))
}

/// The sites in the order their first reading was entered, and how many readings wait.
fn sites_of(readings: Vec<Reading>) -> Result<(Vec<Site>, usize), Stop> {
    let (mut sites, mut pending): (Vec<Site>, usize) = (Vec::new(), 0);
    for row in readings {
        if row.status != "confirmed" {
            pending += 1;
            continue;
        }
        let Some(carrier) = row.carrier.filter(|carrier| !carrier.is_empty()) else { continue };
        let at = sites.iter().position(|site| site.id == row.site).unwrap_or_else(|| {
            sites.push(Site { id: row.site.clone(), name: row.name, carriers: Vec::new(), months: BTreeMap::new() });
            sites.len() - 1
        });
        let site = &mut sites[at];
        let sums = Figures { energy: amount(row.energy.as_deref())?, co2e: amount(row.co2e.as_deref())? };
        let taken = amount(row.amount.as_deref())?;
        let at = site.carriers.iter().position(|held| held.carrier == carrier).unwrap_or_else(|| {
            site.carriers.push(Carrier { carrier, amount: Num::ZERO, unit: row.unit, sums: Figures::NONE });
            site.carriers.len() - 1
        });
        let held = &mut site.carriers[at];
        held.amount = held.amount.plus(taken)?;
        held.sums.add(sums)?;
        if let Some(period) = row.period.filter(|period| !period.is_empty()) {
            let month = site.months.entry(period).or_insert(Num::ZERO);
            *month = month.plus(sums.energy)?;
        }
    }
    Ok((sites, pending))
}

pub async fn energy_balance(ctx: Ctx, user: Principal) -> Outcome {
    let year = ask::required(ask::whole(&ctx, "year", 1990, 2100)?)?;
    let readings: Vec<Reading> =
        sqlx::query_as(READINGS).bind(year).bind(user.is_admin()).bind(&user.id).fetch_all(&ctx.pool).await?;
    let (mut sites, pending) = sites_of(readings)?;
    sites.sort_by_cached_key(|site| site.name.to_lowercase());
    let mut total = Figures::NONE;
    let mut by_carrier: Vec<(String, Figures)> = Vec::new();
    let mut out = Vec::new();
    for mut site in sites {
        let rank = |held: &Carrier| CARRIERS.iter().position(|name| *name == held.carrier).unwrap_or(99);
        site.carriers.sort_by_key(rank);
        let mut own = Figures::NONE;
        for held in &site.carriers {
            own.add(held.sums)?;
        }
        for held in &site.carriers {
            let at = by_carrier.iter().position(|(name, _)| *name == held.carrier).unwrap_or_else(|| {
                by_carrier.push((held.carrier.clone(), Figures::NONE));
                by_carrier.len() - 1
            });
            by_carrier[at].1.add(held.sums)?;
        }
        total.add(own)?;
        out.push(SiteOut {
            site_id: Some(site.id).filter(|id| !id.is_empty()),
            site_name: site.name,
            energy_kwh: own.energy,
            co2e_kg: own.co2e,
            carriers: site
                .carriers
                .into_iter()
                .map(|held| CarrierOut {
                    carrier: held.carrier,
                    amount: held.amount,
                    unit: held.unit,
                    energy_kwh: held.sums.energy,
                    co2e_kg: held.sums.co2e,
                })
                .collect(),
            months: site.months,
        });
    }
    Reply::json(&Balance {
        year,
        pending_confirmation: pending,
        sites: out,
        by_carrier: ByCarrier(by_carrier),
        total: Total { energy_kwh: total.energy, co2e_kg: total.co2e },
    })
}
