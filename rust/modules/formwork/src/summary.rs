//! The computed answers: use of a system, the pour cycle and the project totals.

use std::cmp::Ordering;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Stop,
    num::Num,
    stored::{Id, failed},
};
use serde::Serialize;

pub(crate) fn number(text: &str) -> Result<Num, Stop> {
    Num::read(text)?.ok_or(Stop::Forward("an amount that is no number"))
}

/// `_q`: two places, half away from zero.
fn cents(value: Num) -> Result<Num, Stop> {
    value.round(2)
}

#[derive(Serialize)]
struct Usage {
    system_id: Id,
    assignment_count: i64,
    project_count: i64,
    total_area_m2: Num,
    total_cost: Num,
}

pub async fn usage(ctx: Ctx, _: Principal) -> Outcome {
    let row: Option<(Id, i64, i64, String, String)> = sqlx::query_as(
        "SELECT s.id, count(a.id), count(DISTINCT a.project_id), COALESCE(sum(a.area_m2), 0)::text, \
         COALESCE(sum(a.computed_total), 0)::text FROM oe_formwork_system s \
         LEFT JOIN oe_formwork_assignment a ON a.formwork_system_id = s.id WHERE s.id::text = $1 GROUP BY s.id",
    )
    .bind(ctx.id("system_id")?)
    .fetch_optional(&ctx.pool)
    .await
    .map_err(failed)?;
    let (system_id, assignment_count, project_count, area, cost) =
        row.ok_or(Stop::Forward("no such system, which Python says"))?;
    Reply::json(&Usage {
        system_id,
        assignment_count,
        project_count,
        total_area_m2: cents(number(&area)?)?,
        total_cost: cents(number(&cost)?)?,
    })
}

#[derive(Serialize)]
pub(crate) struct Conflict {
    pub(crate) from_pour_no: i32,
    pub(crate) to_pour_no: i32,
    pub(crate) gap_days: i32,
    required_days: i32,
}

#[derive(Serialize)]
struct Cycle {
    assignment_id: Id,
    pour_count: usize,
    total_pour_area_m2: Num,
    peak_pour_area_m2: Num,
    reuse_ratio: Num,
    derived_reuse_count: i64,
    current_reuse_count: i32,
    current_area_m2: Num,
    reuses_max: i32,
    strip_time_days: i32,
    min_gap_days: Option<i32>,
    conflicts: Vec<Conflict>,
    dated_pour_count: usize,
    in_sync: bool,
}

/// What the pours of an assignment say about its panels, `derive_cycle`.
pub(crate) struct Turn {
    /// The number, the day and the area of each pour.
    pub(crate) lines: Vec<(i32, Option<i32>, String)>,
    total: Num,
    peak: Num,
    ratio: Num,
    pub(crate) derived: i64,
    min_gap_days: Option<i32>,
    pub(crate) conflicts: Vec<Conflict>,
    pub(crate) dated: usize,
}

