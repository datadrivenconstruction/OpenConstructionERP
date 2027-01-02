//! What was measured on a stake, one by one or from a file, the demo request, and the routes of this
//! part and of the alignments.

use std::collections::HashMap;

use http::Method;
use oe_core::{
    Access, Change, Ctx, Events, Fields, History, Input, Module, Principal, Reply, Rule, State, Stop, Update, Written,
    body::{stripped, text},
    json::dumps,
    new_id,
    num::sure,
    stored::{Fraction, failed},
};
use serde::Serialize;
use serde_json::json;

use crate::{
    Measured,
    csv::Table,
    design, detail,
    geometry::{hypot, round},
    landxml, owned, records,
    road::{self, number},
    write_more::{NewRequest, OF_REQUEST, Tolerance, audited, done, insert_request, quantized},
};

const DEMO: &str = "Columns axis C";
const DEMO_AXIS: &str = include_str!("../../../../backend/app/modules/setting_out/demo/riverside/axis_c.xml");
const DEMO_STAKES: &str =
    include_str!("../../../../backend/app/modules/setting_out/demo/riverside/stakeout_design.csv");

pub(crate) fn routes(module: Module) -> Module {
    let bare = Access::NoProject { permission: Some("survey.read"), reason: "it works out what is sent" };
    let of = Access::NoProject { permission: Some("survey.write"), reason: "the project is that of the request" };
    let writing = Access::Project { permission: Some("survey.write"), rule: Rule::Shared };
    module
        .write_body("preview", Method::POST, "/api/v1/setting-out/alignment/preview", bare, State::On, design::preview)
        .write_body(
            "road_stake_list",
            Method::POST,
            "/api/v1/setting-out/road/stake-list",
            bare,
            State::On,
            road::stake_list,
        )
        .write_body(
            "put_alignment",
            Method::PUT,
            "/api/v1/setting-out/requests/{request_id}/alignment",
            of,
            State::On,
            design::put_alignment,
        )
        .write_body(
            "add_record",
            Method::POST,
            "/api/v1/setting-out/stakes/{stake_id}/records",
            of,
            State::On,
            add_record,
        )
        .write_body(
            "import_measured",
            Method::POST,
            "/api/v1/setting-out/requests/{request_id}/measured",
            of,
            State::On,
            import_measured,
        )
        .write(
            "load_demo",
            Method::POST,
            "/api/v1/setting-out/projects/{project_id}/demo/riverside",
            writing,
            State::On,
            load_demo,
        )
        .write(
            "load_demo_road",
            Method::POST,
            "/api/v1/setting-out/projects/{project_id}/demo/riverside/road",
            writing,
            State::On,
            design::load_demo_road,
        )
}

/// What a request gives to each of its records.
#[derive(sqlx::FromRow)]
struct Asking {
    id: String,
    across: Option<Fraction>,
    up: Option<Fraction>,
    instrument: String,
    control_ref: String,
    /// Whether a failed stake opens a draft in the quality module.
    auto_ncr: bool,
    /// Who measures, when the file names nobody.
    person: String,
}

async fn asking(change: &mut Change, user: &Principal, id: &str) -> Result<Asking, Stop> {
    let found: Option<Asking> = sqlx::query_as(
        "SELECT t.id, t.tol_h_mm::float8 AS across, t.tol_v_mm::float8 AS up, t.instrument, \
         t.control_ref, COALESCE((SELECT s.auto_ncr FROM oe_setting_out_settings s \
         WHERE s.project_id = t.project_id LIMIT 1), false) AS auto_ncr, \
         COALESCE((SELECT COALESCE(NULLIF(u.full_name, ''), u.email) FROM oe_users_user u WHERE u.id = $2), '') \
         AS person FROM oe_setting_out_request t WHERE t.id = $1",
    )
    .bind(id)
    .bind(&user.id)
    .fetch_optional(change.db())
    .await
    .map_err(failed)?;
    found.ok_or(Stop::Forward("no such request"))
}

#[derive(Clone, sqlx::FromRow)]
struct Design {
    id: String,
    point_id: String,
    e: Fraction,
    n: Fraction,
    z: Option<Fraction>,
}

