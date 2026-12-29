//! Settings, read from the same variables as the Python server.

use std::{collections::HashMap, path::PathBuf, str::FromStr, time::Duration};

use sqlx::postgres::{PgConnectOptions, PgPool, PgPoolOptions, PgSslMode};

use crate::{auth::KeyRing, net::TrustedProxies, permissions::Matrix};

/// Published secrets that Python never signs with. A test holds this list equal to Python's.
const WEAK_SECRETS: &[&str] =
    &["openestimate-local-dev-key", "change-me", "change-me-in-production", "secret", "jwt-secret"];

/// Variables by upper-case name.
pub struct Env {
    process: HashMap<String, String>,
    file: HashMap<String, String>,
}

impl Env {
    /// The process environment plus, when `OE_RUST_ENV_FILE` names one, a `.env` file.
    pub fn load() -> Result<Self, String> {
        let process: HashMap<String, String> = std::env::vars_os()
            .filter_map(|(k, v)| Some((k.to_str()?.to_uppercase(), v.into_string().ok()?)))
            .collect();
        let file = match process.get("OE_RUST_ENV_FILE").filter(|path| !path.is_empty()) {
            None => HashMap::new(),
            Some(path) => {
                parse_env_file(&std::fs::read_to_string(path).map_err(|e| format!("OE_RUST_ENV_FILE {path}: {e}"))?)
            }
        };
        Ok(Self { process, file })
    }

    /// Exactly these variables, for tests.
    #[must_use]
    pub fn from_pairs(entries: &[(&str, &str)]) -> Self {
        let process = entries.iter().map(|(k, v)| ((*k).to_owned(), (*v).to_owned())).collect();
        Self { process, file: HashMap::new() }
    }

    /// A setting of the Python server: the bare name, then `OE_` in front, then the file.
    fn shared(&self, name: &str) -> Option<&str> {
        self.process
            .get(name)
            .or_else(|| self.process.get(&format!("OE_{name}")))
            .or_else(|| self.file.get(name))
            .map(String::as_str)
    }

    /// A setting of this server. An empty value counts as not set.
    fn own(&self, name: &str) -> Option<&str> {
        self.process.get(name).or_else(|| self.file.get(name)).map(|v| v.trim()).filter(|v| !v.is_empty())
    }

    /// Anything but a clear "no" counts as switched on: each flag read here only narrows what
    /// this server answers itself.
    fn flag(&self, name: &str) -> bool {
        self.shared(name).is_some_and(|value| {
            !matches!(value.trim().to_lowercase().as_str(), "" | "0" | "false" | "no" | "off" | "f" | "n")
        })
    }
}

fn parse_env_file(text: &str) -> HashMap<String, String> {
    let entries = text.lines().filter_map(|line| {
        let line = line.trim();
        let line = line.strip_prefix("export ").unwrap_or(line);
        if line.starts_with('#') {
            return None;
        }
        let (name, value) = line.split_once('=')?;
        let value = value.trim();
        let value = match value.chars().next() {
            Some(quote @ ('"' | '\'')) => value[1..].split(quote).next().unwrap_or_default(),
            _ => value.split(" #").next().unwrap_or_default().trim_end(),
        };
        Some((name.trim().to_uppercase(), value.to_owned()))
    });
    entries.collect()
}

/// Which routes run here, by configuration.
#[derive(Debug, Clone, Default)]
pub struct Switches {
    pub on: Vec<String>,
    pub off: Vec<String>,
}

impl Switches {
    #[must_use]
    pub fn load(env: &Env) -> Self {
        let list = |name| {
            let raw = env.own(name).unwrap_or_default();
            raw.split(',').map(str::trim).filter(|v| !v.is_empty()).map(str::to_owned).collect()
        };
        Self { on: list("OE_RUST_ON"), off: list("OE_RUST_OFF") }
    }
}

pub struct Settings {
    pub listen: String,
    /// `host:port` of the Python server.
    pub upstream: String,
    /// Say in a response header which server answered. For the comparison only.
    pub mark: bool,
    pub database: Option<PgConnectOptions>,
    pub pool_size: u32,
    pub keys: KeyRing,
    pub trusted: TrustedProxies,
    pub row_level_security: bool,
    pub demo_read_only: bool,
    pub matrix: Matrix,
}

