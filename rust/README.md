# Rust backend

`oe-server` stands in front of the Python server. It answers the routes that have been ported
and forwards everything else unchanged. Without it the product runs as before. Python owns the
database schema and its migrations.

## Run

    python rust/sync_modules.py          # after a pull and after adding a module
    cd rust && cargo run -p oe-server    # listens on 127.0.0.1:8090
    cargo run -p oe-server -- routes --json

It reads the environment and the `.env` files of the Python server, and its own variables. A signing
key in the environment is read at start: restart both servers after changing it.

| Variable | Meaning |
|---|---|
| `OE_RUST_LISTEN` | address to listen on, `127.0.0.1:8090` |
| `OE_RUST_UPSTREAM` | the Python server, `http://127.0.0.1:8000` |
| `OE_RUST_OFF`, `OE_RUST_ON` | modules or routes (`costs`, `costs.region_stats`) to give back to Python or to switch on |
| `OE_RUST_WRITES` | the same for what changes data; nothing else switches a write on |
| `OE_RUST_DB_POOL` | database connections, 8; half as many reads run at once |
| `OE_RUST_ENV_FILE` | a `.env` file to read instead of Python's |
| `OE_RUST_REGISTRIES` | what `registry_export` wrote, `registries/` beside the server |
| `OE_RUST_LOG` | log level, `info`; `oe_server=debug` says why a request was forwarded |

## The rule

When Rust is not certain of the answer it returns `Stop::Forward` and Python answers. Sign-in,
the module switch, language, headers and database errors are handled for every route. API keys,
row-level security, `HEAD` and other origins go to Python. Reads get a read-only database session.

Minimum roles, key ids and shared settings come from `permission_registry.json`, which Python writes
at start and after every change. Without a file that fits the running server, Python decides. A route
names only the key, `Access::Permission(key)`; an answer that states a right uses `ctx.holds`.

## Add a module

1. Create `rust/modules/<python module name>/` with a `Cargo.toml` like the ones beside it
   (package `oe-mod-<name>`) and a `src/lib.rs` with `pub fn module() -> Module`.
2. Declare each route with name, full path, access and `State::On` or `State::Off`. A path with a
   parameter needs `Access::Project`, or `Access::NoProject` with a reason; the server does not
   start otherwise. `Access::Admin` stands for `RequireRole("admin")`. Read the Python router,
   service and side effects first. A route that fills a cache in Python uses `warming`; a `Cache` may
   hold what all users share.
   A project route with more in its query than the project reads that in `reading` as well.
   One that Python also answers without sign-in adds `or_anonymous`.
3. Path ids through `ctx.id`, pages through `PageQuery`, money through `Money`, stored JSON through
   `json::record` or `json::list`, `GUID` columns through `text::id` or `text::guid`, timestamps
   through `moment!`. Forward what the Python validation would refuse.
4. Add `rust/compare/cases/<name>.py`: `TABLES`, `seed`, `EMPTY`, `CASES`,
   and for a route that needs more to answer 200 `QUERY` (what follows its path) or `BASE` (a whole path).
   `READERS` names, per route, who may read it when its permission alone does not decide; `OWNERS` of
   `kit.py` is for a handler that lets only the owner of the project and an administrator go on.
   `OPTIONAL_BODY` lists the writes Python also takes without a body, `ALWAYS` the one status of a route
   that refuses everybody.
5. Run `python rust/sync_modules.py`, commit the lock file and workflow it updates, then compare.

### Add a write

`python rust/rank_writes.py --out writes.jsonl` sorts the writes of Python into simple, medium and hard, with reasons.
Leave to Python what handles files, clears a cache of the process, starts work of its own or commits
in parts.

`Module::write` is for a route that reads no body. `Module::write_body` reads one with an `Input`,
whose fields follow the pydantic schema (`oe_core::body`). It takes what is certain to be accepted;
for all else Python writes the 422. A project named in the body needs `Access::ProjectInBody`.

The handler gets an open transaction and hands it back with the answer, the history and the events
of the Python service; `event_outbox.py` delivers those. It locks the row it changes with `FOR
UPDATE`, uses `Update` to change only what is new, and `projects::check` for the project of a
record. Until the commit any doubt is `Stop::Forward`: all is undone and Python gets the request.
A write whose outcome is unknown is never sent again.

