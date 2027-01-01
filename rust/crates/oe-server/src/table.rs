//! The routes this server owns and which of them are switched on.

use std::collections::HashSet;

use oe_core::{
    Access, Module, Route, Rule, State,
    config::Switches,
    module::{Handler, segment},
};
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

const fn name_of(rule: Rule) -> &'static str {
    match rule {
        Rule::Shared => "shared",
        Rule::Own => "own",
        Rule::Owner => "owner",
        Rule::Live => "live",
        Rule::Mapped => "mapped",
    }
}

impl Table {
    /// Apply the switches. A name that matches nothing is an error: a mistyped `OE_RUST_OFF`
    /// must not leave a route running that someone meant to stop. A write is switched on by
    /// `OE_RUST_WRITES` only: with its module when it is proven, or by its own name.
    pub fn new(modules: Vec<Module>, switches: &Switches) -> Result<Self, String> {
        let mut table = Self { modules: Vec::new(), entries: Vec::new() };
        let (mut known, mut writes) = (HashSet::new(), HashSet::new());
        let mut paths = HashSet::new();
        for module in modules {
            known.insert(module.name.to_owned());
            for route in module.routes {
                let name = format!("{}.{}", module.name, route.name);
                let named = |list: &[String]| list.iter().any(|item| *item == name || item == module.name);
                if route.writes() {
                    writes.extend([module.name.to_owned(), name.clone()]);
                }
                let enabled = !named(&switches.off)
                    && if route.writes() {
                        switches.writes.contains(&name) || route.state == State::On && named(&switches.writes)
                    } else {
                        route.state == State::On || named(&switches.on)
                    };
                if !paths.insert((route.method.clone(), route.path)) || !known.insert(name.clone()) {
                    return Err(format!("{name} ({}) is declared twice", route.path));
                }
                route.check().map_err(|why| format!("{name} ({}): {why}", route.path))?;
                let segment = segment(route.path);
                table.entries.push(Entry { module: table.modules.len(), route, segment, enabled });
            }
            table.modules.push(module.name);
        }
        if let Some(name) = switches.writes.iter().find(|name| !writes.contains(*name)) {
            return Err(format!("OE_RUST_WRITES: there is no module with a write and no write called {name}"));
        }
        if let Some(name) = switches.on.iter().find(|name| name.contains('.') && writes.contains(*name)) {
            return Err(format!("OE_RUST_ON: {name} changes something, so only OE_RUST_WRITES switches it on"));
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
                    Access::Project { rule, .. } | Access::ProjectInBody { rule, .. } => (Some(name_of(rule)), None),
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
                    "project_in_body": matches!(entry.route.access, Access::ProjectInBody { .. }),
                    "body": entry.route.body,
                    "no_project_because": exempt,
                    "anonymous": entry.route.anonymous,
                    "upload": matches!(entry.route.handler, Handler::Upload(..)),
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
    use http::Method;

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
        let table = Table::new(vec![module], &Switches { on: list(on), off: list(off), writes: Vec::new() })?;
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
    fn a_write_has_a_switch_of_its_own() {
        let enabled =
            |on: &[&str], off: &[&str], writes: &[&str]| {
                let list = |names: &[&str]| names.iter().map(|name| (*name).to_owned()).collect();
                let handler = |_, _, _| async { Err(oe_core::Stop::Forward("test")) };
                let read = |_, _| async { Err(oe_core::Stop::Forward("test")) };
                let module = Module::new("m")
                    .write("a", Method::POST, "/a", Access::SignedIn, State::On, handler)
                    .write("b", Method::POST, "/b", Access::SignedIn, State::Off, handler);
                let other = Module::new("r").get("c", "/c", Access::SignedIn, State::On, read);
                let switches = Switches { on: list(on), off: list(off), writes: list(writes) };
                let table = Table::new(vec![module, other], &switches)?;
                Ok::<_, String>((table.entries[0].enabled, table.entries[1].enabled))
            };
        assert_eq!(enabled(&[], &[], &[]).unwrap(), (false, false));
        assert_eq!(enabled(&["m"], &[], &[]).unwrap(), (false, false));
        assert_eq!(enabled(&[], &[], &["m"]).unwrap(), (true, false));
        assert_eq!(enabled(&[], &[], &["m", "m.b"]).unwrap(), (true, true));
        assert_eq!(enabled(&[], &["m"], &["m", "m.b"]).unwrap(), (false, false));
        assert!(enabled(&["m.a"], &[], &[]).is_err());
        for name in ["r", "r.c", "m.c"] {
            assert!(enabled(&[], &[], &[name]).is_err(), "{name}");
        }
    }

    #[test]
    fn a_route_without_its_project_check_is_refused() {
        let handler = |_, _| async { Err(oe_core::Stop::Forward("test")) };
        let module = Module::new("m").get("a", "/a/{project_id}/", Access::SignedIn, State::On, handler);
        assert!(Table::new(vec![module], &Switches::default()).is_err());
    }

    #[test]
    fn the_shipped_modules_are_consistent() {
        let modules = oe_modules::all();
        let wrong: Vec<_> = modules
            .iter()
            .flat_map(|module| &module.routes)
            .filter_map(|route| route.check().err().map(|why| format!("{} {}: {why}", route.method, route.path)))
            .collect();
        assert!(wrong.is_empty(), "{}", wrong.join("\n"));
        let table = Table::new(modules, &Switches::default()).unwrap();
        assert!(table.entries.iter().all(|entry| entry.route.path.starts_with("/api/")));
        assert!(table.to_json().contains("\"path\""));
    }
}