/// One measurement and how far it is from the design.
struct Record {
    stake: Design,
    /// What is stored: E, N and Z.
    place: [Option<String>; 3],
    instrument: String,
    control_ref: String,
    person: String,
    note: String,
    de_mm: f64,
    dn_mm: f64,
    d_mm: f64,
    dz_mm: Option<f64>,
    verdict: &'static str,
}

/// `stake_delta` and what goes into the row. Nothing is saved yet.
fn judge(request: &Asking, stake: Design, e: f64, n: f64, z: Option<f64>) -> Result<Record, Stop> {
    const FAR: Stop = Stop::Forward("a place its column does not hold as it is");
    if e.abs() >= 1e9 || n.abs() >= 1e9 || z.is_some_and(|z| z.abs() >= 1e5) {
        return Err(FAR);
    }
    // The database keeps no minus before a zero, which Python answers with.
    let mm = |metres: f64| match sure(round(metres * 1000.0, 1))? {
        mm if mm.abs() >= 1e8 || (mm == 0.0 && mm.is_sign_negative()) => Err(FAR),
        mm => Ok(mm),
    };
    let (de, dn) = (e - stake.e.0, n - stake.n.0);
    let d_mm = mm(hypot(de, dn))?;
    let dz_mm = z.zip(stake.z).map(|(z, design)| mm(z - design.0)).transpose()?;
    let verdict = match request.across {
        None => "no_tolerance",
        Some(across) => {
            let high = request.up.zip(dz_mm).is_some_and(|(up, dz)| dz.abs() > up.0);
            if d_mm <= across.0 && !high { "pass" } else { "fail" }
        }
    };
    if verdict == "fail" && request.auto_ncr {
        return Err(Stop::Forward("a failed stake that opens a draft in the quality module"));
    }
    let stored = |value: f64| quantized(value, 4).map(|number| number.to_string());
    Ok(Record {
        stake,
        place: [Some(stored(e)?), Some(stored(n)?), z.map(stored).transpose()?],
        instrument: request.instrument.clone(),
        control_ref: request.control_ref.clone(),
        person: request.person.chars().take(255).collect(),
        note: String::new(),
        de_mm: mm(de)?,
        dn_mm: mm(dn)?,
        d_mm,
        dz_mm,
        verdict,
    })
}

async fn insert(change: &mut Change, user: &Principal, request: &Asking, record: &Record) -> Result<String, Stop> {
    let id = new_id();
    let [e, n, z] = &record.place;
    let tenth = |value: f64| quantized(value, 1).map(|number| number.to_string());
    sqlx::query(
        "INSERT INTO oe_setting_out_record (id, created_at, updated_at, project_id, request_id, point_id, \
         measured_e, measured_n, measured_z, de_mm, dn_mm, d_mm, dz_mm, tol_h_mm, tol_v_mm, verdict, instrument, \
         control_ref, measured_by, measured_by_id, measured_at, note, deviation_accepted_by, deviation_note) \
         SELECT $1, clock_timestamp(), clock_timestamp(), r.project_id, r.id, $3, $4::text::numeric, \
         $5::text::numeric, $6::text::numeric, $7::text::numeric, $8::text::numeric, $9::text::numeric, \
         $10::text::numeric, r.tol_h_mm, r.tol_v_mm, $11, $12, $13, $14, $15, clock_timestamp(), $16, '', '' \
         FROM oe_setting_out_request r WHERE r.id = $2",
    )
    .bind(&id)
    .bind(&request.id)
    .bind(&record.stake.id)
    .bind(e)
    .bind(n)
    .bind(z)
    .bind(tenth(record.de_mm)?)
    .bind(tenth(record.dn_mm)?)
    .bind(tenth(record.d_mm)?)
    .bind(record.dz_mm.map(tenth).transpose()?)
    .bind(record.verdict)
    .bind(&record.instrument)
    .bind(&record.control_ref)
    .bind(&record.person)
    .bind(&user.id)
    .bind(&record.note)
    .execute(change.db())
    .await?;
    let details = json!({
        "stake": record.stake.point_id, "record": id, "d_mm": record.d_mm, "dz_mm": record.dz_mm,
        "verdict": record.verdict,
    });
    audited(change, user, "create", &request.id, details).await?;
    Ok(id)
}

pub struct Typed {
    e: f64,
    n: f64,
    z: Option<f64>,
    instrument: Option<String>,
    control_ref: Option<String>,
    note: String,
}

