//! Role checks. The matrix is Python's: a route states the permission and the default role the
//! Python module registers, and the administrator's stored edits are read from the same file.

use std::{
    collections::HashMap,
    path::PathBuf,
    sync::Mutex,
    time::{Duration, Instant, SystemTime},
};

use http::StatusCode;

use crate::{Refusal, Stop};

/// How often the stored edits are looked at again.
const RECHECK: Duration = Duration::from_secs(1);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    FieldWorker,
    SiteForeman,
    SiteInspector,
    Viewer,
    Editor,
    Manager,
    Admin,
}

impl Role {
    fn rank(self) -> i8 {
        match self {
            Self::FieldWorker => -2,
            Self::SiteForeman => -1,
            Self::SiteInspector | Self::Viewer => 0,
            Self::Editor => 1,
            Self::Manager => 2,
            Self::Admin => 3,
        }
    }

    fn exact(name: &str) -> Option<Self> {
        Some(match name {
            "field_worker" => Self::FieldWorker,
            "site_foreman" => Self::SiteForeman,
            "site_inspector" => Self::SiteInspector,
            "viewer" => Self::Viewer,
            "editor" => Self::Editor,
            "manager" => Self::Manager,
            "admin" => Self::Admin,
            _ => return None,
        })
    }

    /// A stored role name, including the industry titles that stand for one of the roles.
    #[must_use]
    pub fn parse(name: &str) -> Option<Self> {
        let key = crate::text::py_strip(name).to_lowercase();
        Self::exact(&key).or(match key.as_str() {
            "estimator" | "quantity_surveyor" | "qs" | "surveyor" | "user" => Some(Self::Editor),
            "superuser" | "owner" => Some(Self::Admin),
            "readonly" | "guest" => Some(Self::Viewer),
            _ => None,
        })
    }
}

#[derive(Default)]
struct Stored {
    looked: Option<Instant>,
    changed: Option<SystemTime>,
    /// `None` while the file exists but cannot be understood.
    edits: Option<HashMap<String, Role>>,
}

/// The stored edits of the permission matrix.
pub struct Matrix {
    file: Option<PathBuf>,
    stored: Mutex<Stored>,
}

const UNREADABLE: Stop = Stop::Forward("the stored permission matrix cannot be read");

impl Matrix {
    #[must_use]
    pub fn new(data_dir: Option<PathBuf>) -> Self {
        Self { file: data_dir.map(|dir| dir.join("permission_overrides.json")), stored: Mutex::default() }
    }

    fn edit(&self, permission: &str) -> Result<Option<Role>, Stop> {
        let file = self.file.as_ref().ok_or(UNREADABLE)?;
        let mut stored = self.stored.lock().map_err(|_| UNREADABLE)?;
        if stored.looked.is_none_or(|at| at.elapsed() >= RECHECK) {
            stored.looked = Some(Instant::now());
            match std::fs::metadata(file) {
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                    stored.changed = None;
                    stored.edits = Some(HashMap::new());
                }
                Err(_) => stored.edits = None,
                Ok(meta) => {
                    let changed = meta.modified().ok();
                    if stored.edits.is_none() || changed.is_none() || changed != stored.changed {
                        stored.changed = changed;
                        stored.edits = std::fs::read(file).ok().and_then(|bytes| {
                            let raw: HashMap<String, String> = serde_json::from_slice(&bytes).ok()?;
                            raw.into_iter().map(|(key, role)| Some((key, Role::exact(&role)?))).collect()
                        });
                    }
                }
            }
        }
        Ok(stored.edits.as_ref().ok_or(UNREADABLE)?.get(permission).copied())
    }

    /// Whether `role` holds `permission`, whose default minimum is `default`.
    pub fn check(&self, role: &str, permission: &str, default: Role, demo: bool) -> Result<(), Stop> {
        if role == "admin" {
            return Ok(());
        }
        let minimum = self.edit(permission)?.unwrap_or(default);
        let held = Role::parse(role);
        if held.is_some_and(|held| held == Role::Admin || held.rank() >= minimum.rank()) {
            return Ok(());
        }
        if demo {
            return Err(Stop::Forward("a read-only demo grants some reads beyond the matrix"));
        }
        Err(Refusal::new(StatusCode::FORBIDDEN, format!("Missing permission: {permission}")).into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn allowed(matrix: &Matrix, role: &str, minimum: Role) -> bool {
        match matrix.check(role, "costs.read", minimum, false) {
            Ok(()) => true,
            Err(Stop::Refuse(refusal)) => {
                assert_eq!(refusal.detail, "Missing permission: costs.read");
                false
            }
            Err(Stop::Forward(why)) => panic!("{why}"),
        }
    }

    #[test]
    fn ranks_and_titles() {
        let dir = std::env::temp_dir().join(format!("oe-matrix-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let matrix = Matrix::new(Some(dir.clone()));
        assert!(allowed(&matrix, "viewer", Role::Viewer));
        assert!(!allowed(&matrix, "viewer", Role::Editor));
        assert!(allowed(&matrix, " Estimator ", Role::Editor));
        assert!(allowed(&matrix, "owner", Role::Admin));
        assert!(!allowed(&matrix, "site_foreman", Role::Viewer));
        assert!(!allowed(&matrix, "nobody", Role::FieldWorker));

        std::fs::write(dir.join("permission_overrides.json"), r#"{"costs.read":"manager"}"#).unwrap();
        let edited = Matrix::new(Some(dir.clone()));
        assert!(!allowed(&edited, "editor", Role::Viewer));
        assert!(allowed(&edited, "manager", Role::Viewer));

        std::fs::write(dir.join("permission_overrides.json"), "{").unwrap();
        let broken = Matrix::new(Some(dir.clone()));
        assert!(matches!(broken.check("editor", "costs.read", Role::Viewer, false), Err(Stop::Forward(_))));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_demo_refusal_is_left_to_python() {
        let matrix = Matrix::new(Some(std::env::temp_dir().join("oe-matrix-none")));
        assert!(matches!(matrix.check("viewer", "x", Role::Admin, true), Err(Stop::Forward(_))));
    }
}
