//! Shared ground for the modules ported from the Python server.
//!
//! The rule behind every API here: when the Rust side cannot be certain that it would give
//! the answer Python gives, it returns [`Stop::Forward`] and Python answers instead.

pub mod amounts;
pub mod answer;
pub mod approval;
pub mod ask;
pub mod auth;
pub mod bill;
pub mod body;
pub mod cache;
pub mod catalogues;
pub mod commitment;
pub mod config;
pub mod contact_book;
pub mod cpm;
pub mod csv;
pub mod db;
pub mod files;
pub mod finance;
pub mod governance;
pub mod json;
pub mod language;
pub mod module;
pub mod money;
pub mod net;
pub mod notice;
pub mod num;
pub mod page;
pub mod party;
pub mod permissions;
pub mod projects;
pub mod records;
pub mod registry;
pub mod retention;
pub mod room;
pub mod rows;
pub mod rules;
pub mod sanitize;
pub mod stored;
pub mod tally;
pub mod text;
pub mod texts;
pub mod upload;
pub mod verdict;
pub mod version;
pub mod write;

pub use amounts::Amounts;
pub use answer::{DATABASE_DOWN, Outcome, Refusal, Reply, Stop};
pub use auth::Principal;
pub use body::{Body, Field, Fields, Input};
pub use cache::Cache;
pub use config::Settings;
pub use db::Db;
pub use files::Download;
pub use module::{Access, Ctx, Module, Route, State};
pub use money::Money;
pub use page::{Page, PageQuery};
pub use projects::Rule;
pub use registry::Registries;
pub use room::Room;
pub use rules::{Fail, Finding, Found, RuleSet, Severity};
pub use texts::Texts;
pub use upload::Upload;
pub use verdict::Verdict;
pub use write::{Activity, Audit, Change, Entry, Event, Events, History, Update, Written, new_id};
