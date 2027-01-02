//! The payment certificate (hakediş) that progress claims and the pay applications of a
//! subcontractor share: `hakedis.py` and its siblings. A document that prints the sheet as PDF or
//! spreadsheet, and the certification that freezes it, are left to Python.

pub mod calc;
pub(crate) mod claim;
pub mod document;
pub mod entry;
pub mod layout;
pub mod print;
pub mod rules;
pub mod taxes;
