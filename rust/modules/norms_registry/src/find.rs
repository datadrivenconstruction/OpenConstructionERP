//! Search, the links of clauses, the shipped presets and what applies to a project.

use std::collections::HashMap;

use oe_core::{
    Ctx, Outcome, Principal, Reply, Rule, Stop, ask, projects,
    stored::{Fraction, Id},
    text::py_strip,
};
use serde::Serialize;
use serde_json::{Value, json};
use sqlx::PgConnection;
use sqlx::{FromRow, Postgres, QueryBuilder};

use super::{Clause, Document, Found, clause, fold};

/// The text search configuration of each language that has a stemmer, ordered by name.
const STEMMERS: [(&str, &str); 14] = [
    ("danish", "da"),
    ("dutch", "nl"),
    ("english", "en"),
    ("finnish", "fi"),
    ("french", "fr"),
    ("german", "de"),
    ("hungarian", "hu"),
    ("italian", "it"),
    ("norwegian", "no"),
    ("portuguese", "pt"),
    ("romanian", "ro"),
    ("russian", "ru"),
    ("spanish", "es"),
    ("swedish", "sv"),
];

pub(crate) async fn found_all(ctx: &Ctx, ids: &[String]) -> Result<HashMap<String, Found>, Stop> {
    let rows: Vec<Found> =
        sqlx::query_as(concat!(found!(), "AND t.id = ANY($1)")).bind(ids).fetch_all(&ctx.pool).await?;
    Ok(rows.into_iter().map(|row| (row.id.0.clone(), row)).collect())
}

/// The documents that apply to a project: its countries' current ones and those it names.
async fn applicable<'e>(db: impl sqlx::PgExecutor<'e>, project: &str) -> Result<Vec<String>, Stop> {
    Ok(sqlx::query_scalar(
        "SELECT t.id FROM oe_norms_registry_document t WHERE t.tenant_id IS NULL AND (EXISTS ( \
           SELECT 1 FROM oe_norms_registry_project_selection s WHERE s.project_id = $1 AND s.kind = 'country' \
           AND s.country <> '' AND t.country = s.country AND t.status = 'current' \
           AND (COALESCE(s.jurisdiction, '') = '' OR t.jurisdiction = '' OR t.jurisdiction = s.jurisdiction)) \
          OR t.id IN (SELECT s.document_id FROM oe_norms_registry_project_selection s WHERE s.project_id = $1 \
           AND s.kind = 'document' AND s.mode = 'include' AND s.document_id IS NOT NULL)) \
          AND t.id NOT IN (SELECT s.document_id FROM oe_norms_registry_project_selection s WHERE s.project_id = $1 \
           AND s.kind = 'document' AND s.mode = 'exclude' AND s.document_id IS NOT NULL)",
    )
    .bind(project)
    .fetch_all(db)
    .await?)
}

pub struct Search<'a> {
    query: &'a str,
    countries: Option<Vec<String>>,
    discipline: Option<&'a str>,
    current_only: bool,
    language: Option<String>,
    project: Option<&'a str>,
    wanted: i64,
}

impl<'a> Search<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        let given = |name, longest| ask::text(ctx, name, 0, longest).map(|text| text.filter(|text| !text.is_empty()));
        let query = ask::required(ask::text(ctx, "q", 1, 300)?)?;
        Ok(Self {
            query: py_strip(query),
            countries: given("country", 200)?.map(|list| {
                list.split(',').map(py_strip).filter(|code| !code.is_empty()).map(str::to_uppercase).collect()
            }),
            discipline: given("discipline", 60)?,
            current_only: ask::flag(ctx, "current_only")?.unwrap_or(false),
            language: given("language", 8)?.map(str::to_lowercase),
            project: ask::id(ctx, "project_id")?,
            wanted: ask::whole(ctx, "k", 1, 100)?.unwrap_or(20),
        })
    }
}

