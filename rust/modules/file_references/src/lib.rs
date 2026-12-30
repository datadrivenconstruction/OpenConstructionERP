//! Links from a file to other records, and the findings of the file naming check.
//!
//! Lists, the naming check and new links stay with Python.

mod write;

use oe_core::Module;

#[must_use]
pub fn module() -> Module {
    write::declare(Module::new("file_references"))
}
