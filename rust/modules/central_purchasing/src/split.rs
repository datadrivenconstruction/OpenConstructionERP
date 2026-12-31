//! The award split, `split.py` of the module. Lines and projects are named by their place.

use std::cmp::Ordering;

use oe_core::{Stop, num::Num};

pub struct SplitLine<'a> {
    pub quantity: Num,
    pub rate: Option<Num>,
    /// One per project, in the order of the projects.
    pub shares: &'a [Option<Num>],
}

pub struct Cell {
    pub line: usize,
    pub project: usize,
    pub gross: Num,
    pub net: Num,
}

#[derive(Clone, Copy)]
pub struct Part {
    pub gross: Num,
    pub net: Num,
}

pub struct Split {
    pub cells: Vec<Cell>,
    pub projects: Vec<Part>,
    pub gross: Num,
    pub net: Num,
    pub target: Num,
    pub reconciles: bool,
}

fn sum(values: impl IntoIterator<Item = Num>) -> Result<Num, Stop> {
    values.into_iter().try_fold(Num::ZERO, Num::plus)
}

/// The first of the largest values.
fn largest(values: &[Num]) -> Result<Option<usize>, Stop> {
    let mut best: Option<usize> = None;
    for (at, value) in values.iter().enumerate() {
        let larger = match best {
            None => true,
            Some(best) => value.compare(values[best])? == Ordering::Greater,
        };
        if larger {
            best = Some(at);
        }
    }
    Ok(best)
}

/// Round each part and give what is left over to the largest one.
fn spread(total: Num, parts: &[Num], factor: Num) -> Result<Vec<Num>, Stop> {
    let mut out = parts.iter().map(|part| part.times(factor)?.round(2)).collect::<Result<Vec<_>, _>>()?;
    let left = total.minus(sum(out.iter().copied())?)?;
    if let Some(at) = largest(parts)?
        && !left.is_zero()
    {
        out[at] = out[at].plus(left)?;
    }
    Ok(out)
}

pub fn split_award(
    lines: &[SplitLine<'_>],
    projects: usize,
    discount_pct: Option<Num>,
    lump_sum: Option<Num>,
) -> Result<Split, Stop> {
    let mut cells = Vec::new();
    for (at, line) in lines.iter().enumerate() {
        let Some(rate) = line.rate else { continue };
        for (project, share) in line.shares.iter().enumerate().take(projects) {
            let Some(quantity) = share else { continue };
            let gross = quantity.times(rate)?.round(2)?;
            cells.push(Cell { line: at, project, gross, net: Num::ZERO });
        }
    }
    let gross_of = |project| sum(cells.iter().filter(|cell| cell.project == project).map(|cell| cell.gross));
    let mut parts = (0..projects)
        .map(|project| Ok(Part { gross: gross_of(project)?, net: Num::ZERO }))
        .collect::<Result<Vec<_>, Stop>>()?;
    let gross = sum(parts.iter().map(|part| part.gross))?;
    let target;
    if let Some(lump) = lump_sum {
        target = lump.round(2)?;
        if !gross.is_zero() {
            let factor = target.over(gross)?;
            let mut running = Num::ZERO;
            let count = cells.len();
            for (at, cell) in cells.iter_mut().enumerate() {
                if at + 1 == count {
                    cell.net = target.minus(running)?;
                } else {
                    cell.net = cell.gross.times(factor)?.round(2)?;
                    running = running.plus(cell.net)?;
                }
            }
        }
        for (project, part) in parts.iter_mut().enumerate() {
            part.net = sum(cells.iter().filter(|cell| cell.project == project).map(|cell| cell.net))?;
        }
    } else {
        let discount = discount_pct.filter(|pct| !pct.is_zero()).unwrap_or(Num::ZERO);
        let keep = Num::ONE.minus(discount.over(Num::HUNDRED)?)?;
        target = gross.times(keep)?.round(2)?;
        let mut nets = parts.iter().map(|part| part.gross.times(keep)?.round(2)).collect::<Result<Vec<_>, _>>()?;
        let left = target.minus(sum(nets.iter().copied())?)?;
        if let Some(at) = largest(&nets)?
            && !left.is_zero()
        {
            nets[at] = nets[at].plus(left)?;
        }
        for (project, part) in parts.iter_mut().enumerate() {
            part.net = nets[project];
            let own: Vec<usize> = (0..cells.len()).filter(|at| cells[*at].project == project).collect();
            let grosses: Vec<Num> = own.iter().map(|at| cells[*at].gross).collect();
            for (at, net) in own.iter().zip(spread(part.net, &grosses, keep)?) {
                cells[*at].net = net;
            }
        }
    }
    let net = sum(parts.iter().map(|part| part.net))?;
    let reconciles = net.compare(target)? == Ordering::Equal;
    Ok(Split { cells, projects: parts, gross, net, target, reconciles })
}

/// Whether a net is over its budget, and by how much.
pub fn budget_check(net: Num, budget: Option<Num>, tolerance_pct: Num) -> Result<(bool, Num), Stop> {
    let Some(budget) = budget.filter(|budget| budget.is_positive()) else { return Ok((false, Num::ZERO)) };
    let limit = budget.times(Num::ONE.plus(tolerance_pct.over(Num::HUNDRED)?)?)?;
    Ok((net.compare(limit)? == Ordering::Greater, net.minus(budget)?))
}