/// The narrowing that number hits and text hits share.
fn narrow(sql: &mut QueryBuilder<Postgres>, asked: &Search<'_>, documents: Option<&Vec<String>>) {
    sql.push(" AND d.tenant_id IS NULL");
    if let Some(countries) = asked.countries.as_ref().filter(|countries| !countries.is_empty()) {
        sql.push(" AND d.country = ANY(").push_bind(countries.clone()).push(")");
    }
    if asked.current_only {
        sql.push(" AND d.status = 'current'");
    }
    if let Some(documents) = documents {
        sql.push(" AND d.id = ANY(").push_bind(documents.clone()).push(")");
    }
    if let Some(discipline) = asked.discipline {
        sql.push(" AND (c.discipline = ").push_bind(discipline.to_owned());
        sql.push(" OR d.disciplines::varchar LIKE ").push_bind(format!("%\"{discipline}\"%")).push(")");
    }
}

/// A clause number as typed, without the word in front of it and the dot behind it.
fn normal_number(raw: &str) -> &str {
    let value = py_strip(raw);
    let lower = value.to_lowercase();
    let marks = ["§", "п.", "section", "article", "art.", "artikel", "cl.", "clause"];
    let rest = marks
        .iter()
        .find(|mark| lower.starts_with(**mark))
        .and_then(|mark| value.char_indices().nth(mark.chars().count()).map(|(at, _)| py_strip(&value[at..])))
        .unwrap_or_else(|| if marks.contains(&lower.as_str()) { "" } else { value });
    py_strip(py_strip(rest).trim_end_matches('.'))
}

/// `5`, `5a`, `A`, each followed by any number of `.3` or `.3b`.
fn is_number(text: &str) -> bool {
    let numbered = |part: &str| {
        let digits = part.len() - part.trim_start_matches(|c: char| c.is_ascii_digit()).len();
        (1..=3).contains(&digits) && matches!(&part.as_bytes()[digits..], [] | [b'a'..=b'z'])
    };
    let mut parts = normal_number(text).split('.');
    let first = parts.next().unwrap_or("");
    (numbered(first) || matches!(first.as_bytes(), [b'A'..=b'Z'])) && parts.all(numbered)
}

/// `"EN 1992-1-1 4.4"` is a document code and a number, `"5.2"` a number alone.
fn code_and_number(query: &str) -> Option<(Option<&str>, &str)> {
    if is_number(query) {
        return Some((None, normal_number(query)));
    }
    let (head, tail) = query.rsplit_once(' ')?;
    (!head.is_empty() && is_number(tail)).then(|| (Some(py_strip(head)), normal_number(tail)))
}

struct Ranked {
    id: String,
    rank: f64,
    how: &'static str,
}

async fn number_hits(
    ctx: &Ctx,
    asked: &Search<'_>,
    documents: Option<&Vec<String>>,
    trigram: bool,
) -> Result<Vec<Ranked>, Stop> {
    let Some((code, number)) = code_and_number(asked.query) else { return Ok(Vec::new()) };
    let mut sql = QueryBuilder::<Postgres>::new(
        "SELECT c.id, c.number, c.depth FROM oe_norms_registry_clause c \
         JOIN oe_norms_registry_document d ON d.id = c.document_id WHERE (c.number = ",
    );
    sql.push_bind(number.to_owned()).push(" OR c.number LIKE ").push_bind(format!("{number}.%"));
    if trigram {
        sql.push(" OR similarity(c.number, ").push_bind(number.to_owned()).push(") > 0.5");
    }
    sql.push(")");
    if let Some(code) = code.filter(|code| !code.is_empty()) {
        sql.push(" AND (d.code LIKE ").push_bind(format!("%{code}%"));
        sql.push(" OR lower(d.code) LIKE ").push_bind(format!("%{}%", code.to_lowercase())).push(")");
    }
    narrow(&mut sql, asked, documents);
    sql.push(" LIMIT ").push_bind(asked.wanted * 3);
    let rows: Vec<(String, String, i32)> = sql.build_query_as().fetch_all(&ctx.pool).await?;
    let below = format!("{number}.");
    Ok(rows
        .into_iter()
        .map(|(id, found, depth)| {
            let (rank, how) = if found == number {
                (100.0, "number")
            } else if found.starts_with(&below) {
                (60.0 - f64::from(depth), "number_child")
            } else {
                (30.0, "number_similar")
            };
            Ranked { id, rank, how }
        })
        .collect())
}

