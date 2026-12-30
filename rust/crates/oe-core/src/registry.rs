//! Data that Python keeps in its code: catalogues, presets, national tables, texts.
//!
//! `python -m app.core.registry_export` writes it next to this server in the build. A file is read
//! on first use and only while the running Python server states the same digest for its group;
//! otherwise Python answers. What an administrator can change at run time is not in here.

use std::{
    any::{Any, TypeId},
    borrow::Cow,
    collections::HashMap,
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    time::SystemTime,
};

use serde::{Deserialize, de::DeserializeOwned};

use crate::{Stop, permissions::Export};

/// The layout of the export this server understands.
const FORMAT: u32 = 1;
/// About how many bytes the files in memory may take together. The ones used longest ago go first.
const LIMIT: usize = 8 << 20;
/// A parsed structure takes about this many times the size of its file.
const PARSED: usize = 4;

const NONE: Stop = Stop::Forward("there is no readable export of the registries");

#[derive(Deserialize)]
struct Index {
    format: u32,
    groups: HashMap<String, Group>,
}

#[derive(Deserialize)]
struct Group {
    digest: String,
    /// In the order of their bytes.
    files: Vec<String>,
}

type Key = (Cow<'static, str>, TypeId);

struct Held {
    value: Arc<dyn Any + Send + Sync>,
    size: usize,
    used: u64,
}

#[derive(Default)]
struct Shelf {
    index: Option<(SystemTime, u64, Arc<Index>)>,
    held: HashMap<Key, Held>,
    /// Counts the reads, to know which value was used last.
    turn: u64,
}

impl Shelf {
    fn find<T: Send + Sync + 'static>(&mut self, key: &Key) -> Option<Arc<T>> {
        self.turn += 1;
        let held = self.held.get_mut(key)?;
        held.used = self.turn;
        held.value.clone().downcast().ok()
    }

    fn keep(&mut self, key: Key, value: Arc<dyn Any + Send + Sync>, size: usize) {
        self.held.insert(key, Held { value, size, used: self.turn });
        while self.held.len() > 1 && self.held.values().map(|held| held.size).sum::<usize>() > LIMIT {
            let Some(oldest) = self.held.iter().min_by_key(|(_, held)| held.used).map(|(key, _)| key.clone()) else {
                return;
            };
            self.held.remove(&oldest);
        }
    }
}

/// The exported files.
pub struct Registries {
    dir: Option<PathBuf>,
    shelf: Mutex<Shelf>,
}

/// `locales`, `tables`, or the first two parts of a name.
fn group_of(name: &str) -> &str {
    let mut parts = name.split('/');
    let first = parts.next().unwrap_or_default();
    match parts.next() {
        Some(second) if !matches!(first, "locales" | "tables") => &name[..first.len() + 1 + second.len()],
        _ => first,
    }
}

impl Registries {
    /// `dir` is where the build put the export.
    #[must_use]
    pub fn new(dir: Option<PathBuf>) -> Self {
        Self { dir, shelf: Mutex::default() }
    }

    fn index(&self, dir: &Path) -> Result<Arc<Index>, Stop> {
        let path = dir.join("index.json");
        let meta = std::fs::metadata(&path).map_err(|_| NONE)?;
        let changed = meta.modified().map_err(|_| NONE)?;
        let mut shelf = self.shelf.lock().map_err(|_| NONE)?;
        if let Some((at, length, index)) = &shelf.index
            && (*at, *length) == (changed, meta.len())
        {
            return Ok(index.clone());
        }
        *shelf = Shelf::default();
        let index: Index = serde_json::from_slice(&std::fs::read(&path).map_err(|_| NONE)?).map_err(|_| NONE)?;
        if index.format != FORMAT {
            return Err(NONE);
        }
        let index = Arc::new(index);
        shelf.index = Some((changed, meta.len(), index.clone()));
        Ok(index)
    }

