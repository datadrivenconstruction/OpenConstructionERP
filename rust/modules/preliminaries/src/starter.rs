//! The suggested item labels, as `preliminaries/seed.py` lists them.

use serde::Serialize;

#[derive(Serialize)]
pub struct Suggestion {
    label: &'static str,
    category: &'static str,
    item_type: &'static str,
}

const fn s(label: &'static str, category: &'static str, item_type: &'static str) -> Suggestion {
    Suggestion { label, category, item_type }
}

pub const SUGGESTIONS: [Suggestion; 15] = [
    s("Site office and cabins", "site_establishment", "time_related"),
    s("Site set-up and mobilisation", "site_establishment", "fixed"),
    s("Hoarding, fencing and gates", "site_establishment", "fixed"),
    s("Project management and supervision", "site_staff", "time_related"),
    s("Site engineer", "site_staff", "time_related"),
    s("Health and safety provision", "site_staff", "time_related"),
    s("Temporary power", "temporary_works", "time_related"),
    s("Temporary water and drainage", "temporary_works", "time_related"),
    s("Scaffolding and access", "temporary_works", "time_related"),
    s("Standing crane and hoist", "standing_plant", "time_related"),
    s("Small plant and tools", "standing_plant", "time_related"),
    s("Welfare facilities", "welfare", "time_related"),
    s("Site cleaning", "welfare", "time_related"),
    s("Final clean on completion", "general", "fixed"),
    s("Insurances and bonds", "general", "fixed"),
];
