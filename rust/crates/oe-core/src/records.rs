//! Records of other modules that a row or a body names.
//!
//! A record of another project counts as missing, as in Python, so that no answer tells that it is
//! on file. Nothing here changes anything.

use std::collections::HashSet;

use sqlx::PgExecutor;

use crate::{
    Stop,
    text::{guid, is_id},
};

/// What a record is, which says where its project stands.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Document,
    FileVersion,
    BimModel,
    /// A revision of an information container, filed under the project of the container.
    CdeRevision,
}

impl Kind {
    /// The ids among `$2` that are on file in the project `$1`.
    const fn sql(self) -> &'static str {
        match self {
            Self::Document => "SELECT id FROM oe_documents_document WHERE project_id = $1 AND id = ANY($2)",
            Self::FileVersion => "SELECT id FROM oe_file_version WHERE project_id = $1 AND id = ANY($2)",
            Self::BimModel => "SELECT id FROM oe_bim_model WHERE project_id = $1 AND id = ANY($2)",
            Self::CdeRevision => {
                "SELECT r.id FROM oe_cde_revision r JOIN oe_cde_container c ON c.id = r.container_id \
                 WHERE c.project_id = $1 AND r.id = ANY($2)"
            }
        }
    }
}

/// The ids worth a query. A text that is no id names no record; one in another spelling is Python's.
fn readable<'i>(ids: &[&'i str]) -> Result<Vec<&'i str>, Stop> {
    for id in ids {
        guid((*id).to_owned())?;
    }
    Ok(ids.iter().copied().filter(|id| is_id(id)).collect())
}

/// Those of the ids that name nothing in the project, in the order and as often as they were given.
pub async fn missing<'i>(
    db: impl PgExecutor<'_>,
    project: &str,
    kind: Kind,
    ids: &[&'i str],
) -> Result<Vec<&'i str>, Stop> {
    let known = readable(ids)?;
    let found: HashSet<String> = if known.is_empty() {
        HashSet::new()
    } else {
        let rows: Vec<String> = sqlx::query_scalar(kind.sql()).bind(project).bind(known).fetch_all(db).await?;
        rows.into_iter().collect()
    };
    Ok(ids.iter().copied().filter(|id| !found.contains(*id)).collect())
}

/// Whether the project has the record.
pub async fn exists(db: impl PgExecutor<'_>, project: &str, kind: Kind, id: &str) -> Result<bool, Stop> {
    Ok(missing(db, project, kind, &[id]).await?.is_empty())
}

#[cfg(test)]
mod tests {
    use super::*;

    const ID: &str = "7a2e0000-0000-4000-800c-0000000000ab";

    #[test]
    fn only_ids_are_looked_up() {
        assert_eq!(readable(&[ID, "", "sheet 1", ID]).unwrap(), [ID, ID]);
        assert!(readable(&[]).unwrap().is_empty());
    }

    #[test]
    fn another_spelling_of_an_id_is_left_to_python() {
        for id in [ID.to_uppercase(), ID.replace('-', ""), format!("{{{ID}}}"), format!("urn:uuid:{ID}")] {
            assert!(readable(&[&id]).is_err(), "{id}");
        }
    }
}
