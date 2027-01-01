//! What runs out, what is late and which retention may be paid, as in `register.py`.

use std::collections::{BTreeMap, HashMap};

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop, ask,
    stored::{Id, failed},
    text::py_strip,
};
use serde::{Serialize, Serializer, ser::SerializeMap};
use sqlx::FromRow;
use time::{Date, Duration, OffsetDateTime};

pub const STATUSES: [&str; 5] = ["in_dlp", "expiring", "expired", "closed", "on_hold"];
pub const TYPES: [&str; 5] = ["workmanship", "manufacturer", "latent_defect", "extended", "other"];
const UNASSIGNED: &str = "unassigned";

#[derive(FromRow)]
struct Entry {
    id: Id,
    reference: String,
    title: String,
    status: String,
    subcontractor_name: Option<String>,
    work_package: Option<String>,
    warranty_type: Option<String>,
    dlp_end: Option<Date>,
    dlp_end_date: Option<String>,
    warranty_end_date: Option<String>,
    open: i64,
    overdue: i64,
}

impl Entry {
    fn live_until(&self) -> Option<Date> {
        self.dlp_end.filter(|_| self.status != "closed")
    }

    /// The last day is enough here, while an entry expires only on the day after it.
    fn ready(&self, today: Date) -> bool {
        self.open == 0 && self.dlp_end.is_some_and(|end| end <= today)
    }

    fn named(&self, today: Date) -> Named<'_> {
        Named {
            warranty_id: &self.id,
            reference: &self.reference,
            title: &self.title,
            status: &self.status,
            subcontractor_name: self.subcontractor_name.as_deref(),
            work_package: self.work_package.as_deref(),
            warranty_type: self.warranty_type.as_deref(),
            dlp_end_date: self.dlp_end_date.as_deref(),
            warranty_end_date: self.warranty_end_date.as_deref(),
            open_defect_count: self.open,
            retention_release_ready: self.ready(today),
        }
    }

    fn subcontractor(&self) -> &str {
        match self.subcontractor_name.as_deref().map(py_strip) {
            None | Some("") => UNASSIGNED,
            Some(name) => name,
        }
    }
}

#[derive(Serialize)]
struct Named<'a> {
    warranty_id: &'a Id,
    reference: &'a str,
    title: &'a str,
    status: &'a str,
    subcontractor_name: Option<&'a str>,
    work_package: Option<&'a str>,
    warranty_type: Option<&'a str>,
    dlp_end_date: Option<&'a str>,
    warranty_end_date: Option<&'a str>,
    open_defect_count: i64,
    retention_release_ready: bool,
}

#[derive(FromRow)]
struct Late {
    warranty_id: Id,
    severity: Option<String>,
    status: String,
    due_date: String,
}

#[derive(Serialize)]
struct Overdue<'a> {
    warranty_id: &'a Id,
    warranty_reference: &'a str,
    title: &'a str,
    severity: Option<&'a str>,
    status: &'a str,
    due_date: &'a str,
}

/// Counts in the order the words came up.
struct Counts<'a>(Vec<(&'a str, i64)>);

impl<'a> Counts<'a> {
    fn of(known: &[&'a str], words: impl Iterator<Item = &'a str>) -> Self {
        let mut counts: Vec<(&str, i64)> = known.iter().map(|word| (*word, 0)).collect();
        for word in words {
            match counts.iter_mut().find(|(known, _)| *known == word) {
                Some((_, count)) => *count += 1,
                None => counts.push((word, 1)),
            }
        }
        Self(counts)
    }
}

impl Serialize for Counts<'_> {
    fn serialize<S: Serializer>(&self, to: S) -> Result<S::Ok, S::Error> {
        let mut map = to.serialize_map(Some(self.0.len()))?;
        for (word, count) in &self.0 {
            map.serialize_entry(word, count)?;
        }
        map.end()
    }
}

#[derive(Default)]
struct Tally {
    total: i64,
    unhealthy: i64,
    open: i64,
    overdue: i64,
}

impl Tally {
    fn add(&mut self, entry: &Entry) {
        self.total += 1;
        self.unhealthy += i64::from(entry.open > 0);
        self.open += entry.open;
        self.overdue += entry.overdue;
    }

    /// The healthy share in percent with two places, a half rounded up.
    fn health(&self) -> Option<String> {
        if self.total == 0 {
            return None;
        }
        let hundredths = ((self.total - self.unhealthy) * 20_000 + self.total) / (2 * self.total);
        Some(format!("{}.{:02}", hundredths / 100, hundredths % 100))
    }
}

#[derive(Serialize)]
struct Health<'a> {
    subcontractor: &'a str,
    total: i64,
    open_defects: i64,
    overdue_defects: i64,
    health_score: Option<String>,
}

#[derive(Serialize)]
struct Register<'a> {
    project_id: &'a str,
    as_of: String,
    horizon_days: i64,
    total: usize,
    per_status: Counts<'a>,
    per_warranty_type: Counts<'a>,
    total_open_defects: i64,
    overall_health_score: Option<String>,
    is_clean: bool,
    expiring: Vec<Named<'a>>,
    expired: Vec<Named<'a>>,
    overdue_defects: Vec<Overdue<'a>>,
    retention_release_ready: Vec<Named<'a>>,
    subcontractors: Vec<Health<'a>>,
}

#[derive(Serialize)]
struct Readiness<'a> {
    project_id: &'a str,
    as_of: String,
    total: usize,
    ready_count: usize,
    ready: Vec<Named<'a>>,
}

