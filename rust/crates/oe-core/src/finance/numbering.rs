//! `InvoiceRepository.next_invoice_number`, for every module that raises an invoice.

use sqlx::PgConnection;

use crate::Stop;

/// `next_invoice_number`
pub async fn next_number(db: &mut PgConnection, project: &str, direction: &str) -> Result<String, Stop> {
    let mut prefix = (if direction == "payable" { "INV-P" } else { "INV-R" }).to_owned();
    let code: Option<String> = sqlx::query_scalar(
        "SELECT e.code FROM oe_projects_project p JOIN oe_legal_entities_entity e ON e.id = p.legal_entity_id \
         WHERE p.id = $1",
    )
    .bind(project)
    .fetch_optional(&mut *db)
    .await?
    .flatten();
    if let Some(code) = code.filter(|code| !code.is_empty()) {
        if code.contains(['%', '_', '\\']) {
            return Err(Stop::Forward("an entity code the pattern of Python reads another way"));
        }
        prefix = format!("{code}-{prefix}");
    }
    let last: Option<String> = sqlx::query_scalar(
        "SELECT max(invoice_number) FROM oe_finance_invoice \
         WHERE project_id = $1 AND invoice_direction = $2 AND invoice_number LIKE $3",
    )
    .bind(project)
    .bind(direction)
    .bind(format!("{prefix}-%"))
    .fetch_one(db)
    .await?;
    let next = match last {
        None => 1,
        Some(last) => {
            let suffix = last.rsplit('-').next().unwrap_or_default();
            if suffix.len() > 15 || suffix.is_empty() || !suffix.bytes().all(|b| b.is_ascii_digit()) {
                return Err(Stop::Forward("a number whose end Python reads its own way"));
            }
            suffix.parse::<u64>().map_err(|_| Stop::Forward("a number too long"))? + 1
        }
    };
    Ok(format!("{prefix}-{next:03}"))
}
