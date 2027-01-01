//! What the running Python server states about itself: the permission matrix, the ids of its
//! signing keys and the settings both servers have to agree on.
//!
//! Nothing about the matrix is known here. Without an export that certainly describes the
//! running server, Python decides.

use std::{
    collections::HashMap,
    fs::Metadata,
    path::{Path, PathBuf},
    sync::{Arc, LazyLock, Mutex},
    time::{Duration, SystemTime, UNIX_EPOCH},
};

use http::StatusCode;
use serde::Deserialize;

use crate::{Refusal, Stop, files::Storage};

/// The layout of the export this server understands.
const VERSION: u32 = 1;
/// Two writes in quick succession can leave the same time and length, so a file this young is
/// read again on every use.
const YOUNG: Duration = Duration::from_secs(2);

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

/// Whether a stored role is the one a step asks for, or stands at least as high. A name neither side
/// knows satisfies nothing but itself.
#[must_use]
pub fn meets(role: &str, wanted: &str) -> bool {
    let [role, wanted] = [role, wanted].map(|name| crate::text::py_strip(name).to_lowercase());
    let ranks = Role::parse(&role).zip(Role::parse(&wanted));
    (!role.is_empty() && role == wanted) || ranks.is_some_and(|(role, wanted)| role.rank() >= wanted.rank())
}

/// Python's refusals by language. A test holds them equal to its catalogues.
static ROLE_REQUIRED: LazyLock<HashMap<String, String>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("role_required.json")).expect("role_required.json is checked by a test")
});

/// Let administrators pass, those by title as well.
pub fn admin(role: &str, language: &str) -> Result<(), Stop> {
    at_least(role, Role::Admin, "admin", language)
}

/// Python's `RequireRole("manager")`.
pub fn manager(role: &str, language: &str) -> Result<(), Stop> {
    at_least(role, Role::Manager, "manager", language)
}

fn at_least(role: &str, needed: Role, name: &str, language: &str) -> Result<(), Stop> {
    if Role::parse(role).is_some_and(|held| held.rank() >= needed.rank()) {
        return Ok(());
    }
    let text = ROLE_REQUIRED.get(language).ok_or(Stop::Forward("a refusal in a language not known here"))?;
    Err(Refusal::new(StatusCode::FORBIDDEN, text.replace("{role}", name)).into())
}

/// The file as Python writes it, see `backend/app/core/permission_export.py`.
#[derive(Deserialize)]
struct File {
    version: u32,
    #[serde(default)]
    app_version: String,
    fingerprint: String,
    overrides_mtime_ns: Option<u128>,
    permissions: HashMap<String, String>,
    key_ids: Vec<String>,
    settings: Stated,
    /// Absent until Python has hashed them.
    #[serde(default)]
    registries: Option<HashMap<String, String>>,
    #[serde(default)]
    active_pack: Option<String>,
    #[serde(default)]
    rule_sets: Vec<String>,
}

/// Settings of the Python server.
#[derive(Debug, Deserialize)]
pub struct Stated {
    pub jwt_algorithm: String,
    pub row_level_security: bool,
    pub demo_read_only: bool,
    pub trusted_proxies: String,
    /// `demo_heavy_disabled()`: the public demo converts no models. Absent when it is not told.
    #[serde(default)]
    pub heavy_disabled: Option<bool>,
    /// Where files are, see [`crate::files`].
    #[serde(default)]
    pub storage: Option<Storage>,
}

/// The content of a file that describes the running server.
pub struct Export {
    /// The release that runs. Empty when it is not told.
    pub app_version: String,
    fingerprint: String,
    overrides: Option<u128>,
    minimum: HashMap<String, Role>,
    pub key_ids: Vec<String>,
    pub settings: Stated,
    /// The digests of what Python ships in its code, see [`crate::registry`].
    pub registries: Option<HashMap<String, String>>,
    /// Only told together with the registries, see [`Export::active_pack`].
    active_pack: Option<String>,
    rule_sets: Vec<String>,
}

impl Export {
    /// The slug of the country pack that is applied to this installation.
    pub fn active_pack(&self) -> Result<Option<&str>, Stop> {
        match &self.registries {
            Some(_) => Ok(self.active_pack.as_deref()),
            None => Err(Stop::Forward("Python has not told the active pack yet")),
        }
    }

    /// Whether the server runs the rules of this set as its code has them: none added by a country
    /// pack or a module, none replaced, none switched off. Only then are they known here.
    pub fn runs_as_shipped(&self, rule_set: &str) -> Result<(), Stop> {
        if self.rule_sets.iter().any(|known| known == rule_set) {
            return Ok(());
        }
        Err(Stop::Forward("a rule set that Python has not told to be the shipped one"))
    }