/// `simple(folded) || <stemmed per language>`, the constant both the match and the excerpt use.
fn push_query(sql: &mut QueryBuilder<Postgres>, asked: &Search<'_>, languages: &[String]) {
    let folded: String = asked
        .query
        .to_lowercase()
        .chars()
        .map(|c| fold::FOLD_FROM.chars().zip(fold::FOLD_TO.chars()).find(|(from, _)| *from == c).map_or(c, |p| p.1))
        .collect();
    sql.push("(websearch_to_tsquery('simple'::regconfig, ").push_bind(folded).push(")");
    for (config, language) in STEMMERS {
        if languages.iter().any(|known| known == language) {
            sql.push(" || websearch_to_tsquery('").push(config).push("'::regconfig, ");
            sql.push_bind(asked.query.to_owned()).push(")");
        }
    }
    sql.push(")");
}

async fn text_hits(
    ctx: &Ctx,
    asked: &Search<'_>,
    documents: Option<&Vec<String>>,
    languages: &[String],
) -> Result<Vec<Ranked>, Stop> {
    let mut sql = QueryBuilder::<Postgres>::new("SELECT c.id, CAST(ts_rank_cd(c.search_vector, ");
    push_query(&mut sql, asked, languages);
    sql.push(
        ", 1) AS float8) AS rank FROM oe_norms_registry_clause c \
         JOIN oe_norms_registry_document d ON d.id = c.document_id WHERE c.search_vector @@ ",
    );
    push_query(&mut sql, asked, languages);
    narrow(&mut sql, asked, documents);
    sql.push(" ORDER BY rank DESC, c.sort_key LIMIT ").push_bind(asked.wanted);
    let rows: Vec<(String, f64)> = sql.build_query_as().fetch_all(&ctx.pool).await?;
    Ok(rows.into_iter().map(|(id, rank)| Ranked { id, rank: rank * 10.0, how: "text" }).collect())
}

/// Excerpts with the matches marked, the stemmed one unless only the folded one found any.
async fn headlines(
    ctx: &Ctx,
    asked: &Search<'_>,
    languages: &[String],
    ids: &[String],
) -> Result<HashMap<String, String>, Stop> {
    const OPTIONS: &str = "StartSel=\u{2}, StopSel=\u{3}, MaxWords=30, MinWords=12, MaxFragments=2";
    const SOURCE: &str = "concat_ws(' \u{2014} ', c.title, coalesce(c.body, c.summary))";
    if ids.is_empty() {
        return Ok(HashMap::new());
    }
    let mut sql = QueryBuilder::<Postgres>::new("SELECT c.id, ts_headline((CASE c.language");
    for (config, language) in STEMMERS {
        sql.push(" WHEN '").push(language).push("' THEN '").push(config).push("'::regconfig");
    }
    sql.push(" ELSE 'simple'::regconfig END), ").push(SOURCE).push(", ");
    push_query(&mut sql, asked, languages);
    sql.push(", ").push_bind(OPTIONS);
    sql.push("), ts_headline('simple'::regconfig, translate(lower(").push(SOURCE).push("), ");
    sql.push_bind(fold::FOLD_FROM).push(", ").push_bind(fold::FOLD_TO).push("), ");
    push_query(&mut sql, asked, languages);
    sql.push(", ").push_bind(OPTIONS);
    sql.push(") FROM oe_norms_registry_clause c WHERE c.id = ANY(").push_bind(ids.to_vec()).push(")");
    let rows: Vec<(String, Option<String>, Option<String>)> = sql.build_query_as().fetch_all(&ctx.pool).await?;
    Ok(rows
        .into_iter()
        .map(|(id, stemmed, folded)| {
            let marked = |text: &Option<String>| text.as_deref().is_some_and(|text| text.contains('\u{2}'));
            let kept = if marked(&stemmed) || !marked(&folded) { stemmed } else { folded };
            (id, kept.unwrap_or_default())
        })
        .collect())
}