impl Input for Typed {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        Ok(Self {
            e: fields.get("measured_e", number)?.required()?,
            n: fields.get("measured_n", number)?.required()?,
            z: fields.get("measured_z", number)?.optional(),
            instrument: fields.get("instrument", stripped(0, 255))?.optional(),
            control_ref: fields.get("control_ref", stripped(0, 255))?.optional(),
            note: fields.get("note", stripped(0, 1000))?.or(String::new())?,
        })
    }
}

async fn add_record(ctx: Ctx, user: Principal, typed: Typed, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("stake_id")?;
    owned(&ctx, &user, "SELECT t.project_id FROM oe_setting_out_point t WHERE t.id = $1", id).await?;
    let of: Option<String> = sqlx::query_scalar("SELECT request_id FROM oe_setting_out_point WHERE id = $1")
        .bind(id)
        .fetch_optional(change.db())
        .await?;
    let request = asking(&mut change, &user, &of.ok_or(Stop::Forward("no such stake"))?).await?;
    let stake: Design = sqlx::query_as(
        "SELECT id, point_id, design_e::float8 AS e, design_n::float8 AS n, design_z::float8 AS z \
         FROM oe_setting_out_point WHERE id = $1",
    )
    .bind(id)
    .fetch_one(change.db())
    .await
    .map_err(failed)?;
    let mut record = judge(&request, stake, typed.e, typed.n, typed.z)?;
    record.note = typed.note;
    if let Some(instrument) = typed.instrument {
        record.instrument = instrument;
    }
    if let Some(control_ref) = typed.control_ref {
        record.control_ref = control_ref;
    }
    let new = insert(&mut change, &user, &request, &record).await?;
    let row: Measured =
        sqlx::query_as(records!("WHERE t.id = $1")).bind(&new).fetch_one(change.db()).await.map_err(failed)?;
    let reply = Reply::json(&row)?.created();
    Ok(done(change, reply))
}

pub struct File {
    text: String,
}

impl Input for File {
    fn read(_: &Ctx, fields: &Fields) -> Result<Self, Stop> {
        fields.get("filename", text(0, 255))?.or(String::new())?;
        Ok(Self { text: fields.get("text", text(1, 5_000_000))?.required()? })
    }
}

#[derive(Serialize)]
struct Problem {
    line: usize,
    point_id: String,
    message: &'static str,
}

#[derive(Default, Serialize)]
struct Imported {
    recorded: usize,
    passed: usize,
    failed: usize,
    problems: Vec<Problem>,
}

async fn import_measured(ctx: Ctx, user: Principal, file: File, mut change: Change) -> Result<Written, Stop> {
    let id = ctx.id("request_id")?;
    owned(&ctx, &user, OF_REQUEST, id).await?;
    let request = asking(&mut change, &user, id).await?;
    let stakes: Vec<Design> = sqlx::query_as(
        "SELECT id, point_id, design_e::float8 AS e, design_n::float8 AS n, design_z::float8 AS z \
         FROM oe_setting_out_point WHERE request_id = $1 ORDER BY sort_order, point_id",
    )
    .bind(id)
    .fetch_all(change.db())
    .await
    .map_err(failed)?;
    let stakes: HashMap<String, Design> = stakes.into_iter().map(|stake| (stake.point_id.clone(), stake)).collect();
    let mut told = Imported::default();
    let (mut found, mut unknown) = (Vec::new(), Vec::new());
    let table = Table::read(&file.text)?;
    if table.is_none() {
        told.problems.push(Problem { line: 0, point_id: String::new(), message: "empty file" });
    }
    for (line, cells) in table.iter().flat_map(Table::rows) {
        let point_id = cells.text("point_id").to_owned();
        let (e, n, z) = (cells.number("e")?, cells.number("n")?, cells.number("z")?);
        let (Some(e), Some(n), false) = (e, n, point_id.is_empty()) else {
            told.problems.push(Problem { line, point_id, message: "needs point id, E and N" });
            continue;
        };
        let Some(stake) = stakes.get(&point_id) else {
            let message = "no design stake with this id in the request";
            unknown.push(Problem { line, point_id, message });
            continue;
        };
        let mut record = judge(&request, stake.clone(), e, n, z)?;
        for (field, key) in [
            (&mut record.instrument, "instrument"),
            (&mut record.control_ref, "control_ref"),
            (&mut record.person, "measured_by"),
        ] {
            let sent = cells.start(key, 255);
            if !sent.is_empty() {
                *field = sent;
            }
        }
        record.note = cells.start("note", 1000);
        found.push(record);
    }
    // Python looks for the stakes after it has read the whole file.
    told.problems.append(&mut unknown);
    told.recorded = found.len();
    told.passed = found.iter().filter(|record| record.verdict == "pass").count();
    told.failed = found.iter().filter(|record| record.verdict == "fail").count();
    for record in &found {
        insert(&mut change, &user, &request, record).await?;
    }
    let reply = Reply::json(&told)?;
    Ok(if found.is_empty() {
        change.done(reply, History::Silent("nothing is recorded"), Events::Silent("nothing is recorded"))
    } else {
        done(change, reply)
    })
}

