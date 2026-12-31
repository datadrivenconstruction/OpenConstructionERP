//! The drawings of a project that are issued. What lies on their pages stays with Python.

use std::collections::HashMap;

use oe_core::{
    Access, Ctx, Module, Outcome, Principal, Reply, Rule, State, ask,
    stored::{Id, failed},
    text::py_strip,
};
use serde::Serialize;

pub fn routes(module: Module) -> Module {
    let of_project = Access::Project { permission: Some("plan_room.read"), rule: Rule::Shared };
    module
        .get("list_drawings", "/api/v1/plan-room/projects/{project_id}/drawings/", of_project, State::On, drawings)
        .reading(|ctx| ask::flag(ctx, "include_superseded").map(drop))
}

#[derive(sqlx::FromRow)]
struct Document {
    id: Id,
    name: String,
    mime_type: String,
    cde_state: Option<String>,
    revision_code: Option<String>,
    drawing_number: Option<String>,
    is_current_revision: Option<bool>,
    parent_document_id: Option<Id>,
    discipline: Option<String>,
}

impl Document {
    /// The type of the file decides, and only without one its name.
    fn is_pdf(&self) -> bool {
        let mime = py_strip(&self.mime_type).to_lowercase();
        if mime.is_empty() {
            py_strip(&self.name).to_lowercase().ends_with(".pdf")
        } else {
            mime == "application/pdf" || mime == "application/x-pdf"
        }
    }

    fn superseded(&self) -> bool {
        self.is_current_revision == Some(false)
    }

    /// The first document of the chain of revisions.
    fn root(&self) -> &str {
        &self.parent_document_id.as_ref().unwrap_or(&self.id).0
    }
}

#[derive(Serialize)]
struct Drawing {
    id: Id,
    filename: String,
    revision_code: Option<String>,
    drawing_number: Option<String>,
    discipline: Option<String>,
    cde_state: Option<String>,
    is_current_revision: bool,
    current_document_id: Option<String>,
}

#[derive(Serialize)]
struct Drawings {
    items: Vec<Drawing>,
    superseded_hidden: usize,
}

fn issued(documents: Vec<Document>, with_superseded: bool) -> Drawings {
    let mut current: HashMap<String, String> = HashMap::new();
    for document in documents.iter().filter(|document| !document.superseded()) {
        current.insert(document.root().to_owned(), document.id.0.clone());
    }
    let mut answer = Drawings { items: Vec::new(), superseded_hidden: 0 };
    for document in documents {
        let superseded = document.superseded();
        if !superseded && matches!(document.cde_state.as_deref(), Some("wip" | "archived")) {
            continue;
        }
        if superseded && !with_superseded {
            answer.superseded_hidden += 1;
            continue;
        }
        let current_document_id = if superseded { current.get(document.root()).cloned() } else { None };
        answer.items.push(Drawing {
            id: document.id,
            filename: document.name,
            revision_code: document.revision_code,
            drawing_number: document.drawing_number,
            discipline: document.discipline,
            cde_state: document.cde_state,
            is_current_revision: !superseded,
            current_document_id,
        });
    }
    answer
}

async fn drawings(ctx: Ctx, _: Principal) -> Outcome {
    let with_superseded = ask::flag(&ctx, "include_superseded")?.unwrap_or(false);
    let mut documents: Vec<Document> = sqlx::query_as(
        "SELECT t.id, t.name, t.mime_type, t.cde_state, t.revision_code, t.drawing_number, t.is_current_revision, \
         t.parent_document_id, t.discipline FROM oe_documents_document t WHERE t.project_id = $1 ORDER BY t.name",
    )
    .bind(ctx.project()?)
    .fetch_all(&ctx.pool)
    .await
    .map_err(failed)?;
    documents.retain(Document::is_pdf);
    Reply::json(&issued(documents, with_superseded))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn document(id: &str, parent: Option<&str>, current: Option<bool>, state: Option<&str>) -> Document {
        Document {
            id: Id(id.into()),
            name: format!("{id}.PDF "),
            mime_type: String::new(),
            cde_state: state.map(Into::into),
            revision_code: None,
            drawing_number: None,
            is_current_revision: current,
            parent_document_id: parent.map(|parent| Id(parent.into())),
            discipline: None,
        }
    }

    #[test]
    fn earlier_revisions_name_the_current_one() {
        let chain = || {
            vec![
                document("a", None, Some(false), Some("archived")),
                document("b", Some("a"), None, Some("published")),
                document("c", None, Some(true), Some("wip")),
            ]
        };
        assert!(chain().iter().all(Document::is_pdf));
        let short = issued(chain(), false);
        assert_eq!((short.items.len(), short.superseded_hidden), (1, 1));
        let long = issued(chain(), true);
        assert_eq!(long.items.len(), 2);
        assert_eq!(long.items[0].current_document_id.as_deref(), Some("b"));
        assert_eq!(long.superseded_hidden, 0);
    }
}
