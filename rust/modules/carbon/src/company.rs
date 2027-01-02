//! The energy of the company's confirmed activities, by site, carrier and month, and by branch.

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

// The branches.

const OF_BRANCHES: &str = "SELECT t.id, t.project_id::text AS project, t.scope, \
     coalesce(nullif(t.energy_kwh, 0), 0)::text AS energy, coalesce(nullif(t.co2e_kg, 0), 0)::text AS co2e \
     FROM oe_carbon_company_activity t WHERE t.reporting_year = $1 AND t.status = 'confirmed' \
     AND t.project_id IS NOT NULL AND ($2 OR t.created_by = $3) ORDER BY t.created_at, t.ctid";
/// `$1` the caller, `$2` whether an administrator: as `accessible_project_ids` decides.
const PROJECTS: &str = "SELECT j.id::text AS id, j.name, j.parent_project_id::text AS parent \
     FROM oe_projects_project j WHERE $2::bool OR j.owner_id = $1 \
     OR j.id IN (SELECT t.project_id FROM oe_teams_membership m JOIN oe_teams_team t ON t.id = m.team_id \
                 WHERE m.user_id = $1) ORDER BY j.ctid";
/// The latest inventory of each project dated in the year, with its lines of the stages A1 to A5.
const BOOKED: &str = "WITH latest AS ( \
     SELECT DISTINCT ON (project_id) project_id, id FROM oe_carbon_inventory \
     WHERE extract(year FROM as_of_date) = $1 ORDER BY project_id, created_at DESC, id) \
     SELECT l.project_id::text, l.id, coalesce(sum(nullif(e.carbon_kg, 0)), 0)::text, count(e.id) \
     FROM latest l LEFT JOIN oe_carbon_embodied_entry e ON e.inventory_id = l.id AND e.stage IN ('a1a3', 'a4', 'a5') \
     GROUP BY l.project_id, l.id";

#[derive(FromRow)]
struct Act {
    id: String,
    project: String,
    scope: i32,
    energy: String,
    co2e: String,
}

#[derive(FromRow)]
struct Place {
    id: String,
    name: String,
    parent: Option<String>,
}

struct Used {
    kwh: Num,
    direct: Num,
    bought: Num,
    ids: Vec<String>,
}

fn used(acts: &[Act], project: &str) -> Result<Used, Stop> {
    let mut out = Used { kwh: Num::ZERO, direct: Num::ZERO, bought: Num::ZERO, ids: Vec::new() };
    for act in acts.iter().filter(|act| act.project == project) {
        out.kwh = out.kwh.plus(amount(Some(&act.energy))?)?;
        match act.scope {
            1 => out.direct = out.direct.plus(amount(Some(&act.co2e))?)?,
            2 => out.bought = out.bought.plus(amount(Some(&act.co2e))?)?,
            _ => {}
        }
        out.ids.push(act.id.clone());
    }
    Ok(out)
}

#[derive(Serialize)]
struct Child {
    id: String,
    name: String,
    inventory_id: Option<String>,
    entries: i64,
    activity_ids: Vec<String>,
    embodied_co2e_kg: Num,
    site_energy_kwh: Num,
    site_energy_co2e_kg: Num,
    co2e_kg: Num,
}

#[derive(Serialize)]
struct Own {
    energy_kwh: Num,
    scope1_co2e_kg: Num,
    scope2_co2e_kg: Num,
    co2e_kg: Num,
    activity_ids: Vec<String>,
}

#[derive(Serialize)]
struct Branch {
    id: String,
    name: String,
    own: Own,
    projects: Vec<Child>,
    projects_co2e_kg: Num,
    energy_kwh: Num,
    co2e_kg: Num,
}

#[derive(Serialize)]
struct Group {
    own_co2e_kg: Num,
    projects_co2e_kg: Num,
    co2e_kg: Num,
    energy_kwh: Num,
}

#[derive(Serialize)]
struct Branches {
    year: i64,
    embodied_basis: &'static str,
    branches: Vec<Branch>,
    total: Group,
}

pub async fn branch_report(ctx: Ctx, user: Principal) -> Outcome {
    let year = ask::required(ask::whole(&ctx, "year", 1990, 2100)?)?;
    let admin = user.is_admin();
    let acts: Vec<Act> = sqlx::query_as(OF_BRANCHES).bind(year).bind(admin).bind(&user.id).fetch_all(&ctx.pool).await?;
    let sites: Vec<Place> = sqlx::query_as(PROJECTS).bind(&user.id).bind(admin).fetch_all(&ctx.pool).await?;
    let booked: Vec<(String, String, String, i64)> = sqlx::query_as(BOOKED).bind(year).fetch_all(&ctx.pool).await?;
    let seen = |id: &str| sites.iter().any(|site| site.id == id);
    let mut heads: Vec<&Place> = sites
        .iter()
        .filter(|site| {
            !site.parent.as_deref().is_some_and(seen)
                && (acts.iter().any(|act| act.project == site.id)
                    || sites.iter().any(|child| child.parent.as_deref() == Some(site.id.as_str())))
        })
        .collect();
    heads.sort_by_cached_key(|site| site.name.to_lowercase());
    let mut total =
        Group { own_co2e_kg: Num::ZERO, projects_co2e_kg: Num::ZERO, co2e_kg: Num::ZERO, energy_kwh: Num::ZERO };
    let mut branches = Vec::new();
    for head in heads {
        let own = used(&acts, &head.id)?;
        let mut children: Vec<&Place> =
            sites.iter().filter(|child| child.parent.as_deref() == Some(head.id.as_str())).collect();
        children.sort_by_cached_key(|site| site.name.to_lowercase());
        let (mut projects, mut carbon, mut kwh) = (Vec::new(), Num::ZERO, Num::ZERO);
        for child in children {
            let inventory = booked.iter().find(|row| row.0 == child.id);
            let embodied = amount(Some(inventory.map_or("0", |row| row.2.as_str())))?;
            let site = used(&acts, &child.id)?;
            let energy = site.direct.plus(site.bought)?;
            let both = embodied.plus(energy)?;
            carbon = carbon.plus(both)?;
            kwh = kwh.plus(site.kwh)?;
            projects.push(Child {
                id: child.id.clone(),
                name: child.name.clone(),
                inventory_id: inventory.map(|row| row.1.clone()),
                entries: inventory.map_or(0, |row| row.3),
                activity_ids: site.ids,
                embodied_co2e_kg: embodied,
                site_energy_kwh: site.kwh,
                site_energy_co2e_kg: energy,
                co2e_kg: both,
            });
        }
        let direct = own.direct.plus(own.bought)?;
        let energy = own.kwh.plus(kwh)?;
        let both = direct.plus(carbon)?;
        total.own_co2e_kg = total.own_co2e_kg.plus(direct)?;
        total.projects_co2e_kg = total.projects_co2e_kg.plus(carbon)?;
        total.co2e_kg = total.co2e_kg.plus(both)?;
        total.energy_kwh = total.energy_kwh.plus(energy)?;
        branches.push(Branch {
            id: head.id.clone(),
            name: head.name.clone(),
            own: Own {
                energy_kwh: own.kwh,
                scope1_co2e_kg: own.direct,
                scope2_co2e_kg: own.bought,
                co2e_kg: direct,
                activity_ids: own.ids,
            },
            projects,
            projects_co2e_kg: carbon,
            energy_kwh: energy,
            co2e_kg: both,
        });
    }
    Reply::json(&Branches { year, embodied_basis: "A1-A5", branches, total })
}