pub(crate) async fn turn(ctx: &Ctx, id: &str, strip_time_days: i32) -> Result<Turn, Stop> {
    // The day is counted from a fixed one, which is all a gap needs.
    let lines: Vec<(i32, Option<i32>, String)> = sqlx::query_as(
        "SELECT pour_no, pour_date - DATE '2000-01-01', area_m2::text FROM oe_formwork_schedule_line \
         WHERE assignment_id::text = $1 ORDER BY pour_no, id::text COLLATE \"C\"",
    )
    .bind(id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;

    let mut total = number("0")?;
    let mut peak: Option<Num> = None;
    for (_, _, line) in &lines {
        let line = number(line)?;
        total = total.plus(line)?;
        if match peak {
            Some(peak) => line.compare(peak)? == Ordering::Greater,
            None => true,
        } {
            peak = Some(line);
        }
    }
    let peak = peak.map_or_else(|| number("0"), Ok)?;
    let (ratio, derived) = if peak.is_positive() {
        let ratio = total.over(peak)?;
        let whole = ratio.to_string();
        let whole = whole.split('.').next().unwrap_or_default();
        let whole: i64 = whole.parse().map_err(|_| Stop::Forward("a reuse ratio beyond counting"))?;
        (ratio, whole.max(1))
    } else {
        (number("0")?, 0)
    };

    let dated: Vec<(i32, i32)> = lines.iter().filter_map(|(no, day, _)| day.map(|day| (*no, day))).collect();
    let mut conflicts = Vec::new();
    let mut min_gap_days: Option<i32> = None;
    for pair in dated.windows(2) {
        let gap = pair[1].1 - pair[0].1;
        min_gap_days = Some(min_gap_days.map_or(gap, |least| least.min(gap)));
        if gap < strip_time_days {
            conflicts.push(Conflict {
                from_pour_no: pair[0].0,
                to_pour_no: pair[1].0,
                gap_days: gap,
                required_days: strip_time_days,
            });
        }
    }
    Ok(Turn { total, peak, ratio, derived, min_gap_days, conflicts, dated: dated.len(), lines })
}

pub async fn cycle(ctx: Ctx, user: Principal) -> Outcome {
    let id = crate::records::open(&ctx, &user).await?;
    let (assignment_id, reuse_count, area, reuses_max, strip_time_days): (Id, i32, String, i32, i32) = sqlx::query_as(
        "SELECT a.id, a.reuse_count, a.area_m2::text, s.reuses_max, s.strip_time_days \
             FROM oe_formwork_assignment a JOIN oe_formwork_system s ON s.id = a.formwork_system_id \
             WHERE a.id::text = $1",
    )
    .bind(id)
    .fetch_one(&ctx.pool)
    .await
    .map_err(failed)?;
    let turned = turn(&ctx, id, strip_time_days).await?;
    let area = number(&area)?;
    let total = cents(turned.total)?;
    let in_sync = !turned.lines.is_empty()
        && turned.derived > 0
        && i64::from(reuse_count) == turned.derived
        && area.compare(total)? == Ordering::Equal;
    Reply::json(&Cycle {
        assignment_id,
        pour_count: turned.lines.len(),
        total_pour_area_m2: total,
        peak_pour_area_m2: cents(turned.peak)?,
        reuse_ratio: cents(turned.ratio)?,
        derived_reuse_count: turned.derived,
        current_reuse_count: reuse_count,
        current_area_m2: cents(area)?,
        reuses_max,
        strip_time_days,
        min_gap_days: turned.min_gap_days,
        conflicts: turned.conflicts,
        dated_pour_count: turned.dated,
        in_sync,
    })
}

#[derive(sqlx::FromRow)]
struct Priced {
    system_id: String,
    system_type: String,
    currency: String,
    unit_rate: String,
    erect_strike_rate: String,
    area_m2: String,
    waste_pct: String,
    computed_total: String,
    material_unit_cost: String,
    labour_unit_cost: String,
    unlinked: bool,
}

/// What the area costs when every pour needs new panels: `compute_cost` with one use.
fn single_use(row: &Priced, area: Num) -> Result<Num, Stop> {
    let factor = number("1")?.plus(number(&row.waste_pct)?.over(number("100")?)?)?;
    let material = cents(number(&row.unit_rate)?.times(factor)?)?;
    let labour = cents(number(&row.erect_strike_rate)?)?;
    let unit = cents(material.plus(labour)?)?;
    cents(area.times(unit)?)
}

struct Kind<'a> {
    system_type: &'a str,
    count: usize,
    area: Num,
    total: Num,
}

#[derive(Serialize)]
struct Share<'a> {
    system_type: &'a str,
    assignment_count: usize,
    area_m2: Num,
    total: Num,
    share_pct: Num,
}

#[derive(Serialize)]
struct Summary<'a> {
    project_id: &'a str,
    assignment_count: usize,
    system_count: usize,
    total_area_m2: Num,
    total_cost: Num,
    material_cost: Num,
    labour_cost: Num,
    average_unit_cost: Num,
    single_use_total: Num,
    amortisation_saving: Num,
    amortisation_saving_pct: Num,
    unlinked_to_boq: usize,
    currency: &'a str,
    currency_mixed: bool,
    by_system_type: Vec<Share<'a>>,
}