    fn read(path: &Path) -> Option<Self> {
        let file: File = serde_json::from_slice(&std::fs::read(path).ok()?).ok()?;
        let minimum = file.permissions.into_iter().map(|(key, role)| Some((key, Role::exact(&role)?)));
        let minimum = minimum.collect::<Option<_>>()?;
        let known = file.version == VERSION;
        known.then_some(Self {
            app_version: file.app_version,
            fingerprint: file.fingerprint,
            overrides: file.overrides_mtime_ns,
            minimum,
            key_ids: file.key_ids,
            settings: file.settings,
            registries: file.registries,
            active_pack: file.active_pack,
            rule_sets: file.rule_sets,
        })
    }

    /// A server that states these registries and nothing else.
    #[cfg(test)]
    pub(crate) fn stating(registries: HashMap<String, String>) -> Self {
        Self {
            app_version: String::new(),
            fingerprint: String::new(),
            overrides: None,
            minimum: HashMap::new(),
            key_ids: Vec::new(),
            settings: Stated {
                jwt_algorithm: String::new(),
                row_level_security: false,
                demo_read_only: false,
                trusted_proxies: String::new(),
                heavy_disabled: None,
                storage: None,
            },
            registries: Some(registries),
            active_pack: None,
            rule_sets: Vec::new(),
        }
    }
}

/// The exported file.
pub struct Matrix {
    /// The export and the stored edits it was made from.
    files: Option<(PathBuf, PathBuf)>,
    held: Mutex<Option<(SystemTime, u64, Arc<Export>)>>,
}

const NONE: Stop = Stop::Forward("there is no readable permission export");

fn changed_ns(meta: &Metadata) -> Option<u128> {
    Some(meta.modified().ok()?.duration_since(UNIX_EPOCH).ok()?.as_nanos())
}

impl Matrix {
    /// `state_dir` is where Python keeps `permission_overrides.json`.
    #[must_use]
    pub fn new(state_dir: Option<&Path>) -> Self {
        let files = state_dir.map(|dir| (dir.join("permission_registry.json"), dir.join("permission_overrides.json")));
        Self { files, held: Mutex::default() }
    }

    /// The export, if it is that of the server which states the fingerprint `running`.
    pub fn current(&self, running: Option<&str>) -> Result<Arc<Export>, Stop> {
        let (path, _) = self.files.as_ref().ok_or(NONE)?;
        let meta = std::fs::metadata(path).map_err(|_| NONE)?;
        let changed = meta.modified().map_err(|_| NONE)?;
        let mut held = self.held.lock().map_err(|_| NONE)?;
        let same = held.as_ref().is_some_and(|(at, length, _)| (*at, *length) == (changed, meta.len()));
        if !same || changed.elapsed().map_or(true, |age| age < YOUNG) {
            *held = Export::read(path).map(|export| (changed, meta.len(), Arc::new(export)));
        }
        let (_, _, export) = held.as_ref().ok_or(NONE)?;
        if running != Some(export.fingerprint.as_str()) {
            return Err(Stop::Forward("the permission export is not that of the running server"));
        }
        Ok(export.clone())
    }

    fn minimum(&self, export: &Export, permission: &str) -> Result<Role, Stop> {
        let (_, overrides) = self.files.as_ref().ok_or(NONE)?;
        let stored = match std::fs::metadata(overrides) {
            Ok(meta) => Some(changed_ns(&meta).ok_or(NONE)?),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => None,
            Err(_) => return Err(NONE),
        };
        if stored != export.overrides {
            return Err(Stop::Forward("the stored permission edits are not those of the export"));
        }
        export.minimum.get(permission).copied().ok_or(Stop::Forward("a permission the export does not list"))
    }