    /// The file `name` as `make` reads it, or nothing when Python has no such file. `make` also
    /// says about how much memory the value takes.
    pub fn load<T: Send + Sync + 'static>(
        &self,
        running: &Export,
        name: impl Into<Cow<'static, str>>,
        make: impl FnOnce(&[u8]) -> Option<(T, usize)>,
    ) -> Result<Option<Arc<T>>, Stop> {
        let name = name.into();
        let dir = self.dir.as_ref().ok_or(NONE)?;
        let index = self.index(dir)?;
        let group = index.groups.get(group_of(&name)).ok_or(NONE)?;
        let stated = running.registries.as_ref().and_then(|stated| stated.get(group_of(&name)));
        if stated != Some(&group.digest) {
            return Err(Stop::Forward("the exported registry is not that of the running server"));
        }
        if group.files.binary_search_by(|file| file.as_str().cmp(&name)).is_err() {
            return Ok(None);
        }
        let key = (name, TypeId::of::<T>());
        if let Some(value) = self.shelf.lock().map_err(|_| NONE)?.find(&key) {
            return Ok(Some(value));
        }
        let data = std::fs::read(dir.join(key.0.as_ref())).map_err(|_| NONE)?;
        let (value, size) = make(&data).ok_or(Stop::Forward("a registry file of another form"))?;
        let value = Arc::new(value);
        self.shelf.lock().map_err(|_| NONE)?.keep(key, value.clone(), size);
        Ok(Some(value))
    }

    /// The JSON file `name`, which Python is sure to have, as `T`.
    pub fn read<T: DeserializeOwned + Send + Sync + 'static>(
        &self,
        running: &Export,
        name: impl Into<Cow<'static, str>>,
    ) -> Result<Arc<T>, Stop> {
        let parsed = |data: &[u8]| Some((serde_json::from_slice(data).ok()?, data.len() * PARSED));
        self.load(running, name, parsed)?.ok_or(Stop::Forward("a registry file Python does not have"))
    }
}

#[derive(Deserialize)]
struct Currency {
    decimals: u32,
    symbol: String,
}

/// The currencies Python knows, `app/core/currency_registry.py`.
#[derive(Deserialize)]
#[serde(transparent)]
pub struct Currencies(HashMap<String, Currency>);

impl Currencies {
    pub const FILE: &str = "tables/currencies.json";

    /// The decimals an amount in this currency has; two when Python does not know it either.
    #[must_use]
    pub fn minor_units(&self, code: &str) -> u32 {
        self.get(code).map_or(2, |currency| currency.decimals)
    }

    /// The sign of the currency, when it is known and has one.
    #[must_use]
    pub fn symbol(&self, code: &str) -> Option<&str> {
        self.get(code).map(|currency| currency.symbol.as_str()).filter(|symbol| !symbol.is_empty())
    }