pub async fn project(ctx: Ctx, _: Principal) -> Outcome {
    let project_id = ctx.project()?;
    let rows: Vec<Priced> = sqlx::query_as(
        "SELECT s.id::text AS system_id, s.system_type, s.currency, s.unit_rate::text AS unit_rate, \
         s.erect_strike_rate::text AS erect_strike_rate, a.area_m2::text AS area_m2, a.waste_pct::text AS waste_pct, \
         a.computed_total::text AS computed_total, a.material_unit_cost::text AS material_unit_cost, \
         a.labour_unit_cost::text AS labour_unit_cost, a.boq_position_id IS NULL AS unlinked \
         FROM oe_formwork_assignment a JOIN oe_formwork_system s ON s.id = a.formwork_system_id \
         WHERE a.project_id::text = $1 ORDER BY a.created_at",
    )
    .bind(project_id)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;

    let zero = number("0")?;
    let hundred = number("100")?;
    let (mut cost, mut material, mut labour, mut area_sum, mut fresh) = (zero, zero, zero, zero, zero);
    let mut unlinked = 0;
    let mut systems: Vec<&str> = Vec::new();
    let mut currencies: Vec<String> = Vec::new();
    let mut kinds: Vec<Kind> = Vec::new();
    for row in &rows {
        let area = number(&row.area_m2)?;
        let total = number(&row.computed_total)?;
        area_sum = area_sum.plus(area)?;
        cost = cost.plus(total)?;
        material = material.plus(cents(area.times(number(&row.material_unit_cost)?)?)?)?;
        labour = labour.plus(cents(area.times(number(&row.labour_unit_cost)?)?)?)?;
        if !systems.contains(&row.system_id.as_str()) {
            systems.push(&row.system_id);
        }
        unlinked += usize::from(row.unlinked);
        if !row.currency.is_empty() {
            if !row.currency.is_ascii() {
                return Err(Stop::Forward("a currency code outside ASCII"));
            }
            let code = row.currency.trim().to_ascii_uppercase();
            if !currencies.contains(&code) {
                currencies.push(code);
            }
        }
        fresh = fresh.plus(single_use(row, area)?)?;
        if let Some(kind) = kinds.iter_mut().find(|kind| kind.system_type == row.system_type) {
            kind.count += 1;
            kind.area = kind.area.plus(area)?;
            kind.total = kind.total.plus(total)?;
        } else {
            kinds.push(Kind { system_type: &row.system_type, count: 1, area, total });
        }
    }

    let saving = fresh.minus(cost)?;
    let saving_pct = if fresh.is_positive() { saving.over(fresh)?.times(hundred)? } else { zero };
    let average = if area_sum.is_positive() { cost.over(area_sum)? } else { zero };
    // Stable, as Python's sort is: equal totals keep the order of first appearance.
    kinds.sort_by(|a, b| b.total.compare(a.total).unwrap_or(Ordering::Equal));
    let mut shares = Vec::with_capacity(kinds.len());
    for kind in kinds {
        shares.push(Share {
            system_type: kind.system_type,
            assignment_count: kind.count,
            area_m2: cents(kind.area)?,
            total: cents(kind.total)?,
            share_pct: if cost.is_positive() { cents(kind.total.over(cost)?.times(hundred)?)? } else { zero },
        });
    }
    Reply::json(&Summary {
        project_id,
        assignment_count: rows.len(),
        system_count: systems.len(),
        total_area_m2: cents(area_sum)?,
        total_cost: cents(cost)?,
        material_cost: cents(material)?,
        labour_cost: cents(labour)?,
        average_unit_cost: cents(average)?,
        single_use_total: cents(fresh)?,
        amortisation_saving: cents(saving)?,
        amortisation_saving_pct: cents(saving_pct)?,
        unlinked_to_boq: unlinked,
        currency: match currencies.as_slice() {
            [only] => only,
            _ => "",
        },
        currency_mixed: currencies.len() > 1,
        by_system_type: shares,
    })
}
