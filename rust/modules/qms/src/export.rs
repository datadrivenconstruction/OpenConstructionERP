//! The compliance record of an inspection and of every inspection of a plan, as JSON or as CSV.

use std::collections::HashMap;

use http::header;
use oe_core::{
    Ctx, Download, Principal, Reply, Stop, ask,
    csv::Csv,
    room,
    stored::{Id, failed},
};
use serde::Serialize;

use crate::{one, open};

/// From so many inspections on, an answer takes one of the few places for large ones.
const MANY: usize = 1000;

#[derive(Serialize, sqlx::FromRow)]
struct Checked {
    #[sqlx(rename = "id")]
    inspection_id: Id,
    project_id: Id,
    status: String,
    scheduled_at: Option<String>,
    performed_at: Option<String>,
    location_ref: Option<String>,
    control_point_name: Option<String>,
    hold_witness_point: Option<String>,
    responsible_role: Option<String>,
    acceptance_criteria: Option<String>,
    csi_section_ref: Option<String>,
    spec_drawing_ref: Option<String>,
    boq_position_id: Option<Id>,
    bim_element_id: Option<String>,
    #[sqlx(skip)]
    signatures: Vec<Signed>,
    #[sqlx(skip)]
    evidence: Vec<Evidence>,
    released: bool,
    released_by: Option<Id>,
    released_at: Option<String>,
    release_justification: Option<String>,
}

#[derive(Serialize, sqlx::FromRow)]
struct Signed {
    #[serde(skip)]
    inspection_id: String,
    signer_user_id: Id,
    signer_role: String,
    signed_at: Option<String>,
    signature_method: String,
    timestamp_utc: Option<String>,
    signer_ip: Option<String>,
    comments: Option<String>,
}

#[derive(Serialize, sqlx::FromRow)]
struct Evidence {
    #[serde(skip)]
    inspection_id: String,
    document_id: Id,
    caption: Option<String>,
    file_hash_sha256: Option<String>,
    uploaded_by: Option<Id>,
    attached_at: Option<String>,
}

// An inspection has at most one release: its column is unique.
macro_rules! checked {
    ($rest:literal) => {
        concat!(
            "SELECT i.id, i.project_id, i.status, i.scheduled_at, i.performed_at, i.location_ref, ",
            "m.control_point_name, m.hold_witness_point, m.responsible_role, m.acceptance_criteria, ",
            "m.csi_section_ref, m.spec_drawing_ref, m.boq_position_id, m.bim_element_id, ",
            "r.id IS NOT NULL AS released, r.released_by, r.released_at, r.justification AS release_justification ",
            "FROM oe_qms_inspection i LEFT JOIN oe_qms_itp_item m ON m.id = i.itp_item_id ",
            "LEFT JOIN oe_qms_hold_point_release r ON r.inspection_id = i.id ",
            $rest
        )
    };
}

const SIGNATURES: &str = "\
    SELECT inspection_id, signer_user_id, signer_role, signed_at, signature_method, timestamp_utc, signer_ip, comments \
    FROM oe_qms_inspection_signature WHERE inspection_id = ANY($1) ORDER BY created_at";
const EVIDENCE: &str = "\
    SELECT inspection_id, document_id, caption, file_hash_sha256, uploaded_by, attached_at \
    FROM oe_qms_inspection_attachment WHERE inspection_id = ANY($1) ORDER BY created_at";

/// The signatures and the evidence of each inspection.
async fn complete(ctx: &Ctx, records: &mut [Checked]) -> Result<(), Stop> {
    let ids: Vec<String> = records.iter().map(|record| record.inspection_id.0.clone()).collect();
    let at: HashMap<&str, usize> = ids.iter().enumerate().map(|(at, id)| (id.as_str(), at)).collect();
    let signed: Vec<Signed> = sqlx::query_as(SIGNATURES).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    for signature in signed {
        if let Some(at) = at.get(signature.inspection_id.as_str()) {
            records[*at].signatures.push(signature);
        }
    }
    let shown: Vec<Evidence> = sqlx::query_as(EVIDENCE).bind(&ids).fetch_all(&ctx.pool).await.map_err(failed)?;
    for evidence in shown {
        if let Some(at) = at.get(evidence.inspection_id.as_str()) {
            records[*at].evidence.push(evidence);
        }
    }
    Ok(())
}

/// Whether the answer is a CSV.
fn as_csv(ctx: &Ctx) -> Result<bool, Stop> {
    Ok(ask::one_of(ctx, "format", &["json", "csv"])? == Some("csv"))
}

/// `value or other` of Python.
fn or<'a>(value: Option<&'a str>, other: &'a str) -> &'a str {
    value.filter(|value| !value.is_empty()).unwrap_or(other)
}

