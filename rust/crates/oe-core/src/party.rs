//! The person or company behind an id that a register keeps as text.

use std::collections::HashMap;

use sqlx::PgPool;

use crate::{
    Stop,
    text::{guid, is_id, py_strip},
};

const PARTIES: &str = "\
    SELECT w.id, c.company_name, c.legal_name, c.first_name, c.last_name, u.full_name, u.email \
      FROM unnest($1::text[]) AS w(id) \
      LEFT JOIN oe_contacts_contact c ON c.id = w.id \
      LEFT JOIN oe_users_user u ON u.id = w.id";

#[derive(sqlx::FromRow)]
struct Party {
    id: String,
    company_name: Option<String>,
    legal_name: Option<String>,
    first_name: Option<String>,
    last_name: Option<String>,
    full_name: Option<String>,
    email: Option<String>,
}

impl Party {
    /// A contact before a user; the company, then the person, then the registered name.
    fn name(&self) -> Option<String> {
        let part = |text: &Option<String>| Some(py_strip(text.as_deref()?).to_owned()).filter(|text| !text.is_empty());
        let person: Vec<String> = [&self.first_name, &self.last_name].into_iter().filter_map(part).collect();
        part(&self.company_name)
            .or_else(|| Some(person.join(" ")).filter(|text| !text.is_empty()))
            .or_else(|| part(&self.legal_name))
            .or_else(|| part(&self.full_name))
            .or_else(|| part(&self.email))
    }
}

/// The names of the ids among the stored values. A typed name, a blank and an unknown id are not in it.
pub async fn names<'a>(pool: &PgPool, values: impl Iterator<Item = &'a str>) -> Result<HashMap<String, String>, Stop> {
    let mut wanted: Vec<&str> = Vec::new();
    for value in values {
        if is_id(value) {
            wanted.push(value);
        } else if is_id(py_strip(value)) || guid(py_strip(value).to_owned()).is_err() {
            return Err(Stop::Forward("a person's id in another form"));
        }
    }
    if wanted.is_empty() {
        return Ok(HashMap::new());
    }
    wanted.sort_unstable();
    wanted.dedup();
    let rows: Vec<Party> = sqlx::query_as(PARTIES).bind(wanted).fetch_all(pool).await?;
    Ok(rows.into_iter().filter_map(|row| Some((row.name()?, row.id))).map(|(name, id)| (id, name)).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_contact_before_a_user() {
        let text = |value: &str| Some(value.to_owned());
        let mut party = Party {
            id: String::new(),
            company_name: text(" Bau AG "),
            legal_name: text("Bau Aktiengesellschaft"),
            first_name: text(" Ada "),
            last_name: text("  "),
            full_name: text("A. L."),
            email: text("a@b.c"),
        };
        assert_eq!(party.name().as_deref(), Some("Bau AG"));
        party.company_name = text(" ");
        assert_eq!(party.name().as_deref(), Some("Ada"));
        party.first_name = None;
        assert_eq!(party.name().as_deref(), Some("Bau Aktiengesellschaft"));
        party.legal_name = None;
        assert_eq!(party.name().as_deref(), Some("A. L."));
        party.full_name = text("");
        assert_eq!(party.name().as_deref(), Some("a@b.c"));
        party.email = None;
        assert_eq!(party.name(), None);
    }
}
