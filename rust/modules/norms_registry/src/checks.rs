//! The `norms_registry` rules over what a project declares applicable and what its records cite.

use std::collections::HashMap;

use oe_core::{Ctx, Fail, Found as Broken, Outcome, Principal, Reply, RuleSet, Severity, stored::failed};
use serde::Serialize;
use sqlx::FromRow;

use crate::{Found, citation, find::found_all};

#[derive(FromRow)]
struct Norm {
    id: String,
    code: String,
    edition: String,
    status: String,
    verification: String,
    effective_from: Option<String>,
    effective_to: Option<String>,
    /// The code and the edition of what replaces it.
    next_code: Option<String>,
    next_edition: Option<String>,
}

struct Cited {
    citation: String,
    record: String,
    /// Its norm, among those of the project.
    norm: usize,
}

struct Norms {
    /// A project that is over may keep to what was current then.
    active: bool,
    selected: Vec<Norm>,
    cited: Vec<Norm>,
    links: Vec<Cited>,
}

/// The code with the edition, if the code does not name it already.
fn label(code: &str, edition: &str) -> String {
    if edition.is_empty() || code.contains(edition) { code.to_owned() } else { format!("{code}:{edition}") }
}

impl Norm {
    fn label(&self) -> String {
        label(&self.code, &self.edition)
    }

    fn is_over(&self) -> bool {
        matches!(self.status.as_str(), "superseded" | "withdrawn")
    }

    fn successor(&self) -> String {
        let next =
            label(self.next_code.as_deref().unwrap_or_default(), self.next_edition.as_deref().unwrap_or_default());
        if next.is_empty() { "-".to_owned() } else { next }
    }
}

const RULES: RuleSet<Norms> = RuleSet {
    name: "norms_registry",
    checks: &[
        ("norms_registry.superseded_selected", superseded_selected),
        ("norms_registry.superseded_reference", superseded_reference),
        ("norms_registry.unverified_reference", unverified_reference),
        ("norms_registry.effective_dates", effective_dates),
    ],
};

fn superseded_selected(norms: &Norms) -> Broken {
    let over = norms.selected.iter().filter(|norm| norms.active && norm.is_over());
    let told = |norm: &Norm| {
        let fail = Fail::new("", &norm.label()).with("document", norm.label());
        fail.with("status", &norm.status).with("successor", norm.successor())
    };
    Ok(over.map(told).collect())
}

fn superseded_reference(norms: &Norms) -> Broken {
    let links = norms.links.iter().map(|link| (link, &norms.cited[link.norm]));
    let told = |(link, norm): (&Cited, &Norm)| {
        let fail = Fail::new("", &link.citation).with("citation", &link.citation).with("status", &norm.status);
        fail.with("record", &link.record).with("successor", norm.successor())
    };
    Ok(links.filter(|(_, norm)| norms.active && norm.is_over()).map(told).collect())
}

fn unverified_reference(norms: &Norms) -> Broken {
    let unverified = norms.links.iter().filter(|link| norms.cited[link.norm].verification == "to_verify");
    Ok(unverified.map(|link| Fail::new("", &link.citation).with("citation", &link.citation)).collect())
}

fn effective_dates(norms: &Norms) -> Broken {
    let mut broken = Vec::new();
    for norm in norms.selected.iter().chain(&norms.cited) {
        if let (Some(start), Some(end)) = (&norm.effective_from, &norm.effective_to)
            && end < start
        {
            let fail = Fail::new("", &norm.label()).with("document", norm.label());
            broken.push(fail.with("start", start).with("end", end));
        }
    }
    Ok(broken)
}

#[derive(Serialize)]
struct Told {
    rule_id: String,
    severity: Severity,
    message: String,
    suggestion: Option<String>,
    element_ref: String,
}

#[derive(Serialize)]
struct Report<'a> {
    project_id: &'a str,
    status: &'static str,
    findings: Vec<Told>,
}

const NORMS: &str = "SELECT d.id, d.code, d.edition, d.status, d.verification, d.effective_from::text, \
     d.effective_to::text, n.code AS next_code, n.edition AS next_edition FROM oe_norms_registry_document d \
     LEFT JOIN oe_norms_registry_document n ON n.id = d.superseded_by_id WHERE d.id = ANY($1)";

async fn norms(ctx: &Ctx, ids: Vec<String>) -> Result<Vec<Norm>, sqlx::Error> {
    sqlx::query_as(NORMS).bind(ids).fetch_all(&ctx.pool).await
}

pub async fn validate(ctx: Ctx, _user: Principal) -> Outcome {
    let project = ctx.project()?;
    let status: Option<String> = sqlx::query_scalar("SELECT status FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_one(&ctx.pool)
        .await
        .map_err(failed)?;
    let status = status.unwrap_or_default().to_lowercase();
    let selected: Vec<String> = sqlx::query_scalar(
        "SELECT document_id FROM oe_norms_registry_project_selection \
         WHERE project_id = $1 AND kind = 'document' AND mode = 'include' AND document_id IS NOT NULL",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let links: Vec<(String, String)> = sqlx::query_as(
        "SELECT l.clause_id, l.target_kind FROM oe_norms_registry_clause_link l \
         JOIN oe_norms_registry_clause c ON c.id = l.clause_id \
         JOIN oe_norms_registry_document d ON d.id = c.document_id \
         WHERE d.tenant_id IS NULL AND l.project_id = $1 ORDER BY l.created_at LIMIT 1000",
    )
    .bind(project)
    .fetch_all(&ctx.pool)
    .await?;
    let ids: Vec<String> = links.iter().map(|(clause, _)| clause.clone()).collect();
    let clauses: HashMap<String, Found> = found_all(&ctx, &ids).await?;
    let documents = clauses.values().map(|clause| clause.document_id.0.clone()).collect();
    let (selected, cited) = (norms(&ctx, selected).await?, norms(&ctx, documents).await?);
    let places: HashMap<&str, usize> = cited.iter().enumerate().map(|(at, norm)| (norm.id.as_str(), at)).collect();
    let mut told = Vec::new();
    for (clause, record) in links {
        // A clause removed since then takes its links along.
        let Some(clause) = clauses.get(&clause) else { continue };
        let Some(norm) = places.get(clause.document_id.0.as_str()).copied() else { continue };
        told.push(Cited { citation: citation(clause)?, record, norm });
    }
    let active = !matches!(status.as_str(), "completed" | "closed" | "archived" | "cancelled" | "canceled");
    let rows = RULES.rows(&ctx, &Norms { active, selected, cited, links: told }, "")?;
    let findings: Vec<Told> = rows
        .into_iter()
        .filter(|row| !row.passed)
        .map(|row| Told {
            rule_id: row.rule_id,
            severity: row.severity,
            message: row.message,
            suggestion: row.suggestion,
            element_ref: row.element_ref,
        })
        .collect();
    let has = |severity| findings.iter().any(|one| one.severity == severity);
    let status = match (has(Severity::Error), has(Severity::Warning)) {
        (true, _) => "errors",
        (_, true) => "warnings",
        _ => "passed",
    };
    Reply::json(&Report { project_id: project, status, findings })
}

#[cfg(test)]
mod tests {
    use super::label;

    #[test]
    fn an_edition_is_named_once() {
        assert_eq!(label("DIN 276", "2018"), "DIN 276:2018");
        assert_eq!(label("SP 63.2018", "2018"), "SP 63.2018");
        assert_eq!(label("DIN 276", ""), "DIN 276");
    }
}