#[derive(Serialize)]
struct Hit {
    clause_id: Id,
    document_id: Id,
    number: String,
    title: String,
    highlight: String,
    rank: Fraction,
    citation: String,
    deep_link: String,
    document_code: String,
    document_title: String,
    document_status: String,
    country: String,
    discipline: String,
    #[serde(rename = "match")]
    how: &'static str,
}

pub async fn search(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Search::read(&ctx)?;
    let documents = match asked.project {
        Some(project) => {
            projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
            Some(applicable(&ctx.pool, project).await?)
        }
        None => None,
    };
    if asked.query.is_empty() {
        return Reply::json(&json!({ "query": "", "items": [], "total": 0, "trigram": false }));
    }
    let languages: Vec<String> = match &asked.language {
        Some(language) => vec![language.clone()],
        None => {
            sqlx::query_scalar("SELECT DISTINCT language FROM oe_norms_registry_document WHERE tenant_id IS NULL")
                .fetch_all(&ctx.pool)
                .await?
        }
    };
    let trigram: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm')")
        .fetch_one(&ctx.pool)
        .await?;
    let mut ranked = number_hits(&ctx, &asked, documents.as_ref(), trigram).await?;
    ranked.extend(text_hits(&ctx, &asked, documents.as_ref(), &languages).await?);
    // Each clause keeps its best rank, in the place where it was first met.
    let mut best: Vec<Ranked> = Vec::new();
    let mut place: HashMap<String, usize> = HashMap::new();
    for hit in ranked {
        match place.get(&hit.id) {
            Some(&at) if hit.rank > best[at].rank => best[at] = hit,
            Some(_) => {}
            None => {
                place.insert(hit.id.clone(), best.len());
                best.push(hit);
            }
        }
    }
    best.sort_by(|a, b| b.rank.total_cmp(&a.rank));
    best.truncate(usize::try_from(asked.wanted).unwrap_or(usize::MAX));
    let ids: Vec<String> = best.iter().map(|hit| hit.id.clone()).collect();
    let mut marks = headlines(&ctx, &asked, &languages, &ids).await?;
    let mut rows = found_all(&ctx, &ids).await?;
    let mut items = Vec::with_capacity(best.len());
    for hit in best {
        let Some(row) = rows.remove(&hit.id) else { return Err(Stop::Forward("a clause that went away")) };
        let rank = format!("{:.4}", hit.rank).parse().map_err(|_| Stop::Forward("a rank that cannot be rounded"))?;
        let cited = clause(row)?;
        items.push(Hit {
            highlight: marks.remove(&hit.id).unwrap_or_default(),
            clause_id: cited.id,
            document_id: cited.document_id,
            number: cited.number,
            title: cited.title,
            rank: Fraction(rank),
            citation: cited.citation,
            deep_link: cited.deep_link,
            document_code: cited.document_code,
            document_title: cited.document_title,
            document_status: cited.document_status,
            country: cited.country,
            discipline: cited.discipline,
            how: hit.how,
        });
    }
    let total = items.len();
    Reply::json(&json!({ "query": asked.query, "items": items, "total": total, "trigram": trigram }))
}

#[derive(FromRow)]
struct LinkRow {
    id: Id,
    clause_id: String,
    target_kind: String,
    target_id: Id,
    project_id: Option<Id>,
    relation: String,
    note: String,
}

#[derive(Serialize)]
struct Link<'a> {
    id: Id,
    clause_id: Id,
    target_kind: String,
    target_id: Id,
    project_id: Option<Id>,
    relation: String,
    note: String,
    clause: &'a Clause,
}

pub struct Links<'a> {
    kind: Option<&'a str>,
    target: Option<&'a str>,
    project: Option<&'a str>,
    clause: Option<&'a str>,
    offset: i64,
    limit: i64,
}