impl Settings {
    pub fn load(env: &Env) -> Result<Self, String> {
        let upstream = env.own("OE_RUST_UPSTREAM").unwrap_or("http://127.0.0.1:8000");
        let upstream = upstream
            .strip_prefix("http://")
            .map(|rest| rest.trim_end_matches('/'))
            .filter(|rest| !rest.is_empty() && !rest.contains('/'))
            .ok_or("OE_RUST_UPSTREAM must look like http://127.0.0.1:8000")?;
        let pool_size = match env.own("OE_RUST_DB_POOL") {
            None => 8,
            Some(raw) => raw.parse().ok().filter(|n| *n > 0).ok_or("OE_RUST_DB_POOL must be a positive number")?,
        };
        let data_dir = data_dir(env);
        Ok(Self {
            listen: env.own("OE_RUST_LISTEN").unwrap_or("127.0.0.1:8090").to_owned(),
            upstream: upstream.to_owned(),
            mark: env.own("OE_RUST_MARK").is_some_and(|v| v == "1"),
            database: database(env)?,
            pool_size,
            keys: key_ring(env, data_dir),
            trusted: TrustedProxies::parse(env.shared("TRUSTED_PROXIES")),
            row_level_security: env.flag("RLS_ENFORCE"),
            demo_read_only: env.flag("DEMO_READ_ONLY"),
            matrix: Matrix::new(state_dir(env).as_deref()),
        })
    }

    /// The pool. It connects on first use, so a database that starts late is not an error.
    #[must_use]
    pub fn pool(&self) -> Option<PgPool> {
        let options = self.database.clone()?;
        Some(
            PgPoolOptions::new()
                .max_connections(self.pool_size)
                .acquire_timeout(Duration::from_secs(5))
                .idle_timeout(Duration::from_secs(300))
                .connect_lazy_with(options),
        )
    }
}

/// Where Python keeps its signing secret.
fn data_dir(env: &Env) -> Option<PathBuf> {
    directory(env, &["OE_DATA_DIR", "DATA_DIR", "OE_CLI_DATA_DIR"])
}

/// Where Python keeps its permission files: the directory of the command line does not count, and
/// `~` does.
fn state_dir(env: &Env) -> Option<PathBuf> {
    let dir = directory(env, &["OE_DATA_DIR", "DATA_DIR"])?;
    match dir.strip_prefix("~") {
        Ok(rest) => Some(std::env::home_dir()?.join(rest)),
        Err(_) => Some(dir),
    }
}

fn directory(env: &Env, names: &[&str]) -> Option<PathBuf> {
    let set = names.iter().find_map(|name| env.process.get(*name).map(|v| v.trim()).filter(|v| !v.is_empty()));
    set.map(PathBuf::from).or_else(|| std::env::home_dir().map(|home| home.join(".openestimate")))
}

fn key_ring(env: &Env, data_dir: Option<PathBuf>) -> KeyRing {
    let algorithm = env.shared("JWT_ALGORITHM").unwrap_or("HS256");
    let current = env.shared("JWT_SECRET").unwrap_or_default();
    // Python replaces a published or short secret by one it keeps in the data directory.
    let usable = !WEAK_SECRETS.contains(&current) && current.chars().count() >= 32;
    let previous = env.shared("JWT_PREVIOUS_SECRETS").unwrap_or_default();
    KeyRing::new(algorithm, usable.then_some(current), previous, data_dir.map(|dir| dir.join(".jwt-secret")))
}