    fn get(&self, code: &str) -> Option<&Currency> {
        self.0.get(&crate::text::py_strip(code).to_uppercase())
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use serde_json::{Value, json};

    use super::*;

    /// An export in a directory of its own.
    pub struct Files(PathBuf);

    impl Files {
        pub fn new(files: &[(&str, Value)]) -> Self {
            let dir = Self(std::env::temp_dir().join(format!("oe-registry-{}", uuid::Uuid::new_v4())));
            dir.write("one", files);
            dir
        }

        fn write(&self, digest: &str, files: &[(&str, Value)]) {
            let mut groups: HashMap<&str, Vec<&str>> = HashMap::new();
            for (name, content) in files {
                let path = self.0.join(name);
                std::fs::create_dir_all(path.parent().unwrap()).unwrap();
                std::fs::write(path, content.to_string()).unwrap();
                groups.entry(group_of(name)).or_default().push(name);
            }
            let groups: Value = groups
                .into_iter()
                .map(|(group, mut files)| {
                    files.sort_unstable();
                    (group.to_owned(), json!({"digest": digest, "files": files}))
                })
                .collect::<serde_json::Map<_, _>>()
                .into();
            std::fs::write(self.0.join("index.json"), json!({"format": 1, "groups": groups}).to_string()).unwrap();
        }

        pub fn registries(&self) -> Registries {
            Registries::new(Some(self.0.clone()))
        }
    }

    impl Drop for Files {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    /// The running server states `digest` for each of these groups.
    pub fn running(digest: &str, groups: &[&str]) -> Export {
        Export::stating(groups.iter().map(|group| ((*group).to_owned(), digest.to_owned())).collect())
    }

    const NAME: &str = "core/data/a.json";

    #[test]
    fn groups() {
        for (name, group) in [
            ("locales/de.json", "locales"),
            ("tables/currencies.json", "tables"),
            ("core/data/a.json", "core/data"),
            ("modules/permits/messages/de.json", "modules/permits"),
        ] {
            assert_eq!(group_of(name), group);
        }
    }

    #[test]
    fn answers_only_for_the_running_server() {
        let files = Files::new(&[(NAME, json!([1, 2]))]);
        let registries = files.registries();
        let read = |running: &Export| registries.read::<Vec<u8>>(running, NAME);
        let one = running("one", &["core/data"]);
        assert_eq!(*read(&one).unwrap(), [1, 2]);
        assert!(Arc::ptr_eq(&read(&one).unwrap(), &read(&one).unwrap()));
        assert!(read(&running("two", &["core/data"])).is_err());
        assert!(read(&running("one", &["core/other"])).is_err());

        // A new export replaces what is in memory.
        files.write("three", &[(NAME, json!([1, 2, 3]))]);
        assert!(read(&one).is_err());
        assert_eq!(*read(&running("three", &["core/data"])).unwrap(), [1, 2, 3]);
        assert!(Registries::new(None).read::<Value>(&one, NAME).is_err());
    }

    #[test]
    fn tells_a_missing_file_from_a_broken_one() {
        let files = Files::new(&[(NAME, json!([1]))]);
        let registries = files.registries();
        let one = running("one", &["core/data"]);
        let any = |data: &[u8]| Some((data.len(), 1));
        assert!(registries.load(&one, "core/data/b.json", any).unwrap().is_none());
        assert!(registries.read::<String>(&one, NAME).is_err());
        std::fs::remove_file(files.0.join(NAME)).unwrap();
        assert!(registries.load(&one, NAME, any).is_err());
    }

    #[test]
    fn stays_small() {
        let names = ["core/data/a.json", "core/data/b.json", "core/data/c.json"];
        let files = Files::new(&names.map(|name| (name, json!(name))));
        let registries = files.registries();
        let one = running("one", &["core/data"]);
        let load = |name: &'static str| registries.load(&one, name, |_| Some((1_u8, LIMIT / 2))).unwrap();
        for name in ["core/data/a.json", "core/data/b.json", "core/data/a.json", "core/data/c.json"] {
            load(name);
        }
        let shelf = registries.shelf.lock().unwrap();
        let mut held: Vec<&str> = shelf.held.keys().map(|(name, _)| name.as_ref()).collect();
        held.sort_unstable();
        assert_eq!(held, ["core/data/a.json", "core/data/c.json"]);
    }

    #[test]
    fn decimals_of_a_currency() {
        let files = Files::new(&[(Currencies::FILE, json!({"JPY": {"symbol": "¥", "name": "Yen", "decimals": 0}}))]);
        let currencies = files.registries().read::<Currencies>(&running("one", &["tables"]), Currencies::FILE).unwrap();
        assert_eq!(["JPY", " jpy", "", "XXX"].map(|code| currencies.minor_units(code)), [0, 0, 2, 2]);
        assert_eq!([" jpy", "XXX"].map(|code| currencies.symbol(code)), [Some("¥"), None]);
    }
}
