//! Sign-in, checked in the order and with the answers of the Python server.
//!
//! A refusal is given here only when it is certain. Anything unusual, a key this server does
//! not know, a claim it does not check, a database error, is left to Python.

use std::{
    path::PathBuf,
    sync::Mutex,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use hmac::{Hmac, KeyInit, Mac};
use http::{HeaderMap, header::AUTHORIZATION};
use serde_json::{Map, Value};
use sha2::{Digest, Sha256, Sha384, Sha512};
use sqlx::PgPool;
use uuid::Uuid;

use crate::{Refusal, Stop, text::py_strip};

/// How often a missing secret file is looked for again.
const RELOAD: Duration = Duration::from_secs(5);
const MIN_SECRET: usize = 32;

/// The signed-in user of a request, from the database and not from the token.
#[derive(Debug, Clone)]
pub struct Principal {
    /// The user id in the form the tables store it.
    pub id: String,
    pub role: String,
    /// `users.metadata`.
    pub metadata: Value,
}

impl Principal {
    #[must_use]
    pub fn is_admin(&self) -> bool {
        self.role == "admin"
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Algorithm {
    Hs256,
    Hs384,
    Hs512,
}

#[derive(Clone)]
struct Key {
    id: String,
    secret: Vec<u8>,
}

impl Key {
    fn new(secret: &str) -> Self {
        let digest = Sha256::new().chain_update(b"oe-jwt-kid:v1:").chain_update(secret).finalize();
        let id = digest.iter().take(8).map(|byte| format!("{byte:02x}")).collect();
        Self { id, secret: secret.as_bytes().to_vec() }
    }
}

/// The secrets a token may be signed with. Has no `Debug`, so it cannot end up in a log.
pub struct KeyRing {
    name: String,
    algorithm: Option<Algorithm>,
    keys: Vec<Key>,
    /// Where Python keeps the current secret when none is configured.
    file: Option<PathBuf>,
    from_file: Mutex<(Option<Instant>, Option<Key>)>,
}

/// The claims this server relies on, after the signature was checked.
#[derive(Debug, PartialEq, Eq)]
struct Claims {
    subject: String,
    issued_at: Option<i64>,
    session: Option<String>,
    /// The `type` claim. Without one the token counts as an access token.
    kind: String,
}

impl KeyRing {
    /// `file` is only read when there is no `current` secret.
    #[must_use]
    pub fn new(algorithm: &str, current: Option<&str>, previous: &str, file: Option<PathBuf>) -> Self {
        let previous = previous.split(',').map(py_strip).filter(|secret| !secret.is_empty());
        Self {
            name: algorithm.to_owned(),
            algorithm: match algorithm {
                "HS256" => Some(Algorithm::Hs256),
                "HS384" => Some(Algorithm::Hs384),
                "HS512" => Some(Algorithm::Hs512),
                _ => None,
            },
            keys: current.into_iter().chain(previous).map(Key::new).collect(),
            file: file.filter(|_| current.is_none()),
            from_file: Mutex::default(),
        }
    }

    /// The configured algorithm.
    #[must_use]
    pub fn algorithm(&self) -> &str {
        &self.name
    }

    fn key(&self, id: &str) -> Option<Key> {
        if let Some(key) = self.keys.iter().find(|key| key.id == id) {
            return Some(key.clone());
        }
        let file = self.file.as_ref()?;
        let mut held = self.from_file.lock().ok()?;
        let known = held.1.as_ref().is_some_and(|key| key.id == id);
        if !known && held.0.is_none_or(|at| at.elapsed() >= RELOAD) {
            let text = std::fs::read_to_string(file).unwrap_or_default();
            let secret = py_strip(&text);
            *held = (Some(Instant::now()), (secret.chars().count() >= MIN_SECRET).then(|| Key::new(secret)));
        }
        held.1.clone().filter(|key| key.id == id)
    }

    /// Check a token of the shape the Python server issues. `now` is in Unix seconds.
    ///
    /// `known` are the ids of the keys Python accepts. Python answers 401 to any other.
    fn verify(&self, token: &str, now: i64, request_id: &str, known: &[String]) -> Result<Claims, Stop> {
        const ODD: Stop = Stop::Forward("a token of unknown shape");
        let algorithm = self.algorithm.ok_or(Stop::Forward("a signing algorithm this server does not check"))?;
        let mut parts = token.split('.');
        let (Some(header), Some(body), Some(signature), None) =
            (parts.next(), parts.next(), parts.next(), parts.next())
        else {
            return Err(ODD);
        };
        let head = object(header).ok_or(ODD)?;
        let plain = head.iter().all(|(name, value)| match name.as_str() {
            "alg" => value == self.name.as_str(),
            "typ" => value == "JWT",
            "kid" => value.is_string(),
            _ => false,
        });
        let kid = head.get("kid").and_then(Value::as_str);
        let (true, true, Some(kid)) = (plain, head.contains_key("alg"), kid) else {
            return Err(ODD);
        };
        // Python looks at a module page claim before it checks the signature, so this comes first too.
        let claims = object(body).ok_or(ODD)?;
        if ["nbf", "aud", "iss", "crit", "oe_mod", "tenant_id"].iter().any(|name| claims.contains_key(*name)) {
            return Err(Stop::Forward("a token with claims this server does not check"));
        }
        let rejected =
            || Stop::from(Refusal::unauthorized(format!("Invalid or expired token (request_id: {request_id})")));
        if !known.iter().any(|id| id == kid) {
            tracing::warn!(request_id, "JWT decode rejected: unknown signing key id");
            return Err(rejected());
        }
        let key = self.key(kid).ok_or(Stop::Forward("a signing key this server does not know"))?;
        let signature = URL_SAFE_NO_PAD.decode(signature).map_err(|_| ODD)?;
        let signed = &token.as_bytes()[..header.len() + 1 + body.len()];
        if !signature_matches(algorithm, &key.secret, signed, &signature) {
            tracing::warn!(request_id, "JWT decode rejected: signature verification failed");
            return Err(rejected());
        }

        let text = |name: &str| match claims.get(name) {
            None | Some(Value::Null) => Ok(None),
            Some(Value::String(value)) => Ok(Some(value.clone())),
            Some(_) => Err(ODD),
        };
        let subject = text("sub")?.filter(|sub| is_canonical(sub)).ok_or(ODD)?;
        let session = text("sid")?.filter(|sid| !sid.is_empty());
        let kind = text("type")?;
        if claims.get("jti").is_some_and(|jti| !jti.is_string()) {
            return Err(ODD);
        }
        let expires = claims.get("exp").and_then(Value::as_i64).ok_or(ODD)?;
        let issued_at = match claims.get("iat") {
            None => None,
            Some(value) => Some(value.as_i64().filter(|iat| *iat <= now).ok_or(ODD)?),
        };
        if expires <= now {
            tracing::debug!(request_id, "JWT decode rejected: expired");
            return Err(rejected());
        }
        let kind = kind.unwrap_or_else(|| "access".to_owned());
        Ok(Claims { subject, issued_at, session, kind })
    }
}

fn object(part: &str) -> Option<Map<String, Value>> {
    serde_json::from_slice(&URL_SAFE_NO_PAD.decode(part).ok()?).ok()
}

fn is_canonical(id: &str) -> bool {
    Uuid::parse_str(id).is_ok_and(|parsed| parsed.hyphenated().to_string() == id)
}

fn signature_matches(algorithm: Algorithm, secret: &[u8], signed: &[u8], signature: &[u8]) -> bool {
    macro_rules! check {
        ($hash:ty) => {
            <Hmac<$hash> as KeyInit>::new_from_slice(secret)
                .is_ok_and(|mac| mac.chain_update(signed).verify_slice(signature).is_ok())
        };
    }
    match algorithm {
        Algorithm::Hs256 => check!(Sha256),
        Algorithm::Hs384 => check!(Sha384),
        Algorithm::Hs512 => check!(Sha512),
    }
}

/// The token of an `Authorization: Bearer` header. Without one the answer is Python's 401.
fn bearer(headers: &HeaderMap) -> Result<&str, Stop> {
    let mut all = headers.get_all(AUTHORIZATION).iter();
    let Some(value) = all.next() else {
        return Err(Refusal::not_authenticated().into());
    };
    let value = value.to_str().ok().filter(|_| all.next().is_none());
    let value = value.ok_or(Stop::Forward("an unusual Authorization header"))?;
    match value.split_once(' ') {
        Some((scheme, token)) if scheme.eq_ignore_ascii_case("bearer") => {
            let plain = !token.is_empty() && !token.contains(char::is_whitespace);
            plain.then_some(token).ok_or(Stop::Forward("an unusual Authorization header"))
        }
        _ if value.to_ascii_lowercase().contains("bearer") => Err(Stop::Forward("an unusual Authorization header")),
        _ => Err(Refusal::not_authenticated().into()),
    }
}

#[derive(sqlx::FromRow)]
struct Account {
    role: String,
    is_active: bool,
    changed: Option<i64>,
    metadata: Option<String>,
    revoked: Option<bool>,
}

const ACCOUNT: &str = "\
    SELECT u.role, u.is_active, floor(extract(epoch FROM u.password_changed_at))::int8 AS changed, \
           u.metadata::text AS metadata, \
           (SELECT s.revoked_at IS NOT NULL FROM oe_users_session s \
             WHERE s.sid = $2 AND s.user_id = u.id LIMIT 1) AS revoked \
      FROM oe_users_user u WHERE u.id = $1";

/// Whether the user's module choices certainly leave the paths below `/api/v1/<segment>/` on.
fn module_is_open(metadata: &Value, segment: Option<&str>) -> bool {
    let Some(segment) = segment else { return true };
    let choices = match metadata.get("solution_packages") {
        None | Some(Value::Null) => return true,
        Some(packages) => packages.get("modules"),
    };
    match choices {
        Some(Value::Object(choices)) => choices.get(segment) != Some(&Value::Bool(false)),
        _ => false,
    }
}

/// Identify the caller, or say why not. `segment` is the part of the path the module switch
/// looks at, see [`crate::module::segment`].
pub async fn sign_in(
    keys: &KeyRing,
    pool: &PgPool,
    headers: &HeaderMap,
    segment: Option<&str>,
    request_id: &str,
    known: &[String],
) -> Result<Principal, Stop> {
    let token = bearer(headers)?;
    let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_secs());
    let claims = keys.verify(token, i64::try_from(now).unwrap_or(i64::MAX), request_id, known)?;
    let account: Option<Account> =
        sqlx::query_as(ACCOUNT).bind(&claims.subject).bind(claims.session.as_deref()).fetch_optional(pool).await?;
    let metadata = match account.as_ref().and_then(|account| account.metadata.as_deref()) {
        None => Value::Null,
        Some(text) => serde_json::from_str(text).map_err(|_| Stop::Forward("user metadata that cannot be read"))?,
    };
    // Python checks the module switch before sign-in, so it has to be ruled out first.
    if !module_is_open(&metadata, segment) {
        return Err(Stop::Forward("the module may be switched off for this user"));
    }
    if claims.kind != "access" {
        let got = if claims.kind.is_empty() { "none" } else { &claims.kind };
        let detail = format!("Invalid token: wrong type (expected 'access', got '{got}')");
        return Err(Refusal::unauthorized(detail).into());
    }
    let missing = || Stop::from(Refusal::unauthorized("User not found or inactive"));
    let account = account.ok_or_else(missing)?;
    if !account.is_active {
        return Err(missing());
    }
    if let (Some(issued), Some(changed)) = (claims.issued_at, account.changed)
        && issued < changed
    {
        let detail = "Token has been invalidated by a password change. Please log in again.";
        return Err(Refusal::unauthorized(detail).into());
    }
    if account.revoked == Some(true) {
        return Err(Refusal::unauthorized("This session has been signed out. Please log in again.").into());
    }
    Ok(Principal { id: claims.subject, role: account.role, metadata })
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    const NOW: i64 = 1_800_000_000;
    const SECRET: &str = "current-secret-0123456789-0123456789";
    const OLD: &str = "previous-secret-0123456789-012345678";
    const USER: &str = "0b9d0c52-6f0b-4b38-8b1e-0d8a3f0d9a11";

    fn known() -> Vec<String> {
        [SECRET, OLD].map(|secret| Key::new(secret).id).to_vec()
    }

    #[test]
    fn a_key_python_does_not_know_is_refused() {
        let token = signed(SECRET, &claims(json!({})));
        assert!(matches!(ring().verify(&token, NOW, "rid", &[]), Err(Stop::Refuse(_))));
        let other = "another-secret-0123456789-0123456789";
        let known = [Key::new(other).id];
        let token = signed(other, &claims(json!({})));
        assert!(matches!(ring().verify(&token, NOW, "rid", &known), Err(Stop::Forward(_))));
    }

    fn ring() -> KeyRing {
        KeyRing::new("HS256", Some(SECRET), &format!(" {OLD} ,, "), None)
    }

    fn token(secret: &str, header: &Value, claims: &Value) -> String {
        let signed =
            format!("{}.{}", URL_SAFE_NO_PAD.encode(header.to_string()), URL_SAFE_NO_PAD.encode(claims.to_string()));
        let mac = <Hmac<Sha256> as KeyInit>::new_from_slice(secret.as_bytes()).unwrap().chain_update(&signed);
        format!("{signed}.{}", URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes()))
    }

    fn signed(secret: &str, claims: &Value) -> String {
        token(secret, &json!({"alg": "HS256", "typ": "JWT", "kid": Key::new(secret).id}), claims)
    }

    fn claims(changes: Value) -> Value {
        let mut all = json!({"sub": USER, "iat": NOW - 10, "exp": NOW + 10, "type": "access", "sid": "s1"});
        for (name, value) in changes.as_object().unwrap() {
            all[name] = value.clone();
        }
        all
    }

    fn outcome(token: &str) -> String {
        match ring().verify(token, NOW, "rid", &known()) {
            Ok(_) => "ok".into(),
            Err(Stop::Refuse(refusal)) => refusal.detail.as_str().unwrap().to_owned(),
            Err(Stop::Forward(_)) => "forward".into(),
        }
    }

    #[test]
    fn accepts_the_current_and_the_previous_secret() {
        let good = ring().verify(&signed(SECRET, &claims(json!({}))), NOW, "rid", &known()).unwrap();
        assert_eq!(
            good,
            Claims {
                subject: USER.into(),
                issued_at: Some(NOW - 10),
                session: Some("s1".into()),
                kind: "access".into()
            }
        );
        assert_eq!(outcome(&signed(OLD, &claims(json!({})))), "ok");
    }

    #[test]
    fn refuses_what_is_certain() {
        let rejected = "Invalid or expired token (request_id: rid)";
        assert_eq!(outcome(&signed(SECRET, &claims(json!({"exp": NOW})))), rejected);
        let good = signed(SECRET, &claims(json!({})));
        let (body, _) = good.rsplit_once('.').unwrap();
        assert_eq!(outcome(&format!("{body}.{}", URL_SAFE_NO_PAD.encode([0u8; 32]))), rejected);
        assert_eq!(outcome(&format!("{body}.{}", URL_SAFE_NO_PAD.encode([0u8; 8]))), rejected);
        let unknown = json!({"alg": "HS256", "typ": "JWT", "kid": "0000000000000000"});
        assert_eq!(outcome(&token(SECRET, &unknown, &claims(json!({})))), rejected);
        let refresh = signed(SECRET, &claims(json!({"type": "refresh"})));
        assert_eq!(ring().verify(&refresh, NOW, "rid", &known()).unwrap().kind, "refresh");
    }

    #[test]
    fn leaves_the_unusual_to_python() {
        let kid = Key::new(SECRET).id;
        let good = claims(json!({}));
        for header in [
            json!({"alg": "none", "typ": "JWT", "kid": kid}),
            json!({"alg": "HS512", "typ": "JWT", "kid": kid}),
            json!({"alg": "HS256", "typ": "JWT"}),
            json!({"alg": "HS256", "typ": "JWT", "kid": kid, "crit": ["x"]}),
        ] {
            assert_eq!(outcome(&token(SECRET, &header, &good)), "forward", "{header}");
        }
        for change in [
            json!({"sub": "not-a-uuid"}),
            json!({"sub": USER.to_uppercase()}),
            json!({"sub": null}),
            json!({"exp": 1.5e9}),
            json!({"exp": null}),
            json!({"iat": NOW + 60}),
            json!({"nbf": 1}),
            json!({"aud": "x"}),
            json!({"oe_mod": "x"}),
            json!({"tenant_id": "x"}),
            json!({"sid": 5}),
        ] {
            assert_eq!(outcome(&signed(SECRET, &claims(change.clone()))), "forward", "{change}");
        }
        for junk in ["", "a", "a.b.c", "a.b.c.d", "...."] {
            assert_eq!(outcome(junk), "forward", "{junk}");
        }
    }

    #[test]
    fn module_choices() {
        for open in [json!(null), json!({}), json!({"solution_packages": {"modules": {"boq": false, "costs": true}}})] {
            assert!(module_is_open(&open, Some("costs")), "{open}");
        }
        for doubt in [json!({"modules": {"costs": false}}), json!("x"), json!({"modules": []}), json!({})] {
            assert!(!module_is_open(&json!({"solution_packages": doubt}), Some("costs")), "{doubt}");
        }
    }

    #[test]
    fn reads_the_authorization_header() {
        let read = |values: &[&str]| {
            let mut headers = HeaderMap::new();
            for value in values {
                headers.append(AUTHORIZATION, value.parse().unwrap());
            }
            match bearer(&headers) {
                Ok(token) => token.to_owned(),
                Err(Stop::Refuse(refusal)) => refusal.detail.as_str().unwrap().to_owned(),
                Err(Stop::Forward(_)) => "forward".into(),
            }
        };
        assert_eq!(read(&["bearer abc"]), "abc");
        assert_eq!(read(&[]), "Not authenticated");
        assert_eq!(read(&["Basic abc"]), "Not authenticated");
        for odd in [&["Bearer"][..], &["Bearer  abc"], &["Bearer a b"], &["Bearer a", "Bearer b"]] {
            assert_eq!(read(odd), "forward", "{odd:?}");
        }
    }
}
