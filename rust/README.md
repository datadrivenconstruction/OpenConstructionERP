# Rust backend

`oe-server` stands in front of the Python server. It answers the routes that have been ported
and forwards everything else unchanged. Without it the product runs as before. Python owns the
database schema and its migrations.

## Run

    python rust/sync_modules.py          # after a pull and after adding a module
    cd rust && cargo run -p oe-server    # listens on 127.0.0.1:8090
    cargo run -p oe-server -- routes --json

It reads the variables of the Python server (`DATABASE_URL`, `JWT_SECRET`, `TRUSTED_PROXIES`,
the data directory and so on) and its own:

| Variable | Meaning |
|---|---|
| `OE_RUST_LISTEN` | address to listen on, `127.0.0.1:8090` |
| `OE_RUST_UPSTREAM` | the Python server, `http://127.0.0.1:8000` |
| `OE_RUST_OFF`, `OE_RUST_ON` | modules or routes (`costs`, `costs.region_stats`) to give back to Python or to switch on |
| `OE_RUST_DB_POOL` | database connections, 8 |
| `OE_RUST_ENV_FILE` | a `.env` file to read as well |
| `OE_RUST_LOG` | log level, `info`; `oe_server=debug` says why a request was forwarded |

## The rule

When Rust is not certain of the answer it returns `Stop::Forward` and Python answers. Sign-in,
the module switch, language, headers and database errors are handled for every route. API keys,
row-level security, `HEAD` and requests from another origin go to Python. The database session
is read-only.

## Add a module

1. Create `rust/modules/<python module name>/` with a `Cargo.toml` like the ones beside it
   (package `oe-mod-<name>`) and a `src/lib.rs` with `pub fn module() -> Module`.
2. Declare each route with name, full path, access and `State::On` or `State::Off`. Read the
   Python router, service, dependencies and side effects first. A route that writes stays in
   Python; one that fills a cache in the Python process uses `warming`.
3. Path ids through `ctx.id`, pages through `PageQuery`, money through `Money`. For anything the
   Python validation would refuse, return `Stop::Forward`.
4. Add `rust/compare/cases/<name>.py`: `TABLES`, `seed`, `EMPTY`, `CASES`. Sign-in, language and
   transport cases run by themselves.
5. Run `python rust/sync_modules.py`, then the comparison. No shared file has to be edited.

## Compare with Python

Start Python on a database whose name contains `compare` (it is emptied), with `JWT_SECRET` and
`JWT_PREVIOUS_SECRETS` set, and in the same environment run

    python rust/compare/compare.py --python http://127.0.0.1:8000 --server rust/target/debug/oe-server

`--scale 100000` seeds more rows. A difference that is meant to be there is an `Intended` with a
reason; the run fails on any other, and when an intended one is gone.

Writes are not compared yet. The place is `Run.case` in `compare.py`: clone two databases from one
PostgreSQL template, send the request to Python on one and Rust on the other, and compare the
changed rows per table, leaving out generated ids and timestamps by rule.
