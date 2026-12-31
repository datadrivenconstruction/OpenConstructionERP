//! The bid day board of a tender: read, and every change a person types into it.
//!
//! Opening a board takes in the quotes of bid management, freezing hashes the bid as Python writes
//! it and a foreign currency asks the exchange rates, so those stay in Python.

use http::Method;
use oe_core::{Access, Module, State};

mod board;
mod rules;
mod write;

pub fn module() -> Module {
    let by_row =
        |permission| Access::NoProject { permission: Some(permission), reason: "the project is read from the board" };
    let read = by_row("bid_day.read");
    let written = by_row("bid_day.write");
    let submit = by_row("bid_day.submit");
    const BOARD: &str = "/api/v1/bid-day/boards/{board_id}";
    const ROWS: &str = "/api/v1/bid-day/boards/{board_id}/rows";
    const ROW: &str = "/api/v1/bid-day/boards/{board_id}/rows/{row_id}";
    const CHOICE: &str = "/api/v1/bid-day/boards/{board_id}/rows/{row_id}/choice";
    const QUOTES: &str = "/api/v1/bid-day/boards/{board_id}/rows/{row_id}/quotes";
    const QUOTE: &str = "/api/v1/bid-day/boards/{board_id}/quotes/{quote_id}";
    const MARKUPS: &str = "/api/v1/bid-day/boards/{board_id}/markups";
    const REOPEN: &str = "/api/v1/bid-day/boards/{board_id}/reopen";
    Module::new("bid_day")
        .get("get_board", BOARD, read, State::On, board::get)
        .write_body("add_row", Method::POST, ROWS, written, State::On, write::add_row)
        .write_body("update_row", Method::PATCH, ROW, written, State::On, write::update_row)
        .write("delete_row", Method::DELETE, ROW, written, State::On, write::delete_row)
        .write_body("choose_quote", Method::PUT, CHOICE, written, State::On, write::choose)
        .write_body("add_quote", Method::POST, QUOTES, written, State::On, write::add_quote)
        .write_body("update_quote", Method::PATCH, QUOTE, written, State::On, write::update_quote)
        .write("delete_quote", Method::DELETE, QUOTE, written, State::On, write::delete_quote)
        .write_body("set_markups", Method::PATCH, MARKUPS, written, State::On, write::set_markups)
        .write("reopen", Method::POST, REOPEN, submit, State::On, write::reopen)
}
