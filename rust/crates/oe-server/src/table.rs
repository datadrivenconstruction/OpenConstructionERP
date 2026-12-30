//! The routes this server owns and which of them are switched on.

use std::collections::HashSet;

use oe_core::{Access, Module, Route, Rule, State, config::Switches, module::segment};
use serde_json::json;

pub struct Entry {
    /// Position of the module in [`Table::modules`].
    pub module: usize,
    pub route: Route,
    /// What the module switch of a user goes by.
    pub segment: Option<String>,
    pub enabled: bool,
}

pub struct Table {
    pub modules: Vec<&'static str>,
    pub entries: Vec<Entry>,
}

impl Table {
    /// Apply the switches. A name that matches nothing is an error: a mistyped `OE_RUST_OFF`
    /// must not leave a route running that someone meant to stop.
    pub fn new(modules: Vec<Module>, switches: &Switches) -> Result<Self, String> {
        let mut table = Self { modules: Vec::new(), entries: Vec::new() };
        let mut known = HashSet::new();
        let mut paths = HashSet::new();
        for module in modules {
            known.insert(module.name.to_owned());
            for route in module.routes {
                let name = format!("{}.{}", module.name, route.name);
                let named = |list: &[String]| list.iter().any(|item| *item == name || item == module.name);
                let enabled = !named(&switches.off) && (route.state == State::On || named(&switches.on));
                if !paths.insert((route.method.clone(), route.path)) || !known.insert(name.clone()) {
                    return Err(format!("{name} ({}) is declared twice", route.path));
                }
                route.check().map_err(|why| format!("{name} ({}): {why}", route.path))?;
                let segment = segment(route.path);
                table.entries.push(Entry { module: table.modules.len(), route, segment, enabled });
            }
            table.modules.push(module.name);
        }
        match switches.on.iter().chain(&switches.off).find(|name| !known.contains(*name)) {
            Some(name) => Err(format!("OE_RUST_ON / OE_RUST_OFF: there is no module or route called {name}")),
            None => Ok(table),
        }
    }

    /// Whether a route that changes something is switched on.
    pub fn any_write(&self) -> bool {
        self.entries.iter().any(|entry| entry.enabled && entry.route.writes())
    }

    pub fn to_json(&self) -> String {
        let rows: Vec<_> = self
            .entries
            .iter()
            .map(|entry| {
                let (project, exempt) = match entry.route.access {
                    Access::Project { rule: Rule::Shared, .. } => (Some("shared"), None),
                    Access::Project { rule: Rule::Own, .. } => (Some("own"), None),
                    Access::Project { rule: Rule::Owner, .. } => (Some("owner"), None),
                    Access::Project { rule: Rule::Live, .. } => (Some("live"), None),
                    Access::NoProject { reason, .. } => (None, Some(reason)),
                    Access::Filed { .. } => (None, Some("the project of the record is checked before the permission")),
                    Access::SignedIn | Access::Permission(_) | Access::Admin => (None, None),
                };
                json!({
                    "module": self.modules[entry.module],
                    "name": entry.route.name,
                    "method": entry.route.method.as_str(),
                    "path": entry.route.path,
                    "state": if entry.route.state == State::On { "on" } else { "off" },
                    "enabled": entry.enabled,
                    "segment": entry.segment,
                    "permission": entry.route.access.permission(),
                    "admin": matches!(entry.route.access, Access::Admin),
                    "project": project,
                    "no_project_because": exempt,
                    "anonymous": entry.route.anonymous,
                })
            })
            .collect();
        serde_json::to_string_pretty(&rows).unwrap_or_default()
    }

    pub fn to_text(&self) -> String {
        let line = |entry: &Entry| {
            let state = if entry.enabled { "rust  " } else { "python" };
            format!(
                "{state} {} {}  ({}.{})",
                entry.route.method, entry.route.path, self.modules[entry.module], entry.route.name
            )
        };
        self.entries.iter().map(line).collect::<Vec<_>>().join("\n")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn enabled(on: &[&str], off: &[&str]) -> Result<Vec<bool>, String> {
        let list = |names: &[&str]| names.iter().map(|name| (*name).to_owned()).collect();
        let handler = |_, _| async { Err(oe_core::Stop::Forward("test")) };
        let module = Module::new("m").get("a", "/a", oe_core::Access::SignedIn, State::On, handler).get(
            "b",
            "/b",
            oe_core::Access::SignedIn,
            State::Off,
            handler,
        );
        let table = Table::new(vec![module], &Switches { on: list(on), off: list(off) })?;
        Ok(table.entries.iter().map(|entry| entry.enabled).collect())
    }

    #[test]
    fn switches() {
        assert_eq!(enabled(&[], &[]).unwrap(), [true, false]);
        assert_eq!(enabled(&["m.b"], &["m.a"]).unwrap(), [false, true]);
        assert_eq!(enabled(&["m"], &[]).unwrap(), [true, true]);
        assert_eq!(enabled(&["m"], &["m"]).unwrap(), [false, false]);
        assert!(enabled(&[], &["m.c"]).is_err());
    }

    #[test]
    fn a_route_without_its_project_check_is_refused() {
        let handler = |_, _| async { Err(oe_core::Stop::Forward("test")) };
        let module = Module::new("m").get("a", "/a/{project_id}/", Access::SignedIn, State::On, handler);
        assert!(Table::new(vec![module], &Switches::default()).is_err());
    }

    #[test]
    fn the_shipped_modules_are_consistent() {
        let table = Table::new(oe_modules::all(), &Switches::default()).unwrap();
        assert!(table.entries.iter().all(|entry| entry.route.path.starts_with("/api/")));
        assert!(table.to_json().contains("\"path\""));
    }
}