fn database(env: &Env) -> Result<Option<PgConnectOptions>, String> {
    let whole = env.shared("DATABASE_URL").map(str::trim).filter(|url| !url.is_empty());
    let options = if let Some(url) = whole {
        let (scheme, rest) = url.split_once("://").ok_or("DATABASE_URL is not a URL")?;
        if !scheme.to_lowercase().starts_with("postgres") {
            return Err("DATABASE_URL must point at PostgreSQL".into());
        }
        // The Python driver spells it `ssl`; the values are the same.
        let rest = rest.replace("?ssl=", "?sslmode=").replace("&ssl=", "&sslmode=");
        PgConnectOptions::from_str(&format!("postgresql://{rest}")).map_err(|_| "DATABASE_URL cannot be read")?
    } else if let Some(password) = env.process.get("OE_DB_PASSWORD").filter(|v| !v.is_empty()) {
        let part = |name: &str, default| env.process.get(name).cloned().unwrap_or_else(|| String::from(default));
        PgConnectOptions::new_without_pgpass()
            .host(&part("OE_DB_HOST", "postgres"))
            .port(part("OE_DB_PORT", "5432").parse().map_err(|_| "OE_DB_PORT must be a number")?)
            .username(&part("OE_DB_USER", "oe"))
            .password(password)
            .database(&part("OE_DB_NAME", "openestimate"))
    } else {
        return Ok(None);
    };
    let local = matches!(options.get_host(), "localhost" | "127.0.0.1" | "::1" | "[::1]");
    let options = if local { options.ssl_mode(PgSslMode::Disable) } else { options };
    // Only reads are ported. PostgreSQL holds this server to that until writes are.
    Ok(Some(options.application_name("oe-server").options([("default_transaction_read_only", "on")])))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env(entries: &[(&str, &str)]) -> Env {
        Env::from_pairs(entries)
    }

    #[test]
    fn bare_names_win_over_prefixed_ones() {
        let both = env(&[("RLS_ENFORCE", "false"), ("OE_RLS_ENFORCE", "true")]);
        assert!(!both.flag("RLS_ENFORCE"));
        assert!(env(&[("OE_RLS_ENFORCE", "1")]).flag("RLS_ENFORCE"));
        assert!(env(&[("RLS_ENFORCE", "maybe")]).flag("RLS_ENFORCE"));
    }

    #[test]
    fn reads_the_database_urls_python_accepts() {
        for url in ["postgresql+asyncpg://u:p@db:6543/erp", "postgres://u:p@db:6543/erp?ssl=require"] {
            let options = database(&env(&[("DATABASE_URL", url)])).unwrap().unwrap();
            assert_eq!((options.get_host(), options.get_port(), options.get_database()), ("db", 6543, Some("erp")));
        }
        let parts = env(&[("OE_DB_PASSWORD", "p@ss:/w"), ("OE_DB_HOST", "db")]);
        assert_eq!(database(&parts).unwrap().unwrap().get_host(), "db");
        assert!(database(&env(&[])).unwrap().is_none());
        assert!(database(&env(&[("DATABASE_URL", "sqlite:///x.db")])).is_err());
    }

    #[test]
    fn the_permission_files_are_not_beside_the_secret_of_the_command_line() {
        let home = std::env::home_dir().unwrap();
        let cli = env(&[("OE_CLI_DATA_DIR", "/cli")]);
        assert_eq!(data_dir(&cli), Some("/cli".into()));
        assert_eq!(state_dir(&cli), Some(home.join(".openestimate")));
        assert_eq!(state_dir(&env(&[("OE_DATA_DIR", " "), ("DATA_DIR", "/data")])), Some("/data".into()));
        assert_eq!(state_dir(&env(&[("OE_DATA_DIR", "~/x")])), Some(home.join("x")));
    }

    #[test]
    fn weak_secrets_match_python() {
        let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../backend/app/config.py");
        let source = std::fs::read_to_string(path).unwrap();
        let list = source.split_once("_JWT_KNOWN_WEAK_SECRETS = frozenset(").unwrap().1.split_once('}').unwrap().0;
        let python: Vec<&str> = list.split('"').skip(1).step_by(2).collect();
        assert_eq!(python, WEAK_SECRETS);
    }

    #[test]
    fn reads_an_env_file() {
        let file = parse_env_file("# note\nexport A=1\nb = \"two # 2\"\nC=three # note\n\nJUNK");
        assert_eq!((file["A"].as_str(), file["B"].as_str(), file["C"].as_str()), ("1", "two # 2", "three"));
        assert_eq!(file.len(), 3);
    }
}