async fn entries(ctx: &Ctx, today: Date) -> Result<Vec<Entry>, Stop> {
    sqlx::query_as(
        "SELECT t.id, t.reference, t.title, t.status, t.subcontractor_name, t.work_package, t.warranty_type, \
                t.dlp_end_date AS dlp_end, t.dlp_end_date::text AS dlp_end_date, \
                t.warranty_end_date::text AS warranty_end_date, \
                coalesce(d.open, 0) AS open, coalesce(d.overdue, 0) AS overdue \
           FROM oe_dlp_warranty t \
           LEFT JOIN (SELECT d.warranty_id, count(*) AS open, count(*) FILTER (WHERE d.due_date < $2) AS overdue \
                        FROM oe_dlp_defect d JOIN oe_dlp_warranty w ON w.id = d.warranty_id \
                       WHERE w.project_id = $1 AND d.status IN ('open', 'rectifying') \
                       GROUP BY d.warranty_id) d ON d.warranty_id = t.id \
          WHERE t.project_id = $1 ORDER BY t.sort_order, t.created_at",
    )
    .bind(ctx.project()?)
    .bind(today)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)
}

pub fn horizon(ctx: &Ctx) -> Result<i64, Stop> {
    Ok(ask::whole(ctx, "horizon_days", 0, 3650)?.unwrap_or(30))
}

fn as_of(ctx: &Ctx) -> Result<Date, Stop> {
    Ok(ask::day(ctx, "as_of")?.unwrap_or_else(|| OffsetDateTime::now_utc().date()))
}

pub async fn register(ctx: Ctx, _: Principal) -> Outcome {
    let (days, today) = (horizon(&ctx)?, as_of(&ctx)?);
    let last = today.checked_add(Duration::days(days)).ok_or(Stop::Forward("a day after the year 9999"))?;
    let entries = entries(&ctx, today).await?;
    let mut late: HashMap<String, Vec<Late>> = HashMap::new();
    if entries.iter().any(|entry| entry.overdue > 0) {
        // Python names no order here and gets the rows as they lie in the table.
        let rows: Vec<Late> = sqlx::query_as(
            "SELECT d.warranty_id, d.severity, d.status, d.due_date::text AS due_date \
               FROM oe_dlp_defect d JOIN oe_dlp_warranty w ON w.id = d.warranty_id \
              WHERE w.project_id = $1 AND d.status IN ('open', 'rectifying') AND d.due_date < $2 \
              ORDER BY d.ctid",
        )
        .bind(ctx.project()?)
        .bind(today)
        .fetch_all(&ctx.pool)
        .await
        .map_err(failed)?;
        for row in rows {
            late.entry(row.warranty_id.0.clone()).or_default().push(row);
        }
    }

    let mut all = Tally::default();
    let mut parties: BTreeMap<&str, Tally> = BTreeMap::new();
    for entry in &entries {
        all.add(entry);
        parties.entry(entry.subcontractor()).or_default().add(entry);
    }
    let nobody = parties.remove_entry(UNASSIGNED);
    let listed = |keep: &dyn Fn(&Entry) -> bool| -> Vec<Named<'_>> {
        entries.iter().filter(|entry| keep(entry)).map(|entry| entry.named(today)).collect()
    };
    let expired = listed(&|entry| entry.live_until().is_some_and(|end| end < today));
    let kinds: Vec<&str> = TYPES.into_iter().chain([UNASSIGNED]).collect();
    Reply::json(&Register {
        project_id: ctx.project()?,
        as_of: today.to_string(),
        horizon_days: days,
        total: entries.len(),
        per_status: Counts::of(&STATUSES, entries.iter().map(|entry| entry.status.as_str())),
        per_warranty_type: Counts::of(
            &kinds,
            entries.iter().map(|entry| entry.warranty_type.as_deref().unwrap_or(UNASSIGNED)),
        ),
        total_open_defects: all.open,
        overall_health_score: all.health(),
        is_clean: all.open == 0 && expired.is_empty(),
        expiring: listed(&|entry| entry.live_until().is_some_and(|end| (today..=last).contains(&end))),
        expired,
        overdue_defects: entries
            .iter()
            .filter_map(|entry| Some((entry, late.get(&entry.id.0)?)))
            .flat_map(|(entry, rows)| {
                rows.iter().map(move |row| Overdue {
                    warranty_id: &entry.id,
                    warranty_reference: &entry.reference,
                    title: &entry.title,
                    severity: row.severity.as_deref(),
                    status: &row.status,
                    due_date: &row.due_date,
                })
            })
            .collect(),
        retention_release_ready: listed(&|entry| entry.ready(today)),
        subcontractors: parties
            .into_iter()
            .chain(nobody)
            .map(|(subcontractor, tally)| Health {
                subcontractor,
                total: tally.total,
                open_defects: tally.open,
                overdue_defects: tally.overdue,
                health_score: tally.health(),
            })
            .collect(),
    })
}

pub async fn readiness(ctx: Ctx, _: Principal) -> Outcome {
    let today = as_of(&ctx)?;
    let entries = entries(&ctx, today).await?;
    let ready: Vec<Named<'_>> =
        entries.iter().filter(|entry| entry.ready(today)).map(|entry| entry.named(today)).collect();
    Reply::json(&Readiness {
        project_id: ctx.project()?,
        as_of: today.to_string(),
        total: entries.len(),
        ready_count: ready.len(),
        ready,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn health_rounds_a_half_up() {
        let health = |total, unhealthy| Tally { total, unhealthy, ..Tally::default() }.health();
        assert_eq!(health(0, 0), None);
        assert_eq!(health(3, 1).as_deref(), Some("66.67"));
        assert_eq!(health(7, 7).as_deref(), Some("0.00"));
        assert_eq!(health(32, 31).as_deref(), Some("3.13"));
        assert_eq!(health(5, 0).as_deref(), Some("100.00"));
    }
}