impl<'a> Links<'a> {
    pub fn read(ctx: &'a Ctx) -> Result<Self, Stop> {
        Ok(Self {
            kind: ask::text(ctx, "target_kind", 0, 64)?.filter(|text| !text.is_empty()),
            target: ask::id(ctx, "target_id")?,
            project: ask::id(ctx, "project_id")?,
            clause: ask::id(ctx, "clause_id")?,
            offset: ask::whole(ctx, "offset", 0, i64::MAX)?.unwrap_or(0),
            limit: ask::whole(ctx, "limit", 1, 500)?.unwrap_or(500),
        })
    }
}

/// The oldest thousand links the user may see are paged; an admin sees those of every project.
pub async fn list_links(ctx: Ctx, user: Principal) -> Outcome {
    let asked = Links::read(&ctx)?;
    if let Some(project) = asked.project {
        projects::check(&ctx.pool, project, &user, Rule::Shared).await?;
    }
    let rows: Vec<LinkRow> = sqlx::query_as(
        "SELECT l.id, l.clause_id, l.target_kind, l.target_id, l.project_id, l.relation, l.note \
         FROM oe_norms_registry_clause_link l JOIN oe_norms_registry_clause c ON c.id = l.clause_id \
         JOIN oe_norms_registry_document d ON d.id = c.document_id WHERE d.tenant_id IS NULL \
         AND ($1::text IS NULL OR l.target_kind = $1) AND ($2::text IS NULL OR l.target_id = $2) \
         AND ($3::text IS NULL OR l.project_id = $3) AND ($4::text IS NULL OR l.clause_id = $4) \
         AND ($5 OR l.project_id IS NULL OR l.project_id IN (SELECT p.id FROM oe_projects_project p \
          WHERE p.owner_id = $6 OR EXISTS (SELECT 1 FROM oe_teams_membership m \
            JOIN oe_teams_team t ON t.id = m.team_id WHERE t.project_id = p.id AND m.user_id = $6) \
          OR EXISTS (SELECT 1 FROM oe_legal_entities_member e WHERE e.user_id = $6 \
            AND e.legal_entity_id = COALESCE(p.legal_entity_id, \
              (SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1))))) \
         ORDER BY l.created_at LIMIT 1000",
    )
    .bind(asked.kind)
    .bind(asked.target)
    .bind(asked.project)
    .bind(asked.clause)
    .bind(user.is_admin())
    .bind(&user.id)
    .fetch_all(&ctx.pool)
    .await?;
    let total = rows.len();
    let page: Vec<LinkRow> = rows
        .into_iter()
        .skip(usize::try_from(asked.offset).unwrap_or(usize::MAX))
        .take(usize::try_from(asked.limit).unwrap_or(usize::MAX))
        .collect();
    let ids: Vec<String> = page.iter().map(|link| link.clause_id.clone()).collect();
    // One clause may be cited by several links of a page.
    let mut cited = HashMap::new();
    for (id, row) in found_all(&ctx, &ids).await? {
        cited.insert(id, clause(row)?);
    }
    let mut out = Vec::with_capacity(page.len());
    for link in page {
        let Some(clause) = cited.get(&link.clause_id) else { return Err(Stop::Forward("a clause that went away")) };
        out.push(Link {
            clause,
            id: link.id,
            clause_id: Id(link.clause_id),
            target_kind: link.target_kind,
            target_id: link.target_id,
            project_id: link.project_id,
            relation: link.relation,
            note: link.note,
        });
    }
    Reply::json(&json!({ "items": out, "total": total, "offset": asked.offset, "limit": asked.limit }))
}

#[derive(Serialize)]
struct Preset {
    key: String,
    label: String,
    countries: Vec<Value>,
    document_count: usize,
    clause_count: usize,
    licence_note: String,
    installed: bool,
}