/// `_compliance_csv`. Python writes the texts as they are stored, a formula included.
fn csv(records: &[Checked]) -> Result<Vec<u8>, Stop> {
    let mut csv = Csv::new(',', "\r\n");
    csv.row(&[
        "inspection_id",
        "control_point_name",
        "hold_witness_point",
        "status",
        "performed_at",
        "location_ref",
        "csi_section_ref",
        "spec_drawing_ref",
        "responsible_role",
        "signatures",
        "evidence_hashes",
        "released",
        "released_at",
        "release_justification",
    ])?;
    for record in records {
        let signature = |one: &Signed| {
            let at = or(one.timestamp_utc.as_deref(), or(one.signed_at.as_deref(), ""));
            format!("{}@{at}", one.signer_role)
        };
        let hash = |one: &Evidence| format!("{}:{}", one.document_id.0, or(one.file_hash_sha256.as_deref(), "no-hash"));
        let text = |value: &Option<String>| value.clone().unwrap_or_default();
        csv.row(&[
            &record.inspection_id.0,
            &text(&record.control_point_name),
            &text(&record.hold_witness_point),
            &record.status,
            &text(&record.performed_at),
            &text(&record.location_ref),
            &text(&record.csi_section_ref),
            &text(&record.spec_drawing_ref),
            &text(&record.responsible_role),
            &record.signatures.iter().map(signature).collect::<Vec<_>>().join("; "),
            &record.evidence.iter().map(hash).collect::<Vec<_>>().join("; "),
            if record.released { "yes" } else { "no" },
            &text(&record.released_at),
            &text(&record.release_justification),
        ])?;
    }
    Ok(csv.bytes())
}

fn sheet(records: &[Checked], name: &str) -> Result<Download, Stop> {
    let disposition = format!("attachment; filename=\"{name}\"");
    Download::streamed(csv(records)?, "text/csv").header(header::CONTENT_DISPOSITION, &disposition)
}

fn json(value: &impl Serialize) -> Result<Download, Stop> {
    Ok(Download::whole(Reply::json(value)?.body, "application/json"))
}

pub(crate) async fn inspection(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let csv = as_csv(&ctx)?;
    let id = ctx.id("inspection_id")?;
    let record: Checked = one(&ctx, checked!("WHERE i.id = $1"), id).await?;
    open(&ctx, &user, &record.project_id.0).await?;
    let mut records = [record];
    complete(&ctx, &mut records).await?;
    if csv { sheet(&records, &format!("inspection_{id}_compliance.csv")) } else { json(&records[0]) }
}

#[derive(sqlx::FromRow)]
struct Plan {
    id: Id,
    project_id: Id,
    name: String,
    work_type: String,
    status: String,
    generated_at: String,
}

#[derive(Serialize)]
struct Dossier<'a> {
    plan_id: &'a Id,
    project_id: &'a Id,
    name: &'a str,
    work_type: &'a str,
    status: &'a str,
    generated_at: &'a str,
    records: &'a [Checked],
}

const PLAN: &str = "\
    SELECT id, project_id, name, work_type, status, \
           to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') AS generated_at \
      FROM oe_qms_itp_plan WHERE id = $1";

pub(crate) async fn plan(ctx: Ctx, user: Principal) -> Result<Download, Stop> {
    let csv = as_csv(&ctx)?;
    let id = ctx.id("plan_id")?;
    let plan: Plan = one(&ctx, PLAN, id).await?;
    open(&ctx, &user, &plan.project_id.0).await?;
    let mut records: Vec<Checked> =
        sqlx::query_as(checked!("WHERE m.itp_plan_id = $1 ORDER BY m.sequence, m.id, i.created_at"))
            .bind(id)
            .fetch_all(&ctx.pool)
            .await
            .map_err(failed)?;
    if records.len() > MANY {
        room::big().await?;
    }
    complete(&ctx, &mut records).await?;
    if csv {
        return sheet(&records, &format!("itp_plan_{id}_compliance.csv"));
    }
    // `isoformat` leaves out a fraction of zero.
    let generated_at = plan.generated_at.replace(".000000", "");
    json(&Dossier {
        plan_id: &plan.id,
        project_id: &plan.project_id,
        name: &plan.name,
        work_type: &plan.work_type,
        status: &plan.status,
        generated_at: &generated_at,
        records: &records,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_sheet_as_python_writes_it() {
        let id = |text: &str| Id(text.to_owned());
        let signed = |stamped: Option<&str>, at: Option<&str>| Signed {
            inspection_id: "i".into(),
            signer_user_id: id("u"),
            signer_role: "QA, lead".into(),
            signed_at: at.map(str::to_owned),
            signature_method: "typed".into(),
            timestamp_utc: stamped.map(str::to_owned),
            signer_ip: None,
            comments: None,
        };
        let record = Checked {
            inspection_id: id("i"),
            project_id: id("p"),
            status: "passed".into(),
            scheduled_at: None,
            performed_at: None,
            location_ref: Some("Achse \"A\"".into()),
            control_point_name: Some("=1+1".into()),
            hold_witness_point: None,
            responsible_role: None,
            acceptance_criteria: None,
            csi_section_ref: None,
            spec_drawing_ref: None,
            boq_position_id: None,
            bim_element_id: None,
            signatures: vec![signed(Some("t"), Some("s")), signed(Some(""), Some("s")), signed(None, None)],
            evidence: vec![Evidence {
                inspection_id: "i".into(),
                document_id: id("d"),
                caption: None,
                file_hash_sha256: Some(String::new()),
                uploaded_by: None,
                attached_at: None,
            }],
            released: true,
            released_by: None,
            released_at: None,
            release_justification: None,
        };
        let text = String::from_utf8(csv(&[record]).unwrap()).unwrap();
        let row = "i,=1+1,,passed,,\"Achse \"\"A\"\"\",,,,\"QA, lead@t; QA, lead@s; QA, lead@\",d:no-hash,yes,,\r\n";
        assert_eq!(text.split_once("\r\n").unwrap().1, row);
    }
}