    /// Whether `role` holds `permission`.
    pub fn check(&self, export: &Export, role: &str, permission: &str) -> Result<(), Stop> {
        if role == "admin" {
            return Ok(());
        }
        let minimum = self.minimum(export, permission)?;
        let held = Role::parse(role);
        if held.is_some_and(|held| held == Role::Admin || held.rank() >= minimum.rank()) {
            return Ok(());
        }
        if export.settings.demo_read_only {
            return Err(Stop::Forward("a read-only demo grants some reads beyond the matrix"));
        }
        Err(Refusal::new(StatusCode::FORBIDDEN, format!("Missing permission: {permission}")).into())
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    struct Dir(PathBuf);

    impl Dir {
        fn new() -> Self {
            let dir = std::env::temp_dir().join(format!("oe-matrix-{}", uuid::Uuid::new_v4()));
            std::fs::create_dir_all(&dir).unwrap();
            Self(dir)
        }

        fn export(&self, minimum: &str, version: u32) {
            self.export_as(minimum, version, false);
        }

        fn export_as(&self, minimum: &str, version: u32, demo: bool) {
            let overrides = std::fs::metadata(self.0.join("permission_overrides.json")).ok();
            let file = json!({
                "version": version,
                "fingerprint": "1.2.3",
                "overrides_mtime_ns": overrides.map(|meta| u64::try_from(changed_ns(&meta).unwrap()).unwrap()),
                "permissions": {"costs.read": minimum},
                "key_ids": ["a"],
                "settings": {
                    "jwt_algorithm": "HS256", "row_level_security": false,
                    "demo_read_only": demo, "trusted_proxies": "127.0.0.1",
                },
            });
            std::fs::write(self.0.join("permission_registry.json"), file.to_string()).unwrap();
        }

        fn matrix(&self) -> Matrix {
            Matrix::new(Some(&self.0))
        }
    }

    impl Drop for Dir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    /// `None` when it is left to Python.
    fn ask(matrix: &Matrix, role: &str, permission: &str, running: &str) -> Option<bool> {
        let export = matrix.current(Some(running)).ok()?;
        match matrix.check(&export, role, permission) {
            Ok(()) => Some(true),
            Err(Stop::Refuse(refusal)) => {
                assert_eq!(refusal.detail, format!("Missing permission: {permission}"));
                Some(false)
            }
            Err(Stop::Forward(_)) => None,
        }
    }

    #[test]
    fn a_step_for_a_role() {
        for (role, wanted) in [("manager", "Editor "), ("qs", "editor"), ("owner", "admin"), ("cook", "cook")] {
            assert!(meets(role, wanted), "{role} for {wanted}");
        }
        for (role, wanted) in [("viewer", "manager"), ("cook", "viewer"), ("admin", "cook"), ("", "")] {
            assert!(!meets(role, wanted), "{role} for {wanted}");
        }
    }

    #[test]
    fn ranks_and_titles() {
        let dir = Dir::new();
        dir.export("editor", 1);
        let matrix = dir.matrix();
        let ask = |role| ask(&matrix, role, "costs.read", "1.2.3");
        for role in ["editor", " Estimator ", "manager", "admin", "owner"] {
            assert_eq!(ask(role), Some(true), "{role}");
        }
        for role in ["viewer", "site_inspector", "site_foreman", "field_worker", "nobody"] {
            assert_eq!(ask(role), Some(false), "{role}");
        }
        dir.export("viewer", 1);
        assert_eq!(ask("viewer"), Some(true));
        assert_eq!(ask("site_foreman"), Some(false));
    }

    #[test]
    fn a_doubtful_export_is_left_to_python() {
        let dir = Dir::new();
        let matrix = dir.matrix();
        let ask = |permission, running| ask(&matrix, "manager", permission, running);
        assert_eq!(ask("costs.read", "1.2.3"), None);
        dir.export("viewer", 1);
        assert_eq!(ask("costs.read", "1.2.3"), Some(true));
        assert_eq!(ask("costs.read", "1.2.4"), None);
        assert_eq!(ask("costs.write", "1.2.3"), None);
        std::fs::write(dir.0.join("permission_overrides.json"), "{}").unwrap();
        assert_eq!(ask("costs.read", "1.2.3"), None);
        dir.export("viewer", 1);
        assert_eq!(ask("costs.read", "1.2.3"), Some(true));
        std::fs::remove_file(dir.0.join("permission_overrides.json")).unwrap();
        assert_eq!(ask("costs.read", "1.2.3"), None);
        dir.export("viewer", 2);
        assert_eq!(ask("costs.read", "1.2.3"), None);
        dir.export("captain", 1);
        assert_eq!(ask("costs.read", "1.2.3"), None);
        std::fs::write(dir.0.join("permission_registry.json"), "{").unwrap();
        assert_eq!(ask("costs.read", "1.2.3"), None);
    }

    #[test]
    fn only_shipped_rules_are_run() {
        let mut export = Export::stating(HashMap::new());
        assert!(export.runs_as_shipped("accommodation").is_err());
        export.rule_sets.push("accommodation".to_owned());
        assert!(export.runs_as_shipped("accommodation").is_ok());
        assert!(export.runs_as_shipped("temporary_works").is_err());
    }

    #[test]
    fn administrators() {
        assert!(admin("admin", "en").is_ok());
        assert!(admin(" Owner ", "en").is_ok());
        for role in ["manager", "nobody", ""] {
            assert!(matches!(admin(role, "de"), Err(Stop::Refuse(_))), "{role}");
        }
        assert!(manager("manager", "en").is_ok() && manager("admin", "en").is_ok());
        assert!(matches!(manager("estimator", "de"), Err(Stop::Refuse(_))));
        let dir = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../backend/app/core/validation/messages/");
        for language in crate::language::SUPPORTED {
            let python: serde_json::Value =
                serde_json::from_str(&std::fs::read_to_string(format!("{dir}{language}.json")).unwrap()).unwrap();
            assert_eq!(python["errors"]["role_required"], ROLE_REQUIRED[*language], "{language}");
        }
    }

    #[test]
    fn a_demo_refusal_is_left_to_python() {
        let dir = Dir::new();
        dir.export_as("admin", 1, true);
        assert_eq!(ask(&dir.matrix(), "viewer", "costs.read", "1.2.3"), None);
    }
}