/// The preset packs Python reads from disk, in the order of their file names.
macro_rules! presets {
    ($($name:literal),*) => {
        [$(($name, include_str!(concat!("../../../../backend/app/core/country_data/norms/", $name, ".json")))),*]
    };
}
const PRESETS: [(&str, &str); 9] = presets!("ae", "de", "eurocodes", "fr", "gb", "iso19650", "kz", "ru", "us");

pub async fn list_presets(ctx: Ctx, _user: Principal) -> Outcome {
    let installed: Vec<String> =
        sqlx::query_scalar("SELECT DISTINCT preset_key FROM oe_norms_registry_document WHERE preset_key IS NOT NULL")
            .fetch_all(&ctx.pool)
            .await?;
    let mut out: Vec<Preset> = Vec::new();
    for (stem, file) in PRESETS {
        let data: Value = serde_json::from_str(file).map_err(|_| Stop::Forward("a preset not read here"))?;
        let text = |name: &str| data[name].as_str().unwrap_or_default().to_owned();
        let key = if text("preset").is_empty() { stem.to_owned() } else { text("preset") };
        let documents = data["documents"].as_array().map_or(&[][..], Vec::as_slice);
        let preset = Preset {
            label: if text("label").is_empty() { key.clone() } else { text("label") },
            countries: data["countries"].as_array().cloned().unwrap_or_default(),
            document_count: documents.len(),
            clause_count: documents.iter().map(|one| one["clauses"].as_array().map_or(0, Vec::len)).sum(),
            licence_note: text("licence_note"),
            installed: installed.contains(&key),
            key,
        };
        match out.iter_mut().find(|known| known.key == preset.key) {
            Some(known) => *known = preset,
            None => out.push(preset),
        }
    }
    Reply::json(&out)
}

const MARKETS: &str = include_str!("../../../../backend/app/core/country_data/supranational_markets.json");

#[derive(Serialize, FromRow)]
struct Selection {
    kind: String,
    country: String,
    jurisdiction: String,
    document_id: Option<Id>,
    mode: String,
    id: Id,
}

#[derive(Serialize)]
pub(crate) struct Applicability {
    project_id: Id,
    project_country: Option<String>,
    selections: Vec<Selection>,
    documents: Vec<Document>,
    suggested_countries: Vec<String>,
}

pub async fn applicability(ctx: Ctx, _user: Principal) -> Outcome {
    let mut db = ctx.pool.acquire().await?;
    Reply::json(&applicability_of(&mut db, ctx.project()?).await?)
}

pub(crate) async fn applicability_of(db: &mut PgConnection, project: &str) -> Result<Applicability, Stop> {
    let country: Option<String> = sqlx::query_scalar("SELECT country_code FROM oe_projects_project WHERE id = $1")
        .bind(project)
        .fetch_optional(&mut *db)
        .await?
        .ok_or(Stop::Forward("no such project"))?;
    let selections: Vec<Selection> = sqlx::query_as(
        "SELECT kind, country, jurisdiction, document_id, mode, id FROM oe_norms_registry_project_selection \
         WHERE project_id = $1 ORDER BY kind, country",
    )
    .bind(project)
    .fetch_all(&mut *db)
    .await?;
    let ids = applicable(&mut *db, project).await?;
    let documents: Vec<Document> =
        sqlx::query_as(concat!(document!(), "AND t.id = ANY($1) ORDER BY t.country, t.code"))
            .bind(&ids)
            .fetch_all(&mut *db)
            .await?;
    let country = country.map(|code| code.to_uppercase()).filter(|code| !code.is_empty());
    let mut suggested = Vec::new();
    if let Some(country) = &country {
        let markets: Value = serde_json::from_str(MARKETS).map_err(|_| Stop::Forward("markets not read here"))?;
        let member =
            markets["markets"]["EU"].as_array().is_some_and(|all| all.iter().any(|one| one == country.as_str()));
        suggested.push(country.clone());
        if member {
            suggested.push("EU".to_owned());
        }
        suggested.push("INT".to_owned());
    }
    Ok(Applicability {
        project_id: Id(project.to_owned()),
        project_country: country,
        selections,
        documents,
        suggested_countries: suggested,
    })
}