A write that runs a rule set of the validation engine names it in `SETS` of
`backend/app/core/validation/front_rules.py` and writes only the checks here, one function per rule
id in a `rules::RuleSet` (`oe_core::rules`). Order, names, severities and texts come from Python.
`gate` stands for `run_gate`, `gate_quality` for `gate_rule_set`; both give the 422 of Python or the
warnings. While a country pack or an own rule changes the set, Python answers. Give every check a
test with the examples of the Python tests.

`State::On` says that the comparison holds. A write still runs only where `OE_RUST_WRITES` names
its module or the route.

### Read what Python keeps in its code

Catalogues, national tables and texts are never copied into Rust. The build runs, in `backend/`,
`python -m app.core.registry_export <directory of the server>/registries`, and Python states the
digest of every group in its permission export. A file is read on first use and only while both
digests are equal, otherwise Python answers. Nobody edits the files; `--check` tells a difference.

- `ctx.registry::<T>("core/country_data/x.json")`: any JSON file below `app/core` or `app/modules`.
- `ctx.texts("locales")?.say(key, values)`, `ctx.texts("modules/permits/messages")`: `i18n.t` and `translate`.
- `catalogues::{available, changes, pinned, body}`: the governance catalogues of every kind.
- `ctx.state.active_pack()`: the pack that is applied now. What an administrator can change is told
  by the running server like this, never by a file.
- `Module::shipped(name, path, access)`: a route whose whole answer is in the code. Its handler is listed
  in `ANSWERS` of `registry_export.py`; its cases are `shipped.cases(path)`.
- A table that is Python code: add a function to `TABLES` in `registry_export.py`, read `tables/<name>.json`.

### Let the generator write the repetitive part

In the environment of the backend:

    python rust/port.py classes --out classes.json
    python rust/port.py module <name> <handler> [<handler> ...]

The first sorts every read route into simple, own logic and Python, with reasons and warning signs
(no page limit, query in a loop, unstable sort, filter without an index, write on a read). The
second writes `src/generated.rs` (records, column lists, query readers, declarations) and
`rust/compare/generated/<name>.py` (rows and cases). It refuses, with the reason, what it does not
understand. Yours are `src/lib.rs` with one function per handler name, holding the SQL, and
`rust/compare/cases/<name>.py`, which imports `ROWS` and `CASES`, seeds with `kit.put` and adds what
is particular to the module: checks of the order, unusual amounts, text by language. A handler with
an id in its path has to check the project of its record itself.

## Compare with Python

Start Python on a database whose name contains `compare` (it is emptied), with `JWT_SECRET` and
`JWT_PREVIOUS_SECRETS` set, and in the same environment run

    python rust/compare/compare.py --python http://127.0.0.1:8000 --server rust/target/debug/oe-server

All modules share one database and the project `shared`. A seed that adds rows there to a table of
another module changes what that module's cases count: put them into another project. The run fails
on such rows unless `rust/compare/shared_rows.txt` records them.

`--scale 100000` seeds more rows. A difference that is meant to be there is an `Intended` with a
reason and the fields it may show in; the run fails on any other, when an intended one is gone,
and when a route that is on is slower than Python at the median. A write runs on both servers on the
same data, and every changed row and event has to be equal (`writes.py`).

The case file of a write names in `BODY` a good body, by path or by `"POST /path"`. `{project_id}`
in it stands for the project of the case and `{x}` for `world.objects["x_<project>"]`; `RECORDS` does
the same for a path whose record belongs to a project. `Case.again` sends a request twice,
`Case.together` several at once, `Case.then` asks other things right after it, and `Case.leaves` says
which rows change. A record of its own for one route is named by its path in `RECORDS`, and `MISSING`
says that Python answers for an unknown one. Every event of the outbox has to be heard exactly once,
those of one object in their order. Where Python takes no lock and does a thing several times,
`Case.python_repeats` asks Rust to do it once. For a route in `IN_STEPS`, where Python changes a row in
several steps of one request, only the row in the end counts. `Case.alone` asks Rust without Python, for
requests at once where Python loses a change.

A push to `wip/rust-**` gets the quick check: every case of the modules the branch changed or can
reach (`choose.py`), and the time of the routes of the changed ones. It says "QUICK ... not enough to
join". `main`, `wip/rust-base-**` and a manual start without modules get the full comparison in parallel parts
(`workers.py` runs four on each machine, split by `seconds.json`; a part that is cut off still reports the modules it finished), and
`complete.py` fails unless every route was compared and every read timed exactly once. The quick
check of modules you name is `gh workflow run rust.yml --ref <branch> -f only=ncr,rfi`, or `--only
ncr,rfi --rounds 12` on your own servers.