/// The demo request with its axis and its two stakes, which a second call shows as it is.
async fn load_demo(ctx: Ctx, user: Principal, mut change: Change) -> Result<Written, Stop> {
    const ODD: Stop = Stop::Forward("demo stakes of another shape");
    let project = ctx.project()?;
    let held: Option<String> = sqlx::query_scalar(
        "SELECT id FROM oe_setting_out_request WHERE project_id = $1 AND name = $2 ORDER BY code, id LIMIT 1",
    )
    .bind(project)
    .bind(DEMO)
    .fetch_optional(change.db())
    .await?;
    if let Some(id) = held {
        let reply = Reply::json(&detail(change.db(), &id).await?)?;
        return Ok(change.done(reply, History::Silent("nothing is saved"), Events::Silent("nothing is saved")));
    }
    let new = NewRequest {
        name: DEMO.to_owned(),
        item_type: "column".to_owned(),
        element_ref_type: "boq".to_owned(),
        element_ref_label: DEMO.to_owned(),
        instrument: "Demo total station".to_owned(),
        control_ref: "CP1, CP2".to_owned(),
        ..NewRequest::default()
    };
    let id = insert_request(&mut change, &user, project, &new, &Tolerance::DEMO).await?;
    let axis = landxml::read(DEMO_AXIS, "")?;
    if !axis.problems.is_empty() {
        return Err(ODD);
    }
    let told = axis.alignment.told(&axis.name)?;
    let mut update = Update::new("oe_setting_out_request");
    update.put("alignment", dumps(&told), "::text::json");
    update.put("source_filename", "stakeout_design.csv", "");
    update.run(&id, change.db()).await?;
    let imported = |file: &str, format: &str, stakes: i64| json!({"file": file, "format": format, "stakes_added": stakes, "problems": 0});
    audited(&mut change, &user, "import", &id, imported("axis_c.xml", "landxml", 0)).await?;
    let table = Table::read(DEMO_STAKES)?.ok_or(ODD)?;
    let mut count = 0_i64;
    for (_, cells) in table.rows() {
        let (Some(e), Some(n)) = (cells.number("e")?, cells.number("n")?) else { return Err(ODD) };
        let (chainage, offset) = axis.alignment.station_offset((e, n))?;
        let fixed = |value: f64| quantized(value, 4).map(|number| number.to_string());
        sqlx::query(
            "INSERT INTO oe_setting_out_point (id, created_at, updated_at, project_id, request_id, point_id, \
             design_e, design_n, design_z, chainage, offset_m, code, sort_order) SELECT $1, t, t, $2, $3, $4, \
             $5::text::numeric, $6::text::numeric, $7::text::numeric, $8::text::numeric, $9::text::numeric, $10, $11 \
             FROM clock_timestamp() t",
        )
        .bind(new_id())
        .bind(project)
        .bind(&id)
        .bind(cells.text("point_id"))
        .bind(fixed(e)?)
        .bind(fixed(n)?)
        .bind(cells.number("z")?.map(fixed).transpose()?)
        .bind(fixed(chainage)?)
        .bind(fixed(offset)?)
        .bind(cells.start("code", 64))
        .bind(count)
        .execute(change.db())
        .await?;
        count += 1;
    }
    audited(&mut change, &user, "import", &id, imported("stakeout_design.csv", "csv", count)).await?;
    let reply = Reply::json(&detail(change.db(), &id).await?)?.ordered_as(&told)?;
    Ok(done(change, reply))
}
