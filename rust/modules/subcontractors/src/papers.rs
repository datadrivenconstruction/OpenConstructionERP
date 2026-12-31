//! A certificate and a prequalification put on file for a firm.

use http::Method;
use oe_core::{
    Access, Change, Ctx, Fields, Input, Module, Money, Principal, Reply, State, Stop, Written,
    body::{flag, id, one_of, record, stripped},
    json::dumps,
    new_id,
    num::Num,
    stored::failed,
};
use serde_json::{Map, Value};

use crate::{
    generated::{PrequalificationResponse, prequalification_response},
    records::{Certificate, certificate},
    reviewed,
    write::{CERT_TYPES, date, done, expiry, link, money, status_of},
};

const CREATE: &str = "subcontractors.create";

pub(crate) fn routes(module: Module) -> Module {
    let of = || Access::Permission(CREATE);
    module
        .write_body(
            "create_certificate",
            Method::POST,
            "/api/v1/subcontractors/certificates/",
            of(),
            State::On,
            create_certificate,
        )
        .write_body(
            "create_prequalification",
            Method::POST,
            "/api/v1/subcontractors/prequalifications/",
            of(),
            State::On,
            create_prequalification,
        )
}

/// Python words the refusal of a firm that is not on file.
async fn on_file(change: &mut Change, firm: &str) -> Result<(), Stop> {
    let found: bool = sqlx::query_scalar("SELECT EXISTS (SELECT 1 FROM oe_subcontractors_subcontractor WHERE id = $1)")
        .bind(firm)
        .fetch_one(change.db())
        .await?;
    if found { Ok(()) } else { Err(Stop::Forward("Python translates this refusal")) }
}

pub struct NewCertificate {
    firm: String,
    cert_type: String,
    issued_by: Option<String>,
    issue_date: Option<String>,
    valid_until: Option<String>,
    document_url: Option<String>,
    notes: Option<String>,
    mandatory: bool,
    policy: Option<String>,
    amount: Option<Num>,
    currency: Option<String>,
}

impl Input for NewCertificate {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let issue_date = fields.get("issue_date", date)?.optional();
        let valid_until = fields.get("valid_until", expiry)?.optional();
        if issue_date.as_ref().zip(valid_until.as_ref()).is_some_and(|(from, until)| until < from) {
            return Err(Stop::Forward("an end date before the date of issue"));
        }
        Ok(Self {
            firm: fields.get("subcontractor_id", id)?.required()?,
            cert_type: fields.get("cert_type", one_of(&CERT_TYPES))?.required()?,
            issued_by: fields.get("issued_by", stripped(0, 255))?.optional(),
            issue_date,
            valid_until,
            document_url: fields.get("document_url", link)?.optional(),
            notes: fields.get("notes", stripped(0, usize::MAX))?.optional(),
            mandatory: fields.get("is_mandatory", flag)?.or(false)?,
            policy: fields.get("policy_number", stripped(0, 120))?.optional(),
            amount: fields.get("coverage_amount", money)?.optional(),
            currency: fields.get("coverage_currency", stripped(3, 3))?.optional(),
        })
    }
}

async fn create_certificate(_: Ctx, _: Principal, new: NewCertificate, mut change: Change) -> Result<Written, Stop> {
    on_file(&mut change, &new.firm).await?;
    let status = status_of(false, new.valid_until.as_deref())?;
    let amount = new.amount.map(|number| number.to_string());
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_subcontractors_certificate (id, created_at, updated_at, subcontractor_id, cert_type, \
         issued_by, issue_date, valid_until, document_url, status, revoked, notes, is_mandatory, policy_number, \
         coverage_amount, coverage_currency, metadata) \
         SELECT $1, t, t, $2, $3, $4, $5::text::date, $6::text::date, $7, $8, false, $9, $10, $11, \
         $12::text::numeric, $13, '{}'::json FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.firm)
    .bind(&new.cert_type)
    .bind(&new.issued_by)
    .bind(&new.issue_date)
    .bind(&new.valid_until)
    .bind(&new.document_url)
    .bind(status)
    .bind(&new.notes)
    .bind(new.mandatory)
    .bind(&new.policy)
    .bind(&amount)
    .bind(&new.currency)
    .execute(change.db())
    .await?;
    let mut row: Certificate =
        sqlx::query_as(concat!("SELECT ", certificate!(), "FROM oe_subcontractors_certificate t WHERE t.id = $1"))
            .bind(&id)
            .fetch_one(change.db())
            .await
            .map_err(failed)?;
    // Python answers with the amount as it was sent, not with what the column made of it.
    row.coverage_amount =
        sqlx::query_scalar::<_, Option<Money>>("SELECT $1::text::numeric").bind(&amount).fetch_one(change.db()).await?;
    let reply = Reply::json(&reviewed(row)?)?.created();
    done(change, reply)
}

pub struct NewPrequalification {
    firm: String,
    answers: Map<String, Value>,
    status: String,
}

impl Input for NewPrequalification {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        let states = ["draft", "submitted", "under_review", "approved", "rejected"];
        Ok(Self {
            firm: fields.get("subcontractor_id", id)?.required()?,
            answers: fields.get("answers", record)?.or(Map::new())?,
            status: fields.get("status", one_of(&states))?.or("draft".to_owned())?,
        })
    }
}

async fn create_prequalification(
    _: Ctx,
    user: Principal,
    new: NewPrequalification,
    mut change: Change,
) -> Result<Written, Stop> {
    on_file(&mut change, &new.firm).await?;
    let id = new_id();
    sqlx::query(
        "INSERT INTO oe_subcontractors_prequalification (id, created_at, updated_at, subcontractor_id, status, \
         answers, created_by) SELECT $1, t, t, $2, $3, $4::text::json, $5 FROM clock_timestamp() t",
    )
    .bind(&id)
    .bind(&new.firm)
    .bind(&new.status)
    .bind(dumps(&Value::Object(new.answers.clone())))
    .bind(&user.id)
    .execute(change.db())
    .await?;
    let row: PrequalificationResponse = sqlx::query_as(concat!(
        "SELECT ",
        prequalification_response!(),
        "FROM oe_subcontractors_prequalification t WHERE t.id = $1"
    ))
    .bind(&id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let reply = Reply::json(&row)?.ordered_as(&new.answers)?.created();
    done(change, reply)
}
