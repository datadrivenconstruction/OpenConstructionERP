# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Optional embedded PostgreSQL runtime - a real PG16 in-process, no Docker.

Boots a PostgreSQL 16 cluster from the ``pixeltable-pgserver`` wheel (bundled PG
binaries) and points the app's ``DATABASE_URL`` / ``DATABASE_SYNC_URL`` at it, so
the whole app runs on PostgreSQL with zero external setup. This is the default
runtime; the operator opts out only by supplying an external ``DATABASE_URL`` or
setting ``OE_USE_EMBEDDED_PG`` to a falsy value (see :func:`is_requested`).

The cluster's data directory is ``<data_dir>/pgdata`` so it survives restarts.
On first boot ``initdb`` runs once (a few seconds); subsequent boots attach to the
existing cluster.

Ordering contract
~~~~~~~~~~~~~~~~~
``app.database`` builds the SQLAlchemy engine from ``settings.database_url`` at
*import time*. :func:`boot` therefore MUST run before the first ``from app...``
import that pulls in ``app.database`` (and before ``get_settings()`` is cached).
The CLI calls it from ``_setup_env``, which every command runs before importing
any app module - so the contract holds for ``serve``/``init-db``/``seed``.

Single-process only: run ONE uvicorn worker with embedded PG (the default). For
multi-worker deployments use an external PostgreSQL and set ``DATABASE_URL``
directly.
"""

from __future__ import annotations

import contextlib
import locale
import logging
import os
import shutil
import socket
import struct
import subprocess
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple

logger = logging.getLogger(__name__)

# How far the recorded postmaster start time may sit from the actual creation
# time of the process holding that PID before we call the PID recycled. The
# two are written within the same second on a healthy cluster, so this is
# generous rather than tight; it only has to separate the same process from a
# different one.
_PID_START_TOLERANCE_SECONDS = 10.0

# How long a cluster that has just been handed back as ready gets to answer a
# connection before we treat it as absent. A healthy one answers on the first
# try, and a genuinely recovering one never reaches here because get_server()
# raises and the recovery path waits it out on the patient budget instead.
_READY_PROBE_SECONDS = 20.0

#: Module-level handle to the running server, kept so :func:`shutdown` can stop it.
_server = None

#: Set by :func:`retain` when something outside the application owns the cluster's
#: lifetime, so an application shutdown inside that owner's run leaves it running.
_retained = False

#: Set by :func:`boot` when it can name the reason it refused to start. The CLI
#: prints this in place of its generic "reinstall and try again" advice, which is
#: wrong for the failures we can diagnose precisely - see
#: :func:`data_dir_version_conflict`, where reinstalling makes the mismatch worse
#: rather than better. ``None`` means "no specific diagnosis", not "no failure".
_fatal_detail: str | None = None

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}

#: Support contact surfaced (in the log) when embedded PostgreSQL cannot start.
_CONTACT_EMAIL = "info@datadrivenconstruction.io"

#: Name of the logger ``pixeltable-pgserver`` writes everything through. Both of
#: its emitters (``postgres_server`` and ``pgexec``) take this one name, so a
#: filter here sees every record the library produces.
_PGSERVER_LOGGER = "pixeltable_pgserver"

#: Longest record this module lets ``pixeltable-pgserver`` put on our stream.
#:
#: Generous for any real message that library writes, and tiny beside the one it
#: writes when a start fails: the entire contents of ``<pgdata>/log``, a file
#: ``pg_ctl -l`` only ever appends to and nothing truncates. See
#: :class:`_PgLogEchoCap` for what that costs a user.
_PG_LOG_ECHO_LIMIT = 8000

#: How often a slow crash recovery repeats that it is still recovering.
#:
#: Short enough that the desktop launcher's "no progress for a while" timeout
#: can be far shorter than the boot budget without ever abandoning a cluster
#: that is genuinely working, and long enough that the log stays readable.
_RECOVERY_HEARTBEAT_SECONDS = 15.0


def emit_stage(stage: str, status: str, detail: str = "") -> None:
    """Emit one machine-readable boot-progress marker on stdout (and the log).

    The desktop launcher (Tauri shell) pumps the sidecar's stdout into its own
    diagnostic log and parses these ``STAGE:`` lines to drive the visible boot
    checklist, so the user always sees which step is running and exactly where a
    startup failure happened. The format is deliberately simple and stable:

        ``STAGE:<stage>:<status>[:<detail>]``

    where ``stage`` is a short identifier (``pg``, ``migrate``, ``server`` ...),
    ``status`` is one of ``start`` / ``progress`` / ``done`` / ``fail``, and the
    optional ``detail`` is free human text (no newlines, no colons are required
    to be escaped because the consumer splits on the first three only).

    Best effort: never raises, so progress reporting can never break startup.
    """
    try:
        clean_detail = detail.replace("\n", " ").replace("\r", " ").strip()
        line = f"STAGE:{stage}:{status}"
        if clean_detail:
            line += f":{clean_detail}"
        # stdout is the transport the launcher watches; flush so the marker is
        # delivered immediately rather than sitting in a block buffer.
        print(line, flush=True)
        logger.info(line)
    except Exception:  # noqa: BLE001
        pass


def is_requested() -> bool:
    """True when the app should run on the embedded PostgreSQL cluster.

    Embedded PostgreSQL is the **default** runtime - a fresh
    ``openconstructionerp serve`` boots a real in-process PG16 (no Docker). The
    operator opts out in either of two ways, checked in order:

    * an explicit ``DATABASE_URL`` in the environment - "use my own database",
      so we never override it with an embedded cluster;
    * ``OE_USE_EMBEDDED_PG`` set to a falsy value (``0``/``false``/``no``/``off``)
      - explicit opt-out (typically paired with an external PG set via
      ``DATABASE_URL``, which is also covered by the rule above).

    Otherwise (the default, and any truthy ``OE_USE_EMBEDDED_PG``) it returns
    ``True``. An explicit truthy ``OE_USE_EMBEDDED_PG`` wins over an ambient
    ``DATABASE_URL`` (the two together are contradictory; the explicit flag is
    the clearer intent).
    """
    explicit = os.environ.get("OE_USE_EMBEDDED_PG", "").strip().lower()
    if explicit in _TRUTHY:
        return True
    if os.environ.get("DATABASE_URL", "").strip():
        return False
    if explicit in _FALSY:
        return False
    return True


def is_running() -> bool:
    """True once :func:`boot` has successfully started a cluster this process."""
    return _server is not None


def cluster_postmaster_pid(data_dir: Path | str) -> int | None:
    """The live postmaster serving ``data_dir``, or ``None`` when there is none.

    :func:`is_running` answers about *this* process. This answers about the
    machine, which is a different question and the one an upgrade has to ask: it
    runs in its own short-lived interpreter, and the cluster it is about to
    overwrite the binaries of was started by somebody else's, a launcher or a
    desktop build or an earlier ``serve``.

    A recorded pid whose process is gone reads as no cluster, which is the point
    of asking the operating system rather than trusting the file. The pidfile
    outlives an unclean stop and is exactly the leftover that would otherwise
    make an upgrade refuse for no reason.

    A pid that is alive but belongs to something else reads as no cluster too,
    for the same reason and more sharply. Refusing wrongly is the expensive
    error here, because the user can never upgrade at all, while allowing
    wrongly is recoverable. Operating systems reuse process identifiers and
    Windows reuses them quickly, so a pidfile naming a number some unrelated
    service now holds would otherwise refuse every upgrade, permanently, on
    exactly the machines most in need of one.
    """
    try:
        pgdata = resolve_pgdata(data_dir)
        pid = _read_pidfile_pid(pgdata)
        if pid is None or not _pidfile_owner_is_live(pgdata, pid):
            return None
        return pid
    except Exception:  # noqa: BLE001
        # Never let this answer be the reason an upgrade cannot start. Unknown
        # means "no reason to refuse", and the plain upgrade path is safe.
        logger.debug("could not read the embedded cluster pidfile in %s", data_dir, exc_info=True)
        return None


def last_fatal_detail() -> str | None:
    """Return the specific reason the last :func:`boot` refused, when it had one.

    :func:`boot` never raises and reports failure as ``False``, which tells the
    caller that something went wrong and nothing about what. For the failures it
    can actually name it also records the explanation here, so the CLI can print
    that instead of the generic advice it would otherwise give. ``None`` means
    boot had no specific diagnosis to offer, not that it succeeded.
    """
    return _fatal_detail


def boot(data_dir: Path | str) -> bool:
    """Boot embedded PostgreSQL and point DATABASE_URL/DATABASE_SYNC_URL at it.

    Idempotent (a second call is a no-op once running). Never raises: on any
    failure it logs and returns ``False``. There is no SQLite fallback, so a
    ``False`` here is fatal at the CLI layer (``_setup_env`` exits with an
    actionable message). Returns ``True`` on success.
    """
    global _server, _fatal_detail
    if _server is not None:
        return True
    _fatal_detail = None

    try:
        import pixeltable_pgserver as pgserver
        from sqlalchemy.engine import make_url
    except Exception as exc:  # noqa: BLE001
        # pixeltable-pgserver is in requirements-desktop.lock, so a bundle that
        # cannot import it is damaged rather than merely lean. DESKTOP_REPAIR
        # and not DESKTOP_NO_EXTRA: the latter would tell the reader this build
        # never carried the package, which is the opposite of what is wrong.
        from app.core.self_upgrade import repair_hint  # noqa: PLC0415

        hint = repair_hint(
            "reinstall the package: pip install --upgrade --force-reinstall "
            "openconstructionerp, or install pixeltable-pgserver directly"
        )
        emit_stage(
            "pg",
            "fail",
            f"The database engine is missing from this installation ({type(exc).__name__}). "
            f"Reinstalling the application should fix this.",
        )
        logger.error(
            "embedded PostgreSQL requested but pixeltable-pgserver is not importable (%s): %r",
            hint,
            exc,
        )
        return False

    _install_safe_pgexec()
    relocate_bundled_binaries()
    pgdata = resolve_pgdata(data_dir)
    if pgdata != Path(data_dir).expanduser() / "pgdata":
        logger.info(
            "the data directory %s is not an ASCII path, which the bundled PostgreSQL cannot rely on "
            "on Windows; keeping the database cluster at %s instead",
            data_dir,
            pgdata,
        )
        _prepare_relocated_pgdata(Path(data_dir).expanduser(), pgdata)

    # Windows only: refuse a first initdb whose files Windows will not let it
    # open, and say so with the number in it. See windows_path_limit_problem for
    # what the reader is told today, which is that their installation may be
    # corrupt and that they should download it again.
    #
    # Measured BEFORE the mkdir below rather than after. On a data directory over
    # the limit that mkdir is the call that fails first, and it fails with "data
    # dir unavailable", which is the same unactionable answer one layer up; a
    # check placed after it would be dead code on exactly the machines it is
    # written for.
    #
    # Only while the cluster still has to be created, and PG_VERSION is how that
    # is read. Worth stating why, because the obvious reason is the wrong one and
    # was written here before: "the paths were once short enough to work" is
    # evidence about the DATA directory, and this same gate also lets through a
    # problem measured on the INSTALL directory, which a deeper reinstall can
    # have changed underneath a data directory that never moved.
    #
    # What actually licenses it is that the deep names are needed to CREATE the
    # cluster. initdb derives its support directory from its own executable and
    # scans the whole timezone tree to identify the machine's zone, which is
    # where _PGINSTALL_LONGEST_RELATIVE comes from. A postmaster attaching to a
    # cluster that exists does neither: it opens no bki, and it reads only the
    # one zone file its configuration names rather than walking the tree. Not
    # "opens nothing deep" - a zone with a long enough name is still a way for
    # this to bite after creation, which is why the branch below stays a warning
    # and not silence. So PG_VERSION reads as "initdb is not about to run", and
    # that is a statement about the install directory too.
    #
    # Kept as a warning rather than tightened into a refusal because a machine
    # measured at 211 characters, over the 195 quoted at it, booted through
    # migration to healthy. Refusing it would break a working install to make the
    # arithmetic look tidy. Refusing to open a database that opened yesterday
    # would be a worse bug than the one this fixes.
    #
    # It is not hypothetical: reinstalling into a deeper directory while keeping
    # the data directory reaches it. "openconstructionerp doctor" runs the same
    # measurement with no such gate, which is where that user finds it.
    too_deep = windows_path_limit_problem(pgdata)
    if too_deep is not None:
        if (pgdata / "PG_VERSION").exists():
            logger.warning("%s", too_deep.message)
            # Say which of the two outcomes this is and what decided it. Both
            # branches used to emit this identical paragraph, so the length and
            # the limit in it read as the whole rule - and they are not the rule.
            # Three installs measured on one Windows machine: 213 characters
            # refused, 207 refused, 211 started and ran. All three were over the
            # same 195, and what separated them was this PG_VERSION, not their
            # length. A reader who is shown only the arithmetic concludes the
            # arithmetic is broken, or shortens 213 to 207 and gets the same
            # refusal for the same reason they were never told.
            logger.warning(
                "Starting anyway: the local database in %s already exists, so it is not being "
                "created now and creating it is the step that needs those names to fit. The same "
                "path becomes a refusal if this data directory is ever recreated, on a new machine "
                "or after deleting it, so the folder above is still worth shortening.",
                pgdata,
            )
        else:
            _fatal_detail = too_deep.message
            # The stage detail carries both numbers, because on the desktop the
            # launcher checklist is the only surface this reader has and the
            # paragraph above goes to a log file they are not reading. The
            # numbers lead and the path trails, because the path is over 200
            # characters by construction and the checklist line does not wrap:
            # whichever half comes last is the half that runs off the edge, and
            # a reader who can see only one half needs the one they can act on.
            #
            # It names creating the database rather than calling the number a
            # maximum, because the branch above starts on paths over it.
            emit_stage(
                "pg",
                "fail",
                f"path too long to create the local database: {too_deep.length} characters, and "
                f"{too_deep.limit} is the most that fits, for {too_deep.directory}",
            )
            logger.error("%s", too_deep.message)
            return False

    # Create the directory that HOLDS the cluster, and stop there: initdb makes
    # ``pgdata`` itself. It used to be created here too, and on Windows that is
    # what broke it. initdb re-executes itself under a restricted token (it drops
    # the Administrators SID so a cluster is never created by an administrator),
    # and that child then cannot always write a directory the parent process
    # made. Handed an existing directory it takes its "fixing permissions on
    # existing directory" path and dies on the chmod - observed on every Windows
    # shard of the backend matrix, where the run account is an elevated
    # administrator: ``could not change permissions of directory "...": Permission
    # denied``. Handed a path that is not there yet it creates it, owns what it
    # created, and never chmods anything of ours.
    #
    # Everything downstream already tolerates an absent cluster dir, because it
    # had to: on a fresh machine none of this exists until initdb has run.
    try:
        pgdata.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        emit_stage(
            "pg",
            "fail",
            f"Cannot create the data directory at {pgdata.parent}: {exc}",
        )
        logger.error("embedded PostgreSQL data dir unavailable at %s: %r", pgdata, exc)
        return False

    # Settle major-version compatibility before anything touches the cluster.
    # The postmaster would refuse this directory anyway, but it refuses from
    # inside the retry loop below, where the reason is buried under three
    # attempts and reported as "the local database could not be started" - and
    # the generic advice attached to that failure is to reinstall, which on a
    # version bump is what caused it. Answering here means the user is told
    # which two versions disagree while every byte of their data is still on
    # disk, and is offered the recoveries that keep it before the one that does
    # not. A directory we cannot read a version from is not a conflict, so a
    # fresh install (no PG_VERSION yet) walks straight past this.
    conflict = data_dir_version_conflict(pgdata)
    if conflict is not None:
        _fatal_detail = conflict.message
        # The stage detail names both versions, not just the fact that they
        # differ. This is the desktop app's failure - a bundled-PG bump is what
        # strands an existing cluster - and on the desktop the only surface the
        # user sees is the launcher checklist, which renders this string. The
        # paragraph below it goes to the log file, which somebody stuck on a
        # window that will not open is not reading.
        emit_stage(
            "pg",
            "fail",
            f"The local database was created by PostgreSQL {conflict.found}; "
            f"this build ships PostgreSQL {conflict.expected}",
        )
        logger.error("%s", conflict.message)
        return False

    # Debris from an initdb killed after bootstrap carries a PG_VERSION, so it
    # reads as created, initdb is skipped and the postmaster refuses it forever.
    _set_aside_never_started_cluster(pgdata)

    # pixeltable-pgserver hard-codes a 10s ``pg_ctl start -w`` timeout
    # (postgres_server.py). After an unclean shutdown (force-kill, crash, power
    # loss) PostgreSQL replays its WAL on the next boot. On a large cluster that
    # replay also fsyncs every file in the data directory, which can take SEVERAL
    # MINUTES (observed ~140s on a 1.2 GB cluster on Windows). The 10s pg_ctl
    # wait therefore always times out, and pixeltable's pidfile parser then
    # raises AssertionError because, while recovery is in progress, PostgreSQL
    # writes only the first lines of postmaster.pid (the port/status lines are
    # added once it is ready) -- so the file does not yet have the 8 lines the
    # parser asserts on. Both failures mean a fixed-attempt retry gives up long
    # before recovery finishes, the sidecar exits, and the desktop window shows
    # nothing.
    #
    # The robust fix: launch the postmaster ourselves once, then WAIT for the
    # cluster to actually accept connections (probing the real port, not the
    # fragile pidfile) for a generous window, and only then hand off to
    # get_server(), which now simply attaches to the already-running, ready
    # postmaster (no pg_ctl, no timeout, complete pidfile).
    resolved_pgdata = pgdata.expanduser().resolve()

    try:
        from pixeltable_pgserver.postgres_server import PostgresServer as _PS
    except Exception:  # noqa: BLE001
        _PS = None

    # A leftover postmaster.pid whose process is gone (the usual aftermath of a
    # force-kill) makes pixeltable take its slower "found a pid file but server
    # not running" path; clearing it first keeps boot on the clean-start path.
    _clear_stale_pidfile(resolved_pgdata)

    # Embedded PG must initialise with an ASCII-safe locale. PostgreSQL's initdb
    # rejects a locale *name* that contains non-ASCII characters, and the bundled
    # initdb otherwise inherits the operating-system locale. On a Turkish Windows
    # box that locale is "Turkish_Türkiye.1254": initdb aborts with `locale name
    # ... contains non-ASCII characters`, then pixeltable crashes a second time
    # decoding that CP1254 error text as UTF-8, and the cluster is left stuck
    # "Recovering the local database" forever. Force the C locale for every PG
    # child process, and pre-create the cluster ourselves with an explicit
    # --locale=C so pixeltable's own (locale-inheriting) initdb is skipped: on
    # Windows env vars do NOT override the OS locale that initdb reads.
    #
    # Order matters. Pre-creating the cluster is also what gives us a
    # postgresql.conf to write before the postmaster first starts, which the
    # settings below need to be effective on a fresh machine. All three are
    # no-ops once the cluster exists and is configured.
    _apply_ascii_locale_env()
    _pre_initialize_cluster(resolved_pgdata)
    # _pre_initialize_cluster sets _fatal_detail when it finds a condition that
    # no retry can fix (disk full, binary quarantined). Continuing into the
    # retry loop would waste time on doomed attempts and overwrite the specific
    # STAGE:pg:fail with a generic one.
    if _fatal_detail is not None:
        return False
    _apply_server_settings(resolved_pgdata)

    # Note how far the cluster's log had already grown, after the last step that
    # can shrink it (_clear_incomplete_cluster empties the whole directory) and
    # before the first that can grow it. pixeltable-pgserver logs the WHOLE of
    # that file when pg_ctl fails, and the file is appended to for the life of
    # the installation, so without this the launcher shows the user every start
    # they have ever had, on every start. See _PgLogEchoCap.
    _cap_pg_log_echo(resolved_pgdata)

    emit_stage("pg", "start", "Starting embedded PostgreSQL")

    # Window for the whole bring-up, including a possibly slow crash recovery.
    # Override with OE_PG_BOOT_TIMEOUT (seconds) for very large clusters or slow
    # disks. 600s comfortably covers multi-minute fsync-based recovery. This is
    # the PATIENT budget a genuinely recovering cluster gets; it is SHARED across
    # the bounded retry below, so retrying never multiplies the total wait.
    boot_timeout = _int_env("OE_PG_BOOT_TIMEOUT", 600)
    deadline = time.monotonic() + boot_timeout

    # Bounded retry around the bring-up. A transient failure to come up (a brief
    # file lock, an antivirus scan mid-start, a leftover "server does not shut
    # down" pidfile) is retried a few times with a short backoff before we give
    # up, so one flaky start becomes a clean retry instead of an opaque crash.
    # Capped by OE_PG_BOOT_ATTEMPTS (default 3, hard-limited to 1..5) so we never
    # loop forever; the only added wait is the short backoff between attempts. A
    # genuinely recovering cluster never reaches a second attempt - _boot_once
    # waits it out patiently within the shared deadline and returns success.
    attempts = min(max(_int_env("OE_PG_BOOT_ATTEMPTS", 3), 1), 5)
    srv: object | None = None
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        # A leftover pidfile from a dead postmaster (force-kill / crash / the
        # "server does not shut down" case) pushes pixeltable onto its slow path;
        # clear it before every attempt so each retry starts from a clean state.
        _clear_stale_pidfile(resolved_pgdata)
        srv, last_exc = _boot_once(pgserver, pgdata, resolved_pgdata, _PS, deadline)
        if srv is not None:
            break
        if attempt < attempts and time.monotonic() < deadline:
            backoff = min(1.5 * attempt, 3.0)
            logger.warning(
                "embedded PostgreSQL bring-up attempt %d/%d failed (%r); retrying in %.1fs",
                attempt,
                attempts,
                last_exc,
                backoff,
            )
            emit_stage(
                "pg",
                "progress",
                f"Restarting the local database (attempt {attempt + 1} of {attempts})",
            )
            time.sleep(backoff)

    if srv is None:
        emit_stage("pg", "fail", _pg_failure_detail(resolved_pgdata, last_exc))
        logger.error(
            "embedded PostgreSQL failed to start at %s after %d attempt(s): %r. The real "
            "cause is in the PostgreSQL log at %s and the launcher log at %s. If this keeps "
            "happening, reinstall the package or send those two logs to %s.",
            pgdata,
            attempts,
            last_exc,
            resolved_pgdata / "log",
            _launcher_log_path(),
            _CONTACT_EMAIL,
        )
        return False

    emit_stage("pg", "done", "Embedded PostgreSQL ready")

    try:
        # get_uri() is portable: TCP loopback on Windows, a unix socket on
        # Linux/macOS. Swap only the SQLAlchemy driver - never hand-parse it.
        base = make_url(srv.get_uri())

        # Pin a TCP loopback host to the IPv4 literal 127.0.0.1.
        #
        # On Windows the embedded postmaster is launched by pixeltable-pgserver
        # with ``-h "127.0.0.1"``, so it listens on IPv4 loopback ONLY (never on
        # IPv6 ``::1``). But get_uri() can hand back a loopback *name*
        # ("localhost") read from postmaster.pid, and on Windows "localhost" may
        # resolve to ``::1`` first - a Windows 11 upgrade can flip the resolver
        # to prefer IPv6. asyncpg then dials ``::1``, where nothing is listening,
        # and the first startup connection is refused with WinError 1225 even
        # though the cluster is up and healthy. That is exactly the reported
        # failure: the "Embedded PostgreSQL ready" stage passed (our readiness
        # probe in _wait_until_connectable connects to 127.0.0.1 explicitly), yet
        # "Starting the application server" died on the first asyncpg connect.
        # Rewriting a loopback host to 127.0.0.1 makes the app URL agree with the
        # address the server actually listens on and with the readiness probe.
        #
        # This only touches the TCP (Windows) embedded path: on Linux/macOS
        # get_uri() returns a unix-socket URI whose host is None (the socket dir
        # lives in the query string), so the guard below is skipped and that path
        # is unchanged. An external/remote DATABASE_URL the operator set never
        # reaches here - boot() runs solely for the embedded cluster.
        if (base.host or "").lower() in {"localhost", "::1", "ip6-localhost", "127.0.0.1"}:
            base = base.set(host="127.0.0.1")

        async_url = base.set(drivername="postgresql+asyncpg")
        sync_url = base.set(drivername="postgresql+psycopg2")
        os.environ["DATABASE_URL"] = async_url.render_as_string(hide_password=False)
        os.environ["DATABASE_SYNC_URL"] = sync_url.render_as_string(hide_password=False)
    except Exception as exc:  # noqa: BLE001
        emit_stage(
            "pg",
            "fail",
            f"The database started but could not be connected to: {type(exc).__name__}: {exc}",
        )
        logger.error("embedded PostgreSQL booted but URL wiring failed: %r", exc)
        try:
            srv.cleanup()
        except Exception:  # noqa: BLE001
            pass
        return False

    _server = srv
    # Also prune on the way in, not only on the way out. A machine whose
    # graceful stop keeps failing falls back to ending the process tree and
    # never reaches the shutdown path, so shutdown-only pruning would leave it
    # accumulating holders forever. Starting is the one moment every install
    # reaches.
    _prune_dead_holders(srv)
    logger.info("embedded PostgreSQL ready (data dir: %s)", pgdata)
    return True


@contextmanager
def _heartbeat_while_blocked(pgdata: Path, deadline: float) -> Iterator[None]:
    """Keep reporting progress for as long as the wrapped call has not returned.

    ``pgserver.get_server()`` is one call that can run for many minutes, and
    while it runs this process writes nothing the desktop launcher can see. That
    is not an oversight in the library: it reports each step it takes, but every
    one of those reports is a ``logging`` call at INFO level, and the embedded
    cluster is brought up *before* the application configures logging, so they
    are handled by ``logging.lastResort``, which passes WARNING and above and
    drops the rest. The result on a cluster replaying its write-ahead log is a
    single call that is silent for as long as the replay takes.

    The launcher gives up on a backend that has said nothing for four minutes,
    so that silence is what killed a user's install while it was working. The
    other long wait in this module, :func:`_wait_until_connectable`, already
    reports itself for the same reason, but it is only reached once
    ``get_server()`` has *raised*. This covers the call itself, which is the
    window where the silence actually falls.

    Two properties matter more than the message:

    * The ticking runs on a separate thread and the wrapped call does not move.
      ``pixeltable-pgserver`` shells out to ``pg_ctl`` and ``initdb`` from the
      calling thread; running that off the main thread would risk turning a slow
      start into a hard failure, and a slow start is exactly the case being
      rescued here.
    * It stops at ``deadline``, the same budget the whole bring-up shares. A
      heartbeat with no end would defeat the launcher's quiet timeout outright,
      which is a worse bug than the one it fixes: a start that genuinely never
      finishes has to be given up on. When the budget is spent this goes quiet
      again and the launcher's own limits take over.
    """
    started = time.monotonic()
    stop = threading.Event()
    probe_failed = False

    def tick() -> None:
        nonlocal probe_failed
        while True:
            # Read the interval each turn rather than binding it once, and wait
            # on the event rather than sleeping, so the wrapped call returning
            # ends this immediately instead of after one more full interval.
            if stop.wait(_RECOVERY_HEARTBEAT_SECONDS):
                return
            now = time.monotonic()
            if now >= deadline:
                return
            # Both numbers are measured, not estimated. No percentage is
            # reported because none is known: neither this module nor the
            # library can say how much of a replay is done.
            waited = int(now - started)
            left = max(int(deadline - now), 0)
            try:
                # The only phase question that can be answered from here, and
                # it is answered by what is on disk rather than by guessing:
                # either a live postmaster owns the data directory, in which
                # case the database process is up and has not finished starting,
                # or none does and this is still initdb or the launch itself.
                phase = (
                    "Waiting for the local database to finish starting up"
                    if _postmaster_recovering(pgdata)
                    else "Setting up the local database"
                )
            except Exception as exc:  # noqa: BLE001
                # A heartbeat that dies quietly reproduces the bug it exists to
                # prevent, so an unreadable pidfile costs the phase name and
                # nothing else. Logged once; this runs every few seconds.
                if not probe_failed:
                    probe_failed = True
                    logger.warning("cannot tell which start-up phase the cluster is in: %r", exc)
                phase = "Starting the local database"
            emit_stage("pg", "progress", f"{phase} ({waited}s so far, {left}s left)")

    worker = threading.Thread(target=tick, name="oe-pg-boot-heartbeat", daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        # Bounded so a wedged ticker can never hold up the boot it reports on.
        worker.join(timeout=5.0)


def _boot_once(
    pgserver: ModuleType,
    pgdata: Path,
    resolved_pgdata: Path,
    ps_cls: type | None,
    deadline: float,
) -> tuple[object | None, Exception | None]:
    """One embedded-PostgreSQL bring-up attempt, sharing the overall ``deadline``.

    Returns ``(server, None)`` as soon as ``get_server()`` hands back a live
    cluster, or ``(None, last_exc)`` when this attempt could not bring one up.

    A ``get_server()`` failure is triaged before we decide how long to wait:

    * If a **live postmaster** owns the data dir, the cluster is replaying WAL
      (slow crash recovery), so we wait it out patiently until the shared
      deadline, then re-attach - the existing, deliberate behaviour.
    * If **no live postmaster** is there, the bring-up genuinely failed (a
      missing binary, an antivirus lock, a half-written data dir). We return at
      once so the caller can reset and retry, instead of blocking the whole
      recovery window on a cluster that never started - the old code's opaque
      multi-minute hang on exactly this class of transient failure.

    The ``get_server()`` call itself is wrapped in
    :func:`_heartbeat_while_blocked`, because the triage above only begins once
    that call comes back and the call is free to take the entire budget first.
    """
    last_exc: Exception | None = None
    probe = 0
    while time.monotonic() < deadline:
        probe += 1
        try:
            # The call is silent on the stream the launcher watches and can run
            # for minutes; the heartbeat is what stops a working start from
            # being mistaken for a wedged one. It exits with the ``with`` block,
            # so it is already stopped by the time the handler below emits its
            # own marker and the two can never overlap.
            with _heartbeat_while_blocked(resolved_pgdata, deadline):
                server = pgserver.get_server(str(pgdata))
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            # The first get_server() launches the postmaster, which keeps
            # recovering in the background even though pg_ctl/the parser raised.
            # Evict the half-built handle pixeltable cached (keyed by resolved
            # pgdata) so the next get_server() re-reads the cluster state.
            if ps_cls is not None:
                try:
                    ps_cls._instances.pop(resolved_pgdata, None)
                except Exception:  # noqa: BLE001
                    pass

            # No live postmaster => not a slow recovery but a hard/transient
            # bring-up failure. Fail this attempt fast so the caller can fully
            # reset (clear leftovers) and retry within the shared window.
            if not _postmaster_recovering(resolved_pgdata):
                return None, last_exc

            remaining = int(deadline - time.monotonic())
            logger.warning(
                "embedded PostgreSQL not ready yet (probe %d, %ds left); crash recovery "
                "may be replaying WAL -- waiting: %r",
                probe,
                max(remaining, 0),
                exc,
            )
            emit_stage(
                "pg",
                "progress",
                f"Recovering the local database, this can take a few minutes ({max(remaining, 0)}s left)",
            )

            # Wait for the postmaster to actually accept connections (recovery
            # complete). When it does, loop straight back into get_server(),
            # which now attaches cleanly. If it never does within the window we
            # return the failure so the caller can decide whether to retry.
            if not _wait_until_connectable(resolved_pgdata, deadline):
                return None, last_exc
            # A short floor between get_server() retries: if the port is already
            # open but get_server() still raised (a brief pidfile race), this
            # keeps the loop from spinning hot while the pidfile finishes.
            time.sleep(1.0)
        else:
            # get_server() returning means we were handed a server object. It
            # does not mean a server is there. Attaching reads the cluster's own
            # files, so a data directory left describing a postmaster that no
            # longer exists hands back a perfectly well formed handle onto a
            # port where nothing is listening, and the caller then announces the
            # database ready and fails to connect to it in the same breath. That
            # pair of statements is what a user actually saw, twice, on two
            # different data directories.
            #
            # So the happy path proves it the same way the recovery path already
            # does, by opening a socket. On a healthy boot the first connect
            # succeeds and this costs nothing measurable; when it does not, the
            # cluster is not there whatever the files say, and saying so here
            # lets the caller's retry clear the leftovers and start one.
            probe_window = min(_READY_PROBE_SECONDS, max(deadline - time.monotonic(), 0.0))
            if _cluster_answers(resolved_pgdata, probe_window):
                return server, None
            port = _port_from_pidfile(resolved_pgdata)
            last_exc = ConnectionError(
                f"the cluster at {resolved_pgdata} was handed back as ready but nothing answered "
                f"on port {port} within {probe_window:.0f}s"
            )
            logger.warning("embedded PostgreSQL attached but did not answer: %s", last_exc)
            # A cluster that accepts and never speaks is a postmaster left alive
            # by a run that died after starting it. Nothing else in this module
            # can clear it: the pidfile names a live process, so the stale-pidfile
            # sweep correctly leaves it alone, and every retry attaches straight
            # back onto it. Stopping it here is what turns this from a clearer
            # error into a machine that starts, which is the difference the user
            # actually experiences.
            _stop_mute_postmaster(resolved_pgdata)
            # Drop the handle pixeltable cached for this data directory, or the
            # next attempt is given the same unusable one straight back.
            if ps_cls is not None:
                try:
                    ps_cls._instances.pop(resolved_pgdata, None)
                except Exception:  # noqa: BLE001
                    pass
            return None, last_exc
    return None, last_exc


def _int_env(name: str, default: int) -> int:
    """Read a positive integer from the environment, falling back on parse errors."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _read_pidfile_pid(pgdata: Path) -> int | None:
    """Return the postmaster PID recorded in ``postmaster.pid``, or ``None``."""
    pidfile = pgdata / "postmaster.pid"
    try:
        first = pidfile.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
        return int(first)
    except (OSError, IndexError, ValueError):
        return None


def _pid_alive_windows(pid: int) -> bool | None:
    """Ask Windows whether ``pid`` names a process. ``None`` when it will not say.

    Opening the process answers directly. A refusal that names an invalid
    parameter is Windows saying no such process; a refusal that names access
    denied is Windows saying the process exists and belongs to someone else,
    which for our purposes is alive. When the handle opens, the exit code
    distinguishes a running process from one that has ended but is still held
    open by its parent, which is a case a name-based check gets wrong.
    """
    try:
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259
        error_invalid_parameter = 87
        error_access_denied = 5

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            if err == error_invalid_parameter:
                return False
            if err == error_access_denied:
                return True
            return None
        try:
            code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                # A process that genuinely exited with 259 reads as alive here.
                # That is the harmless direction: the entry is kept.
                return code.value == still_active
            return None
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return None


def _pid_alive(pid: int) -> bool:
    """Best-effort check whether a process with ``pid`` currently exists.

    ``psutil`` answers this well, and it arrives transitively rather than by our
    own declaration: ``pixeltable-pgserver`` is a base dependency of this
    project and requires ``psutil>=5.9.0`` outright, so every install that has
    the embedded cluster has psutil with it. That makes it present, not
    promised. No requirement of ours names it: the one place it is pinned,
    ``requirements-desktop.lock``, records it as resolved *via*
    ``pixeltable-pgserver``, and would stop pinning it the next time that lock
    is compiled against an upstream that no longer wants it. So it lasts exactly
    as long as a requirement we do not control, and the day that changes this
    function would stop being able to answer with no line changing here.

    Both callers guard something around a live postmaster, and a check that
    quietly stops checking is worse than one that is merely approximate, so ask
    the standard library first - it answers the same question and needs nothing
    installed - and treat psutil as the refinement that fills in what it cannot
    reach.

    Uncertainty answers yes. Both callers do something destructive when told
    no, deleting a pidfile and forgetting a recorded holder, and doing either
    to a live postmaster is far worse than doing neither.
    """
    if pid <= 0:
        return False
    if os.name == "nt":
        answer = _pid_alive_windows(pid)
        if answer is not None:
            return answer
    else:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            # It exists and belongs to another user.
            return True
        except OSError:
            pass
    try:
        import psutil

        return psutil.pid_exists(pid)
    except Exception:  # noqa: BLE001
        return True


def _read_pidfile_start_time(pgdata: Path) -> float | None:
    """Return the postmaster start time recorded in ``postmaster.pid``.

    Line three of the file is the epoch second at which the postmaster started,
    written by PostgreSQL itself. It is what lets us tell the process that wrote
    this file apart from whatever holds that PID now.
    """
    pidfile = pgdata / "postmaster.pid"
    try:
        lines = pidfile.read_text(encoding="utf-8", errors="ignore").splitlines()
        return float(lines[2].strip())
    except (OSError, IndexError, ValueError):
        return None


def _pid_was_recycled(pid: int, recorded_start: float | None) -> bool:
    """True when ``pid`` is alive but is demonstrably not the process that wrote the pidfile.

    Operating systems reuse process identifiers, and Windows reuses them quickly.
    Asking only whether the number is alive therefore answers a different
    question than the one that matters: a pidfile left behind by a force-killed
    postmaster keeps naming a number, and once the system hands that number to
    an unrelated service the file starts describing a process that has nothing
    to do with this cluster. Measured on a real machine: a pidfile written in
    July named a PID held by a licensing service, the check saw a live process,
    kept the file, and the cluster reported itself ready on a port where nothing
    was listening. The backend then refused to start with a connection error,
    and the user was told the database was ready and the server was not.

    Only positive evidence of recycling counts, because the opposite mistake is
    far worse: deleting the pidfile of a genuinely live postmaster invites a
    second one onto the same data directory. Anything unreadable or uncertain
    therefore answers no and the file is kept.
    """
    try:
        import psutil
    except Exception:  # noqa: BLE001
        return False
    try:
        proc = psutil.Process(pid)
        created = proc.create_time()
        name = (proc.name() or "").lower()
    except Exception:  # noqa: BLE001
        # Gone, or we are not allowed to look. Either way this is not evidence.
        return False
    if recorded_start is not None:
        # The recorded time is the stronger signal and answers on its own, so a
        # process whose creation matches it is the one that wrote the file even
        # if we could not make sense of its name.
        return abs(created - recorded_start) > _PID_START_TOLERANCE_SECONDS
    # With no time to compare against, a name we can read that is not a
    # postmaster settles it instead.
    return bool(name) and "postgres" not in name and "postmaster" not in name


def _pidfile_owner_is_live(pgdata: Path, pid: int) -> bool:
    """True when ``pid`` is running and is still the process that wrote the pidfile.

    This is the question every reader of ``postmaster.pid`` in this module is
    actually asking, and it has two halves that are easy to separate by
    accident: is the number alive, and is the thing holding it the postmaster
    that recorded it. A caller that asks only the first half is not asking a
    weaker version of this question, it is asking a different one, and on
    Windows it gets a different answer often enough to matter.

    It lives in one function so the readers cannot drift apart again. They had:
    the deletion path and the shutdown path both refused on recycling while the
    upgrade guard checked liveness alone, so an absent cluster whose pid had
    been handed to another service read as live and refused the upgrade
    forever.

    Uncertainty answers yes, matching :func:`_pid_alive` and
    :func:`_pid_was_recycled`, because every caller that acts on a no does
    something a live postmaster must never receive.
    """
    if not _pid_alive(pid):
        return False
    return not _pid_was_recycled(pid, _read_pidfile_start_time(pgdata))


def _clear_stale_pidfile(pgdata: Path) -> None:
    """Delete ``postmaster.pid`` when the process it names is gone or is no longer it.

    A force-kill or crash leaves the pidfile behind, and the installer's own
    hooks force-kill the sidecar and its children on every install and every
    uninstall, so this is the ordinary aftermath of upgrading rather than a rare
    accident. PostgreSQL itself refuses to start while a pidfile names a live
    process, and pixeltable takes a slower path for one that names a dead PID,
    so clearing it keeps boot on the clean-start path.

    Never removes a pidfile whose postmaster is still alive. A PID that is alive
    but belongs to something else is treated as gone, because that is what it
    is.
    """
    pidfile = pgdata / "postmaster.pid"
    if not pidfile.exists():
        return
    pid = _read_pidfile_pid(pgdata)
    if pid is None:
        return
    if _pidfile_owner_is_live(pgdata, pid):
        return
    reason = f"dead pid {pid}" if not _pid_alive(pid) else f"pid {pid} belongs to another process"
    try:
        pidfile.unlink()
        logger.info("removed stale postmaster.pid (%s) in %s", reason, pgdata)
    except OSError as exc:
        logger.warning("could not remove stale postmaster.pid in %s: %r", pgdata, exc)


def _pg_ctl_path() -> Path | None:
    """The bundled ``pg_ctl``, or ``None`` when it cannot be located.

    Lives in the same ``pginstall/bin`` directory as initdb and the postmaster,
    so it is present wherever they are, including the frozen desktop bundle.
    """
    try:
        from pixeltable_pgserver.utils import POSTGRES_BIN_PATH
    except Exception:  # noqa: BLE001
        return None
    exe = Path(POSTGRES_BIN_PATH) / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
    return exe if exe.is_file() else None


def _same_socket_file(reported: str, expected: Path) -> bool:
    """Whether a path a process reports and a path the pidfile names are one file.

    Compared as written first, because that is what both sides normally hold:
    PostgreSQL binds the directory it was configured with and writes that same
    string into its pidfile. The resolved comparison is the second reading, for
    the platform where a temporary directory is reached through a symlink -
    macOS hands out ``/var/folders/...`` paths whose real location is under
    ``/private`` - so a process bound to one spelling and a pidfile written with
    the other still name the same socket.
    """
    if not reported:
        return False
    expected_str = str(expected)
    if reported == expected_str:
        return True
    try:
        return os.path.realpath(reported) == os.path.realpath(expected_str)
    except (OSError, ValueError):
        return False


def _pid_holds_the_endpoint(psutil: ModuleType, pid: int, port: int, socket_path: Path | None) -> bool:
    """Whether the process itself reports holding this cluster's socket or port.

    Positive identification only. ``False`` here means "this did not answer
    yes", never "this process holds nothing": every platform has cases where a
    socket table cannot be read at all, and an unreadable table must not be
    mistaken for a denial. The caller therefore keeps looking when this says no.

    Asks the process rather than the machine because that is the reading the
    operating system is most willing to give. psutil's machine-wide
    ``net_connections`` on macOS IS this call in a loop over every pid on the
    box (``psutil/_psosx.py``), and that loop catches only ``NoSuchProcess``, so
    the first process owned by root takes the whole enumeration down with
    ``AccessDenied`` - which is why psutil documents the machine-wide reading as
    requiring root there. The per-process reading survives that for a process
    owned by the same user, and the embedded cluster is always started by the
    user asking about it.

    The unix socket is matched before the TCP port, for the reason
    :func:`_probe_cluster` already gives about probing order: a port number is
    something any process on the machine can bind, while the socket path comes
    out of this cluster's own pidfile and belongs to it alone. It is also the
    only endpoint a real cluster has on Linux and macOS, where the postmaster
    pixeltable-pgserver starts has no TCP listener at all. A unix socket carries
    no connection status - psutil reports ``CONN_NONE`` for every family that is
    not TCP - so the path is the whole identification, and filtering these on
    ``LISTEN`` would throw the answer away.
    """
    try:
        proc = psutil.Process(pid)
    except Exception:  # noqa: BLE001
        return False
    # psutil 6 renamed ``Process.connections`` to ``Process.net_connections``
    # and kept the old name as a deprecated alias. pixeltable-pgserver, which is
    # what brings psutil in, asks only for >=5.9, so both spellings are
    # installable and we use whichever this installation has.
    reader = getattr(proc, "net_connections", None) or getattr(proc, "connections", None)
    if reader is None:
        return False
    try:
        connections = reader(kind="all")
    except Exception:  # noqa: BLE001
        # Not allowed to look (a process owned by somebody else), or a platform
        # with no per-process socket table. Neither is evidence.
        return False
    for conn in connections:
        laddr = getattr(conn, "laddr", None)
        if socket_path is not None and isinstance(laddr, str) and _same_socket_file(laddr, socket_path):
            return True
        if getattr(conn, "status", None) == psutil.CONN_LISTEN and getattr(laddr, "port", None) == port:
            return True
    return False


def _owns_the_blocked_port(pid: int, pgdata: Path) -> bool:
    """Whether ``pid`` actually holds the endpoint this cluster's pidfile names.

    The identity question asked causally rather than by reputation. "Is this
    process called postgres" is a guess about a name; "is this the process
    holding the socket we cannot use" is the thing that matters, and it is the
    reason we would end it at all.

    Three readings, strongest first, and every one of them fails CLOSED - unlike
    :func:`_pid_alive`, which fails open. The asymmetry is deliberate: failing
    open there means keeping a pidfile, failing open here means killing a
    process we could not identify.

    1. Ask the process itself which endpoints it holds. This is the only reading
       that answers on all three platforms, and the only one that can see the
       unix socket a real cluster listens on under Linux and macOS.
    2. Ask the machine-wide socket table who holds the TCP port. It is kept for
       what it alone can do: name the holder as somebody ELSE, which is the only
       reading that produces a definite no.
    3. Fall back to the process name. It is a guess about a name rather than an
       answer about an endpoint, and on macOS it is not the rare last resort it
       looks like: reading 2 raises there for an ordinary user, so every pid
       reading 1 did not positively identify arrives here. That is what is left
       of the hole this function exists to close - on that platform alone, a
       PostgreSQL belonging to somebody else on the machine can still be
       green-lit by its name. Closing it means letting reading 1 answer no as
       well as yes, which is safe only once the unix half of it is known to work
       on macOS, and nothing has measured that yet.
    """
    port = _port_from_pidfile(pgdata)
    if port is None:
        return False
    try:
        import psutil
    except Exception:  # noqa: BLE001
        return False

    if _pid_holds_the_endpoint(psutil, pid, port, _unix_socket_path(pgdata)):
        return True

    # The machine-wide table used to be asked FIRST, and alone, under a comment
    # claiming that the per-process view "returns an EMPTY LIST for a process
    # whose handle we do not hold". Re-measured on Windows 11 with psutil 7.2.2:
    # it does not. A foreign listener's own socket table named its port
    # correctly, and even SYSTEM-owned processes came back with a non-empty
    # list. What produced the empty list was asking the wrong pid - a virtualenv
    # launcher re-executes, so the process that was spawned held no sockets at
    # all while its grandchild held the port. That reading was right about what
    # it saw and wrong about why, and building on it cost macOS the check
    # entirely: the machine-wide call needs root there, raises for an ordinary
    # user, and handed the whole decision to the name guess below.
    try:
        for conn in psutil.net_connections(kind="inet"):
            if getattr(conn, "status", None) != psutil.CONN_LISTEN:
                continue
            if getattr(getattr(conn, "laddr", None), "port", None) != port:
                continue
            # Somebody owns this port. If it is our pid the identification is
            # positive; if it is another process then the pidfile is not
            # describing the thing blocking us, and stopping it would be wrong.
            return conn.pid == pid
    except Exception:  # noqa: BLE001
        pass

    # Neither table could answer. What is left is a cluster whose endpoint we
    # cannot see at all, so fall back to asking what the process is. Still fails
    # closed when even that cannot be answered.
    try:
        return "postgres" in psutil.Process(pid).name().lower()
    except Exception:  # noqa: BLE001
        return False


def _stop_mute_postmaster(pgdata: Path) -> bool:
    """Stop a postmaster that holds the port and no longer answers on it.

    This is the recovery half of the mute case, and without it the detection is
    only a better error message. A previous run that died after starting the
    cluster leaves the postmaster alive; the pidfile keeps naming a live process
    so :func:`_clear_stale_pidfile` correctly refuses to touch it, pixeltable
    attaches to it instantly, and every retry attaches to the same unusable
    server. The user is stuck until they reboot, and reinstalling does not help
    because nothing about the installation is wrong. That is the shape of a real
    report: a release crashed after bringing the cluster up, the next release
    fixed the crash, and the machines the first one had already poisoned still
    could not start.

    Only ever called once :func:`_probe_cluster` has answered ``mute``, and it
    re-asks here rather than trusting the caller, because this is the one place
    in the module that ends a process. The three states it must not act on all
    fail that check:

    * A cluster replaying WAL has not opened its listen socket, so it probes
      ``closed`` and is waited out patiently exactly as before.
    * A cluster too busy to take another client answers "sorry, too many clients
      already", which is an answer, so it probes ``answering``.
    * A cluster that is merely slow answers late, and the reply budget is set
      for that.

    Ending a postmaster is the same event as the crash PostgreSQL is designed to
    survive: the next start replays WAL and comes up consistent. A fast shutdown
    is tried first anyway, because it checkpoints and spares the user a recovery
    they would otherwise sit through.
    """
    pid = _read_pidfile_pid(pgdata)
    if pid is None or not _pid_alive(pid):
        return False
    if _probe_cluster(pgdata) != _MUTE:
        return False
    # Operating systems reuse process identifiers, and Windows reuses them
    # quickly. A pidfile left behind by a force-killed postmaster keeps naming a
    # number, and once the system hands that number to an unrelated service the
    # file describes a process that has nothing to do with this cluster. Every
    # other reader in this module already refuses on that evidence; the one that
    # ends a process must refuse on it hardest, because being wrong here does
    # not mean a failed boot, it means killing a stranger.
    if _pid_was_recycled(pid, _read_pidfile_start_time(pgdata)):
        logger.warning("refusing to stop pid %s for %s: it no longer belongs to this cluster", pid, pgdata)
        return False
    if not _owns_the_blocked_port(pid, pgdata):
        logger.warning("refusing to stop pid %s for %s: it does not hold the port this cluster names", pid, pgdata)
        return False

    logger.warning(
        "the postmaster at %s (pid %s) holds its port and does not answer on it; stopping it so a "
        "working cluster can be started in its place",
        pgdata,
        pid,
    )
    emit_stage("pg", "progress", "Clearing a database left behind by an earlier run")

    pg_ctl = _pg_ctl_path()
    if pg_ctl is not None:
        for mode, wait in (("fast", 20), ("immediate", 15)):
            try:
                subprocess.run(  # noqa: S603
                    [str(pg_ctl), "-D", str(pgdata), "-m", mode, "-w", "-t", str(wait), "stop"],
                    capture_output=True,
                    timeout=wait + 10,
                    check=False,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("pg_ctl stop -m %s failed at %s: %r", mode, pgdata, exc)
            if not _pid_alive(pid):
                logger.info("stopped the unresponsive postmaster (pid %s) with pg_ctl -m %s", pid, mode)
                _clear_stale_pidfile(pgdata)
                return True

    # pg_ctl is the right tool and it is bundled, but a postmaster wedged badly
    # enough to stop answering can also be wedged badly enough to ignore it.
    try:
        import psutil

        proc = psutil.Process(pid)
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except psutil.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not stop the unresponsive postmaster (pid %s) at %s: %r", pid, pgdata, exc)
        return False

    if _pid_alive(pid):
        return False
    logger.info("stopped the unresponsive postmaster (pid %s)", pid)
    _clear_stale_pidfile(pgdata)
    return True


def _postmaster_recovering(pgdata: Path) -> bool:
    """True when a live postmaster owns ``pgdata`` (start or crash recovery in progress).

    ``get_server()`` can raise while PostgreSQL is still replaying WAL: the
    postmaster process is alive and has written its pidfile, but it has not yet
    opened its listen socket, so that case must be waited out patiently. A
    bring-up that never produced a live postmaster (a missing binary, an
    antivirus lock, a half-written data dir) has no live pid here, so the caller
    can fail fast and retry instead of blocking the whole recovery window.

    Conservative by design: with no pidfile the answer is ``False`` (retry), and
    when process liveness cannot be determined (:func:`_pid_alive` has no psutil)
    it stays ``True``, preserving the historical patient-wait behaviour.
    """
    pid = _read_pidfile_pid(pgdata)
    if pid is None:
        return False
    return _pid_alive(pid)


#: Locale overrides forced onto every embedded-PG child process. PostgreSQL's
#: initdb rejects locale *names* that contain non-ASCII characters; the C locale
#: is always ASCII and deterministic, which is exactly what an internal app
#: cluster wants (byte-order collation, no linguistic surprises).
_ASCII_LOCALE_ENV = {
    "LC_ALL": "C",
    "LANG": "C",
    "LC_CTYPE": "C",
    "LC_COLLATE": "C",
    "LC_MESSAGES": "C",
}


def _apply_ascii_locale_env() -> None:
    """Force a C locale for the embedded-PG subprocesses (initdb / postgres).

    Set in this process's environment so every child PG binary inherits it.
    Safe for the Python app itself: its locale was fixed at interpreter start and
    it does all file I/O as explicit UTF-8, so mutating ``os.environ`` now only
    affects the child processes we spawn, not Python's own text handling.
    """
    for key, value in _ASCII_LOCALE_ENV.items():
        os.environ[key] = value


def _windows_ansi_encoding() -> str | None:
    """The codec for the Windows ANSI code page, or ``None`` off Windows.

    The bundled PostgreSQL binaries are narrow-character programs, so what they
    print reaches us in the system ANSI code page (cp936 on a Chinese install,
    cp1251 on a Russian one), not UTF-8. ``locale.getpreferredencoding`` is the
    wrong question here: it answers for this interpreter, which may run in UTF-8
    mode.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes

        return f"cp{ctypes.windll.kernel32.GetACP()}"
    except Exception:  # noqa: BLE001
        return None


def decode_child_output(raw: bytes) -> str:
    """Decode what a native child process printed, never raising.

    UTF-8 is tried first because it is what every POSIX build and every ASCII
    message is. When that fails the bytes are read in the Windows ANSI code page,
    with replacement characters as the last resort. initdb prints the
    operating-system user name and the data directory, so for a Windows account
    named ``田田`` its output is not UTF-8 even under ``LC_ALL=C``, and a strict
    decode used to turn a successful initdb into a failed one.
    """
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    encoding = _windows_ansi_encoding() or locale.getpreferredencoding(False) or "latin-1"
    try:
        return raw.decode(encoding, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _safe_pgexec(command: str, args: Sequence[str], **subprocess_kwargs: Any) -> str:
    """Run a bundled PostgreSQL program and return its stdout as text.

    Takes the place of ``pixeltable_pgserver.pgexec.pgexec``, which reads the
    child's output back through a strict UTF-8 text file. On Windows that output
    is in the ANSI code page, so the read raised ``UnicodeDecodeError`` for any
    non-ASCII user name or path, and the decode error replaced the real result:
    a cluster initdb had created was reported as a failure, and a genuine failure
    lost its message. Here the output is captured as bytes and decoded by
    :func:`decode_child_output`, and a failure carries both streams.

    Output goes to temporary files rather than pipes for the reason the library
    gives: ``pg_ctl start`` leaves a postmaster holding inherited handles, and a
    pipe that never closes hangs ``subprocess.run``.
    """
    import tempfile

    from pixeltable_pgserver.utils import POSTGRES_BIN_PATH

    if os.name == "nt":
        command += ".exe"
    cmdline = (str(Path(POSTGRES_BIN_PATH) / command), *args)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            subprocess.run(cmdline, check=True, stdout=out, stderr=err, **subprocess_kwargs)  # noqa: S603
        except subprocess.CalledProcessError as exc:
            out.seek(0)
            err.seek(0)
            raise subprocess.CalledProcessError(
                exc.returncode,
                exc.cmd,
                output=decode_child_output(out.read()),
                stderr=decode_child_output(err.read()),
            ) from None
        out.seek(0)
        return decode_child_output(out.read())


def _install_safe_pgexec() -> None:
    """Point pixeltable-pgserver at :func:`_safe_pgexec`, at both of its bindings.

    ``postgres_server`` imports the function by name, so replacing it on the
    ``pgexec`` module alone would leave pixeltable's own initdb, ``pg_ctl start``
    and ``pg_ctl stop`` on the strict decoder. Idempotent.
    """
    try:
        import pixeltable_pgserver.pgexec as pgexec_module
        import pixeltable_pgserver.postgres_server as server_module
    except Exception as exc:  # noqa: BLE001
        logger.debug("pixeltable-pgserver not importable, pgexec left as is: %r", exc)
        return
    pgexec_module.pgexec = _safe_pgexec  # type: ignore[assignment]
    server_module.pgexec = _safe_pgexec  # type: ignore[attr-defined]


def _child_failure_text(exc: BaseException) -> str:
    """The stderr (or stdout) a failed PostgreSQL program left, trimmed, or ``""``."""
    for stream in (getattr(exc, "stderr", None), getattr(exc, "output", None)):
        text = decode_child_output(stream) if isinstance(stream, bytes) else stream
        if isinstance(text, str) and text.strip():
            return text.strip()[-600:]
    return ""


#: Written into the data directory when the cluster has been placed elsewhere.
#:
#: Holds the absolute path of the cluster as UTF-8 text, so the desktop launcher,
#: which looks for ``postmaster.pid`` before it tidies old extractions, finds the
#: cluster where it actually is.
PGDATA_POINTER_NAME = "pgdata.location"


def _relocated_pgdata(default: Path) -> Path | None:
    r"""Where a cluster goes when its natural home is not an ASCII path, if anywhere.

    ``%ProgramData%\OpenConstructionERP\clusters\<key>\pgdata``, where the key is
    a hash of the data directory, so it is the same answer on every call and for
    every caller without anything having to exist first. The 8.3 short name of
    the data directory was considered and not used: it exists only after the
    directory does, can be switched off per volume, and is generated in the OEM
    code page, so on a Chinese install a short name can itself be ``田田``.
    """
    import hashlib

    base = os.environ.get("PROGRAMDATA") or os.environ.get("ALLUSERSPROFILE") or r"C:\ProgramData"
    if not base.isascii():
        return None
    key_source = os.path.normcase(os.path.abspath(str(default.parent)))
    key = hashlib.sha256(key_source.encode("utf-8")).hexdigest()[:16]
    return Path(base) / "OpenConstructionERP" / "clusters" / key / "pgdata"


def _cluster_has_run(pgdata: Path) -> bool:
    """Whether a postmaster has ever started on ``pgdata``.

    ``postmaster.opts`` is written by the postmaster when it starts and never by
    initdb's single-user bootstrap. ``PG_VERSION`` and ``global/pg_control`` do
    not answer this: both exist after an initdb that died in post-bootstrap,
    which is the debris the reporting machine was left with.
    """
    return (pgdata / "postmaster.opts").is_file()


def _set_aside_never_started_cluster(pgdata: Path) -> Path | None:
    """Move a cluster that initdb created but no postmaster ever started out of the way.

    initdb killed after its bootstrap leaves ``PG_VERSION``, so the cluster reads
    as created, initdb is skipped and the postmaster refuses it on every start.
    Without ``postmaster.opts`` nothing has ever written to it, so it holds no
    user data; it is renamed, not deleted, and a fresh initdb follows. A
    ``postmaster.pid`` defers to the pidfile logic, which owns that case.

    Returns:
        Where the folder was moved, or ``None`` when it was left in place.
    """
    if not (pgdata / "PG_VERSION").is_file():
        return None
    if _cluster_has_run(pgdata) or (pgdata / "postmaster.pid").exists():
        return None
    aside = pgdata.with_name(f"{pgdata.name}.incomplete-{int(time.time())}")
    try:
        pgdata.rename(aside)
    except OSError as exc:
        logger.warning("could not move the never-started database folder %s aside: %r", pgdata, exc)
        return None
    logger.warning(
        "the database folder %s was created but never started (an interrupted initialisation); "
        "moved it to %s and creating the database again",
        pgdata,
        aside,
    )
    return aside


def cluster_path_must_be_ascii() -> bool:
    """Whether the bundled PostgreSQL needs its cluster on an ASCII path here.

    True on Windows only. A function for the reason :func:`path_limit_applies`
    gives: it is the seam the tests patch, because patching ``os.name`` makes
    ``pathlib`` build a ``WindowsPath`` on Linux and macOS, which raises.
    """
    return os.name == "nt"


def resolve_pgdata(data_dir: Path | str) -> Path:
    """The cluster directory for ``data_dir``: ``<data_dir>/pgdata`` unless Windows cannot use it.

    PostgreSQL on Windows is a narrow-character program. A data directory whose
    path is not ASCII either cannot be represented in the ANSI code page at all
    (initdb fails with ``could not create directory ".../??"``) or, where it can,
    as in GBK, is fragile enough to end initdb in post-bootstrap. A Windows
    account named ``田田`` has such a path by default, so on Windows a non-ASCII
    ``<data_dir>/pgdata`` moves to the ASCII location from
    :func:`_relocated_pgdata`.

    A cluster that has already run where it is stays there: it is somebody's
    data and it demonstrably works. Anything else on that path, an empty
    directory or initdb debris, is left alone and simply no longer used.
    """
    default = Path(data_dir).expanduser() / "pgdata"
    if not cluster_path_must_be_ascii() or str(default.absolute()).isascii():
        return default
    if _cluster_has_run(default):
        return default
    relocated = _relocated_pgdata(default)
    return default if relocated is None else relocated


def _restrict_to_current_user(directory: Path) -> bool:
    """Best effort: make a directory under ProgramData private to its owner.

    Returns whether it worked, for the caller that must not go on without it.

    ProgramData children inherit read access for every local user, and the
    cluster holds the user's cost data. Grants full control to the current user
    by SID, so a non-ASCII account name never has to survive a command line,
    plus SYSTEM and Administrators, and drops the inherited entries.
    """
    import re

    try:
        who = subprocess.run(
            ["whoami", "/user", "/fo", "csv", "/nh"],  # noqa: S607
            capture_output=True,
            timeout=15,
            check=True,
        )
        match = re.search(r"S-1-[0-9-]+", decode_child_output(who.stdout))
        if match is None:
            return False
        grants: list[str] = []
        for sid in (match.group(0), "S-1-5-18", "S-1-5-32-544"):
            grants += ["/grant:r", f"*{sid}:(OI)(CI)F"]
        subprocess.run(  # noqa: S603
            ["icacls", str(directory), "/inheritance:r", *grants],  # noqa: S607
            capture_output=True,
            timeout=30,
            check=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not restrict access to %s: %r", directory, exc)
        return False
    return True


def _prepare_relocated_pgdata(data_dir: Path, pgdata: Path) -> None:
    """Create the relocated cluster's parent once, lock it down, and leave a pointer."""
    parent = pgdata.parent
    try:
        if not parent.exists():
            parent.mkdir(parents=True, exist_ok=True)
            _restrict_to_current_user(parent)
        data_dir.mkdir(parents=True, exist_ok=True)
        (data_dir / PGDATA_POINTER_NAME).write_text(str(pgdata), encoding="utf-8")
    except OSError as exc:
        logger.warning("could not prepare the cluster location %s: %r", pgdata, exc)


#: Longest fully qualified path a program without long-path support can open.
#:
#: Windows' MAX_PATH is 260 *including* the terminating NUL, so 259 characters is
#: the most a name can actually be. The machine-wide LongPathsEnabled registry
#: switch does not lift this for the bundled PostgreSQL: that switch serves only
#: processes whose manifest declares ``longPathAware``, and those binaries do not
#: declare it. Observed with the switch already set to 1 on the reporting
#: machine, which is why the message below says so instead of sending the reader
#: to the registry to change something that is already changed.
_WINDOWS_MAX_PATH = 259

#: Subtrees of ``pginstall`` whose depth constrains where we may be installed.
#:
#: ``include/`` is deliberately absent. Its deepest entry is 74 characters
#: (``include/postgresql/server/snowball/libstemmer/stem_ISO_8859_1_indonesian.h``)
#: but those are C headers for building extensions against this server, and
#: nothing at run time opens them, so counting them would refuse installs that
#: work perfectly.
_PGINSTALL_SUBTREES_IN_USE = ("bin", "lib", "share")

#: Longest path, relative to ``pginstall``, of a file those subtrees hold.
#:
#: Walked out of the shipped tree rather than guessed, because what decides how
#: deep the package may be installed is the deepest file underneath it, not the
#: length of any one name. Today it is
#: ``lib/postgresql/pgxs/src/test/isolation/pg_isolation_regress.exe`` at 63; the
#: deepest one a running server truly opens is
#: ``share/postgresql/timezone/America/Argentina/ComodRivadavia`` at 58, and
#: ``initdb`` opens exactly that tree, because ``select_default_timezone()``
#: scans it to identify the machine's zone.
#:
#: ``test_a_windows_install_too_deep_to_read_itself_is_named_before_initdb.py``
#: re-derives this from the installed tree, so a PostgreSQL bump that ships a
#: deeper file goes red there rather than silently widening the gap here.
_PGINSTALL_LONGEST_RELATIVE = 63

#: Longest path PostgreSQL creates below PGDATA, relative to PGDATA.
#:
#: A live 4860-file cluster from this application tops out at 32
#: (``pg_logical/replorigin_checkpoint``). The longest form PostgreSQL can create
#: there without replication slots or logical decoding, neither of which this
#: application configures, is an archive-status marker,
#: ``pg_wal/archive_status/<24-character segment name>.ready`` at 52. The larger
#: of the two, so the number covers the life of the cluster and not just the
#: moment initdb finishes.
_PGDATA_LONGEST_RELATIVE = 52


class PathTooLong(NamedTuple):
    """A directory Windows is too shallow for the bundled PostgreSQL to use.

    ``length`` and ``limit`` are kept apart from ``message`` so a caller can act
    on the arithmetic without parsing prose, and so a later rewording of the
    paragraph cannot quietly change what a test is checking.
    """

    directory: Path
    length: int
    limit: int
    longest_relative: int
    message: str


def _measured_path_text(directory: Path) -> str:
    """The spelling of *directory* whose length MAX_PATH is measured against.

    ``Path.resolve()`` can hand back the extended-length form (``\\\\?\\C:\\...``)
    for a path that is already long. Those four characters are a marker asking
    the caller to switch the limit off, not part of the name, and the PostgreSQL
    binaries do not understand it - so counting them would report a number four
    larger than the one the user sees and than the one that actually failed.
    """
    text = str(directory)
    return text[4:] if text.startswith("\\\\?\\") else text


def _path_limit_problem(directory: Path, longest_relative: int, opening: str, fix: str) -> PathTooLong | None:
    """Measure one directory against what Windows leaves room for underneath it.

    The limit is not MAX_PATH. ``initdb`` is handed a directory and opens names
    below it, so what has to fit is the directory, a separator, and the longest
    of those names; the directory itself being under 259 characters proves
    nothing. Returns ``None`` when there is room.

    The message says what needs the room rather than declaring the number an
    unconditional maximum, because :func:`boot` does not treat it as one: a
    cluster that already exists is started on a path over this limit instead of
    being refused. Wording it as "the most that fits" was the flat assertion two
    readers checked it against, and on the machine that boots at 211 characters
    with 195 quoted at it, the number reads as simply wrong. The caller that
    knows which of the two outcomes it is taking says so in its own sentence.
    """
    limit = _WINDOWS_MAX_PATH - 1 - longest_relative
    text = _measured_path_text(directory)
    if len(text) <= limit:
        return None
    message = (
        f"{opening} The folder is {text}, which is {len(text)} characters long. "
        f"Fitting everything PostgreSQL keeps under that folder needs it to be {limit} characters "
        f"or shorter, because Windows caps a full path at {_WINDOWS_MAX_PATH} characters and the "
        f"longest name below that folder is {longest_relative} characters. "
        f"{fix} "
        f"The files are not missing and the download was not damaged, so reinstalling into the "
        f"same place will report exactly this again. Turning on LongPathsEnabled in Windows does "
        f"not help either: it applies only to programs that declare support for long paths, and "
        f"the PostgreSQL binaries do not declare it."
    )
    return PathTooLong(
        directory=directory,
        length=len(text),
        limit=limit,
        longest_relative=longest_relative,
        message=message,
    )


def _bundled_install_dir() -> Path | None:
    """The ``pginstall`` directory holding the bundled PostgreSQL, or ``None``.

    ``POSTGRES_BIN_PATH`` is ``pginstall/bin``, and everything those binaries
    read at run time is a sibling of it. Fails open on an unimportable package or
    a missing directory, the way :func:`_bundled_major` does: a check that cannot
    locate our own installation has nothing to say about how deep it sits.
    """
    try:
        from pixeltable_pgserver.utils import POSTGRES_BIN_PATH  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return None
    install = Path(POSTGRES_BIN_PATH).parent
    return install if install.is_dir() else None


def bundled_binaries_must_be_ascii() -> bool:
    """Whether the bundled PostgreSQL binaries need an ASCII path here.

    True on Windows only, and a function for the same reason as
    :func:`cluster_path_must_be_ascii`: it is the seam the tests patch.
    """
    return os.name == "nt"


def _private_binaries_home() -> Path | None:
    r"""``%LOCALAPPDATA%\OpenConstructionERP\pginstall``, or ``None`` when that is not ASCII."""
    local = os.environ.get("LOCALAPPDATA")
    if not local or not local.isascii():
        return None
    return Path(local) / "OpenConstructionERP" / "pginstall"


def _shared_binaries_base() -> Path | None:
    """``%ProgramData%`` itself, or ``None`` when that is not ASCII either."""
    base = os.environ.get("PROGRAMDATA") or os.environ.get("ALLUSERSPROFILE") or r"C:\ProgramData"
    return Path(base) if base.isascii() else None


def _binaries_key(install: Path) -> str:
    """A name for one exact ``pginstall`` tree: its location and every file's path and size.

    Sizes rather than hashes, because this runs on every start and reading 45 MB
    to answer "is it the same tree" would cost seconds. An upgrade that ships a
    different PostgreSQL or extension changes at least one size or name, and the
    location is part of the key so two installs never share a copy.
    """
    import hashlib

    digest = hashlib.sha256(os.path.normcase(os.path.abspath(install)).encode("utf-8"))
    for path in sorted(install.rglob("*")):
        if path.is_file():
            digest.update(f"\n{path.relative_to(install).as_posix()}\t{path.stat().st_size}".encode())
    return digest.hexdigest()[:16]


def _point_library_at(bin_dir: Path) -> None:
    """Repoint every binding of ``POSTGRES_BIN_PATH`` that pixeltable-pgserver reads."""
    import pixeltable_pgserver.pgexec as pgexec_module  # noqa: PLC0415
    import pixeltable_pgserver.postgres_server as server_module  # noqa: PLC0415
    import pixeltable_pgserver.utils as utils_module  # noqa: PLC0415

    for module in (utils_module, server_module, pgexec_module):
        module.POSTGRES_BIN_PATH = bin_dir  # type: ignore[attr-defined]


def _remove_unless_running(entry: Path) -> None:
    """Delete an old copy, unless a postmaster still runs from it.

    Windows lets a directory be renamed while a program inside it runs, but
    refuses to delete a running executable. So ``postgres.exe`` is deleted first:
    if that fails the copy still serves an older instance (whose backends
    re-execute it by path) and is left untouched.
    """
    exe = entry / "bin" / ("postgres.exe" if os.name == "nt" else "postgres")
    if os.name == "nt" and exe.exists():
        try:
            exe.unlink()
        except OSError:
            return
    shutil.rmtree(entry, ignore_errors=True)


def _copy_to_private_home(install: Path, home: Path) -> Path:
    """Copy *install* under the user's own profile once per installed tree, and reuse it.

    The profile is private to the user by default, so a copy found there is one
    this user made. The copy is staged under a temporary name and renamed into
    place, so two starts at once, or a start killed halfway, never leave a
    partial tree that a later start would trust.
    """
    key = _binaries_key(install)
    target = home / key
    if not (target / "bin").is_dir():
        home.mkdir(parents=True, exist_ok=True)
        staging = home / f".{key}.{os.getpid()}.tmp"
        shutil.rmtree(staging, ignore_errors=True)
        try:
            shutil.copytree(install, staging)
            staging.rename(target)
        except OSError:
            shutil.rmtree(staging, ignore_errors=True)
            if not (target / "bin").is_dir():
                raise
    for entry in home.iterdir():
        if entry.name == key or not entry.is_dir():
            continue
        if entry.name.startswith("."):
            # Staging left by a start that died; another start may be copying
            # into its own one right now, so only a dead owner's is removed.
            pid = entry.name.rsplit(".", 2)[-2] if entry.name.endswith(".tmp") else ""
            if pid.isdigit() and not _pid_alive(int(pid)) or entry.name.endswith(".old"):
                shutil.rmtree(entry, ignore_errors=True)
            continue
        _remove_unless_running(entry)
    return target


def _copy_to_shared_base(install: Path, base: Path) -> Path | None:
    r"""Copy *install* to a fresh directory under ProgramData that only this user can write.

    Only for a profile whose own path is not ASCII. Every local user may create
    folders in ProgramData, so a copy found there could have been put in place by
    someone else, and the next person to start the app would run it. Nothing
    there is therefore reused: each start creates its own directory with an
    unpredictable name, locks it to the current user before a single file goes
    in, and gives up if it cannot. Directly under ProgramData, whose own
    permissions do not let one user delete another's folder.
    """
    import hashlib
    import tempfile

    user = hashlib.sha256(os.path.normcase(os.path.expanduser("~")).encode("utf-8")).hexdigest()[:8]
    prefix = f"OpenConstructionERP-pg-{user}-"
    fresh = Path(tempfile.mkdtemp(prefix=prefix, dir=base))
    if not _restrict_to_current_user(fresh):
        shutil.rmtree(fresh, ignore_errors=True)
        logger.warning("could not make %s private, so the bundled PostgreSQL is not copied there", fresh)
        return None
    try:
        shutil.copytree(install, fresh / "pginstall")
    except OSError:
        shutil.rmtree(fresh, ignore_errors=True)
        raise
    for entry in base.iterdir():
        if entry.name.startswith(prefix) and entry != fresh and entry.is_dir():
            _remove_unless_running(entry)
    return fresh / "pginstall"


def relocate_bundled_binaries() -> Path | None:
    r"""Run the bundled PostgreSQL from an ASCII copy when it is installed under a non-ASCII path.

    The desktop backend is a onedir folder, so ``pginstall`` lives inside the
    install directory. PostgreSQL on Windows is a narrow-character program, and
    initdb started from a path with non-ASCII characters cannot re-execute itself or find
    its own ``postgres.exe`` ("could not re-execute with restricted token",
    "program postgres is needed by initdb but was not found"), so the app never
    starts. Up to 18.4 the binaries ran from an unpacked copy elsewhere, which is
    why this only appeared with onedir.

    The tree is copied to ``%LOCALAPPDATA%`` when that is ASCII, and otherwise to
    a private directory under ProgramData (see :func:`_copy_to_shared_base`), and
    pixeltable-pgserver is pointed at the copy. Anything that goes wrong leaves
    the binaries where they are, which is exactly the behaviour before this
    existed. Returns the ``bin`` directory now in use when it moved, else ``None``.
    """
    if not bundled_binaries_must_be_ascii():
        return None
    install = _bundled_install_dir()
    if install is None or str(install.absolute()).isascii():
        return None
    started = time.monotonic()
    try:
        home = _private_binaries_home()
        if home is not None:
            target: Path | None = _copy_to_private_home(install, home)
        else:
            base = _shared_binaries_base()
            if base is None:
                logger.warning(
                    "the bundled PostgreSQL sits under a non-ASCII path (%s) and neither LOCALAPPDATA nor "
                    "ProgramData is an ASCII path, so it runs from where it is",
                    install,
                )
                return None
            target = _copy_to_shared_base(install, base)
    except OSError as exc:
        logger.warning("could not copy the bundled PostgreSQL out of %s to an ASCII path: %r", install, exc)
        return None
    if target is None:
        return None
    bin_dir = target / "bin"
    _point_library_at(bin_dir)
    logger.info(
        "the bundled PostgreSQL under %s runs from %s, an ASCII path (%.1f s)",
        install,
        target,
        time.monotonic() - started,
    )
    return bin_dir


def path_limit_applies() -> bool:
    """Whether the Windows MAX_PATH limit governs the bundled PostgreSQL here.

    A function rather than ``os.name == "nt"`` spelled inline at each site, for
    two reasons. The doctor check in the CLI needs the same answer to decide
    whether to print a line at all, and one predicate keeps the two from drifting
    apart. And it gives the tests a seam, so the measurement can be exercised on
    the platforms our CI actually runs; patching ``os.name`` itself would work
    and would lie to every other reader of it in the interpreter meanwhile.
    """
    return os.name == "nt"


def windows_path_limit_problem(pgdata: Path | str) -> PathTooLong | None:
    """Name the directory Windows is too shallow for, before initdb blames itself.

    ``initdb`` is not given ``-L``; it derives its support directory from where
    its own executable sits, so an installation deep enough to push
    ``pginstall/share/postgresql`` past the limit cannot open its own files. What
    it then prints is::

        initdb: error: file ".../share/postgresql/postgres.bki" does not exist
        initdb: hint: This might mean you have a corrupted installation or
                identified the wrong directory with the invocation option -L.

    The file is there, it is 944104 bytes, and any long-path-aware tool reads it.
    Nothing downstream can tell that apart from a genuinely damaged wheel, so the
    reader is told their installation may be corrupt and sent to
    ``--force-reinstall``, which downloads 84 MB to land in the same directory and
    fail the same way. Measuring the two directories first turns that into one
    sentence with a number and a fix in it.

    Windows only, by :func:`path_limit_applies`: every other platform this
    application runs on allows paths in the thousands, so there is nothing here to
    measure and a check that fired would only be wrong.

    Returns the install directory's problem before the data directory's, because
    a user with both would have to move the install anyway. When both are too
    long the returned message names the data directory as well, rather than
    sending the reader off to move the install and then refusing them a second
    time with a different number once they are back. ``None`` means no problem
    was found, including the cases where the installation cannot be located at
    all.
    """
    if not path_limit_applies():
        return None

    data_problem = _path_limit_problem(
        Path(pgdata),
        _PGDATA_LONGEST_RELATIVE,
        "The folder the local database lives in sits too deep in the filesystem for Windows to "
        "let PostgreSQL open the files inside it.",
        "Start the application with a shorter data directory, for example "
        "openconstructionerp serve --data-dir C:\\OpenConstructionERP\\data, or set the "
        "OE_DATA_DIR environment variable to that path.",
    )

    install = _bundled_install_dir()
    if install is not None:
        install_problem = _path_limit_problem(
            install,
            _PGINSTALL_LONGEST_RELATIVE,
            "The PostgreSQL that ships with this application sits too deep in the filesystem "
            "for Windows to let it open its own files.",
            "Install OpenConstructionERP somewhere shorter, for example C:\\OpenConstructionERP, and this goes away.",
        )
        if install_problem is not None:
            if data_problem is None:
                return install_problem
            return install_problem._replace(
                message=(
                    f"{install_problem.message} The data directory is too deep as well: "
                    f"{_measured_path_text(data_problem.directory)} is {data_problem.length} characters "
                    f"and needs to be {data_problem.limit} or shorter, so moving only the installation "
                    f"leaves this refusal in place."
                )
            )

    return data_problem


def _initdb_args(pgdata: Path) -> tuple[str, ...]:
    """``initdb`` arguments matching pixeltable-pgserver, plus an explicit C locale.

    Kept identical to ``pixeltable_pgserver.postgres_server`` (auth=trust, utf8
    encoding, superuser ``postgres``) so a cluster we pre-create is exactly what
    pixeltable expects -- it then finds ``PG_VERSION`` and skips its own initdb.
    """
    return (
        "--auth=trust",
        "--auth-local=trust",
        "--encoding=utf8",
        "--locale=C",
        "-U",
        "postgres",
        "-D",
        str(pgdata),
    )


def _postgres_major(version: str) -> str | None:
    """Reduce a PostgreSQL version string to the major that decides file format.

    PostgreSQL changed how it numbers releases at 10. From then on the first
    component alone is the major, so ``16.11``, ``16.2`` and ``16`` are all
    major 16 and share one on-disk format. Before 10 the second component was
    part of the major: ``9.5`` and ``9.6`` are as incompatible with each other
    as 15 is with 16, so both components have to survive here or a 9.5 cluster
    would be reported as a 9.6 one.

    Returns ``None`` when the string carries no leading number, which is what an
    empty, truncated or corrupted ``PG_VERSION`` looks like. That is deliberately
    not treated as a mismatch: we cannot say what wrote the directory, and a
    guard that guesses would block a boot on no evidence.
    """
    parts = version.strip().split(".")
    if not parts or not parts[0].isdigit():
        return None
    if parts[0] == "9" and len(parts) > 1 and parts[1].isdigit():
        return f"9.{parts[1]}"
    return parts[0]


def _major_sort_key(major: str) -> tuple[int, ...]:
    """Order two majors so the message can say which side is the newer one."""
    return tuple(int(part) for part in major.split(".") if part.isdigit())


def _data_dir_major(pgdata: Path) -> str | None:
    """Return the PostgreSQL major that created ``pgdata``, or ``None``.

    Every cluster carries its major in ``PG_VERSION``, written by initdb and
    never updated in place - a major upgrade is a new directory plus pg_upgrade
    or a dump/restore, never an edit of this file. ``None`` covers both "the
    directory is not a cluster yet" (no file, the fresh-install path) and "the
    file is there but says nothing usable".
    """
    try:
        raw = (pgdata / "PG_VERSION").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    return _postgres_major(raw)


def _bundled_major() -> str | None:
    """Return the PostgreSQL major the bundled binaries provide, or ``None``.

    ``pg_config --version`` prints one line, ``PostgreSQL 16.11``, and it ships
    in the same ``pginstall/bin`` directory as initdb and the postmaster, so it
    is present wherever they are - including the frozen desktop bundle, whose
    hook collects that whole tree (``desktop/hooks/hook-pixeltable_pgserver.py``).

    Fails open on everything: a missing package, a missing binary, a non-zero
    exit, a timeout, output in a shape we do not recognise. The caller uses this
    only to refuse a boot, and refusing because we could not interrogate our own
    installation would break working machines to guard against a broken one.
    """
    try:
        from pixeltable_pgserver.utils import POSTGRES_BIN_PATH
    except Exception:  # noqa: BLE001
        return None
    exe = Path(POSTGRES_BIN_PATH) / ("pg_config.exe" if os.name == "nt" else "pg_config")
    if not exe.is_file():
        return None
    try:
        completed = subprocess.run(  # noqa: S603
            [str(exe), "--version"],
            capture_output=True,
            timeout=15,
            check=True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("could not read the bundled PostgreSQL version from %s: %r", exe, exc)
        return None
    tokens = decode_child_output(completed.stdout).strip().split()
    if not tokens:
        return None
    return _postgres_major(tokens[-1])


class VersionConflict(NamedTuple):
    """A data directory and the bundled binaries disagreeing, with both numbers.

    The prose message is the useful thing for a log or a terminal, but the two
    majors have to survive as values as well: the launcher checklist gets one
    short line per stage, and building that line by re-parsing the paragraph -
    or by re-running ``pg_config`` - would be two ways of asking a question
    already answered here.
    """

    found: str
    expected: str
    message: str


def data_dir_version_conflict(pgdata: Path | str) -> VersionConflict | None:
    """Explain why the cluster on disk cannot be opened by the bundled binaries.

    A PostgreSQL data directory is readable only by the major version that wrote
    it. The postmaster refuses in both directions and it refuses immediately, so
    an application that bumps its bundled PostgreSQL leaves every existing
    installation unable to start - and the raw refusal surfaces here after
    several layers of retry, as "the local database could not be started".

    Only the *presence* of ``PG_VERSION`` was ever read before this function
    existed. That is enough to decide whether initdb still has to run and tells
    nobody anything about compatibility, so the one recovery anybody could name
    was ``init-db --reset``, which deletes the cluster. This says what the two
    versions are while the data is still on disk, and names the recoveries that
    keep it before the one that does not.

    Returns a :class:`VersionConflict` on a mismatch and ``None`` otherwise -
    including when either version cannot be read, which is not evidence of a
    conflict.
    """
    pgdata = Path(pgdata)
    found = _data_dir_major(pgdata)
    if found is None:
        return None
    expected = _bundled_major()
    if expected is None or found == expected:
        return None

    if _major_sort_key(found) > _major_sort_key(expected):
        cause = (
            "Nothing ever downgrades a data directory, so this normally means the application "
            "was downgraded: an older release is running against a directory a newer one has "
            "already opened. Installing that newer release again is the shortest way back."
        )
    else:
        cause = (
            "This normally means the application was upgraded across a PostgreSQL version bump: "
            f"the directory was written by the PostgreSQL {found} the previous release carried, "
            "and nothing migrates it on its own."
        )

    message = (
        f"The local database at {pgdata} was created by PostgreSQL {found}, and this build ships "
        f"PostgreSQL {expected}. PostgreSQL cannot open a data directory written by a different "
        f"major version, so the cluster stays exactly as it is until one of the two sides moves. "
        f"{cause} "
        f"To keep the data: install PostgreSQL {found}, start it on {pgdata}, and point the "
        f"application at it by setting DATABASE_URL - or use that PostgreSQL {found} to run "
        f"pg_dump, then restore the dump into a fresh directory here. Setting DATABASE_URL is "
        f"enough on its own, with one exception: '--embedded-pg' and a truthy OE_USE_EMBEDDED_PG "
        f"both override it and send the application back to this directory, so drop them if you "
        f"are using them. "
        f"'openconstructionerp init-db --reset' also clears the conflict, and it clears it by "
        f"DELETING the cluster at {pgdata}: every project, price, document and user in it is gone "
        f"permanently. Run it only after a dump, or if this installation holds nothing you need."
    )
    return VersionConflict(found=found, expected=expected, message=message)


def _clear_incomplete_cluster(pgdata: Path) -> None:
    """Empty a ``pgdata`` directory that has no ``PG_VERSION`` (a failed initdb).

    A valid PostgreSQL cluster always has a ``PG_VERSION`` file; its absence
    means initdb never finished -- the locale abort on a Turkish Windows box, a
    power loss, or an antivirus lock mid-init all leave debris behind. initdb
    then refuses to run because the target directory "exists but is not empty",
    so a user upgrading from a build that failed this way would keep failing.
    Since a directory without ``PG_VERSION`` is never a usable cluster, clearing
    its contents loses nothing recoverable and lets a fresh initdb proceed.

    Removes the directory's contents, not the directory itself, so any mount
    point or ACLs on ``pgdata`` survive. Best-effort: a file we cannot remove is
    logged, not fatal (the subsequent initdb will surface a clear error).
    """
    if (pgdata / "PG_VERSION").exists():
        return
    try:
        entries = list(pgdata.iterdir())
    except OSError:
        return
    if not entries:
        return
    import shutil

    logger.warning(
        "embedded PostgreSQL data dir %s has no PG_VERSION but holds %d leftover "
        "entries from a failed or interrupted initialisation; clearing them so the "
        "cluster can be re-created cleanly",
        pgdata,
        len(entries),
    )
    for entry in entries:
        try:
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink()
        except OSError as exc:
            logger.warning("could not remove %s while clearing an incomplete cluster: %r", entry, exc)


#: Delimits the settings this module owns inside ``postgresql.conf``, so the
#: block can be rewritten in place instead of appended to on every boot.
_SETTINGS_BEGIN = "# BEGIN OpenConstructionERP settings (managed, do not edit)"
_SETTINGS_END = "# END OpenConstructionERP settings"

#: Lock slots are a shared pool sized ``max_locks_per_transaction`` times
#: ``max_connections``, not a per-transaction allowance. The platform's schema
#: runs to well over a thousand tables and indexes, and creating or reflecting it
#: takes a lock on each one, so several connections doing that at once exhaust
#: the default pool of 64 and PostgreSQL fails the statement with "out of shared
#: memory". The extra slots cost a few megabytes, which is worth paying to keep
#: the cluster usable on a 3 GB box.
_SERVER_SETTINGS = (("max_locks_per_transaction", "512"),)


def _apply_server_settings(pgdata: Path) -> bool:
    """Write the settings the platform's schema needs into ``postgresql.conf``.

    Returns ``True`` when the file was changed. Runs before every start and is
    idempotent: the managed block is replaced rather than appended, so repeated
    boots leave one copy. A cluster that does not exist yet, or a config we
    cannot read or write, is left alone -- the settings are a widening of
    PostgreSQL's defaults, so failing to apply them only returns the cluster to
    the behaviour it had before.
    """
    conf = pgdata / "postgresql.conf"
    try:
        original = conf.read_text(encoding="utf-8")
    except OSError:
        return False

    body = [f"{name} = {value}" for name, value in _SERVER_SETTINGS]
    block = "\n".join([_SETTINGS_BEGIN, *body, _SETTINGS_END])

    start = original.find(_SETTINGS_BEGIN)
    if start == -1:
        updated = original.rstrip("\n") + "\n\n" + block + "\n"
    else:
        end = original.find(_SETTINGS_END, start)
        if end == -1:
            # Truncated block from an interrupted write: replace to end of file.
            updated = original[:start] + block + "\n"
        else:
            updated = original[:start] + block + original[end + len(_SETTINGS_END) :]

    if updated == original:
        return False
    try:
        conf.write_text(updated, encoding="utf-8")
    except OSError as exc:  # noqa: BLE001
        logger.warning("could not apply embedded PostgreSQL settings to %s: %r", conf, exc)
        return False
    logger.info("applied embedded PostgreSQL settings to %s", conf)
    return True


def _pre_initialize_cluster(pgdata: Path) -> bool:
    """Create the PG cluster ourselves, once, before pixeltable starts it.

    Returns ``True`` if this call initialised the cluster, ``False`` if it was
    already initialised or the pre-init failed -- in which case we leave it to
    pixeltable's own path, so we are never worse off than before.

    Two reasons to own this step rather than let ``get_server()`` do it:

    * **Locale, on Windows.** initdb rejects a locale *name* containing non-ASCII
      characters and reads it from the OS regional settings, which env vars do
      not override, so a Turkish box needs an explicit ``--locale=C``.
    * **Settings, everywhere.** ``get_server()`` runs initdb and starts the
      postmaster in one call, leaving no point in between to write
      ``postgresql.conf``. ``max_locks_per_transaction`` is a postmaster-level
      setting, so a config written afterwards would not take effect until the
      *next* boot -- meaning a first run on a fresh machine, which is exactly
      ``make quickstart``, would still hit the lock ceiling this module exists to
      raise. Initialising here means the config is in place before the postmaster
      ever starts.
    """
    if (pgdata / "PG_VERSION").exists():
        return False
    # A previous build (e.g. the released one without this fix) may have aborted
    # initdb partway and left unusable debris; initdb will not run in a non-empty
    # directory, so clear that first. This is what unblocks a user upgrading from
    # a build that was stuck "Recovering the local database" forever.
    _clear_incomplete_cluster(pgdata)

    # Disk-space guard: initdb needs room to create the cluster (WAL, clog,
    # timezone data). A drive with less than 500 MB free will either fail partway
    # (leaving an incomplete cluster for the next boot to clean up) or succeed
    # and leave no room for the first migration. Say so now rather than letting
    # the user watch three opaque retries of a doomed initdb.
    import shutil

    global _fatal_detail
    try:
        free = shutil.disk_usage(pgdata.parent).free
        if free < 500_000_000:
            free_mb = free // 1_000_000
            _fatal_detail = (
                f"Not enough disk space to create the local database: {free_mb} MB free, "
                f"at least 500 MB is needed. Free up space on the drive that holds {pgdata.parent}."
            )
            emit_stage("pg", "fail", _fatal_detail)
            logger.error(
                "disk space too low to create embedded PostgreSQL cluster: %d MB free at %s",
                free_mb,
                pgdata.parent,
            )
            return False
    except OSError:
        pass  # Cannot measure — proceed and let initdb fail if the disk is full.

    pgexec = _safe_pgexec

    # Pre-flight probe: run ``initdb --version`` before the real initdb. This
    # catches the case where the binary is quarantined by antivirus, deleted, or
    # its permissions are wrong. The real initdb call below would also fail, but
    # it fails with an opaque message; this probe lets us name the cause.
    try:
        pgexec("initdb", ("--version",))
    except PermissionError:
        _fatal_detail = (
            "The database initialiser (initdb.exe) was blocked, most likely by antivirus software. "
            "Add the application's installation folder to the antivirus exclusion list and try again."
        )
        emit_stage("pg", "fail", _fatal_detail)
        logger.error(
            "initdb --version failed with PermissionError: the binary is likely quarantined by "
            "antivirus. The user needs to exclude the installation directory."
        )
        return False
    except FileNotFoundError:
        _fatal_detail = (
            "The database initialiser (initdb) is missing from the installation. "
            "Reinstalling the application should fix this."
        )
        emit_stage("pg", "fail", _fatal_detail)
        logger.error("initdb --version failed with FileNotFoundError: binary not found in bundle")
        return False
    except Exception as exc:  # noqa: BLE001
        # Any other error from --version (e.g. a missing DLL) is logged but does
        # not block: the real initdb call below will surface the full error.
        logger.warning("initdb --version probe failed (%r); proceeding with real initdb", exc)

    try:
        pgexec("initdb", _initdb_args(pgdata))
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "pre-initialising embedded PostgreSQL with --locale=C failed; falling back to pixeltable's own "
            "initdb: %r; initdb said: %s",
            exc,
            _child_failure_text(exc) or "(nothing)",
        )
        return False
    logger.info("pre-initialised embedded PostgreSQL cluster (locale=C) at %s", pgdata)
    return True


def _port_from_pidfile(pgdata: Path) -> int | None:
    """Return the port the recovering postmaster is listening on, if known.

    During crash recovery PostgreSQL writes the port line (line 4) early, so we
    can learn the port even before the pidfile is "complete" enough for
    pixeltable's parser. Returns ``None`` if not yet present.

    The port names the TCP port and the unix socket alike: the socket file is
    ``<socket dir>/.s.PGSQL.<port>``, so one number serves both families.
    """
    lines = _pidfile_lines(pgdata)
    if len(lines) < 4:
        return None
    try:
        port = int(lines[3].strip())
    except ValueError:
        return None
    return port if port > 0 else None


def _pidfile_lines(pgdata: Path) -> list[str]:
    """Return the postmaster pidfile as lines, or an empty list if unreadable."""
    try:
        return (pgdata / "postmaster.pid").read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []


def _unix_socket_path(pgdata: Path) -> Path | None:
    """Return the unix socket this cluster listens on, when it listens on one.

    Line 5 of the pidfile is the first entry of ``unix_socket_directories``. It
    is empty on Windows, where PostgreSQL has no unix sockets, and holds a
    directory on Linux and macOS. The socket inside it is named after the port.
    """
    lines = _pidfile_lines(pgdata)
    if len(lines) < 5:
        return None
    socket_dir = lines[4].strip()
    port = _port_from_pidfile(pgdata)
    if not socket_dir or port is None:
        return None
    return Path(socket_dir) / f".s.PGSQL.{port}"


def _listens_on_tcp(pgdata: Path) -> bool:
    """Whether the pidfile says this cluster accepts TCP at all.

    Line 6 is the first ``listen_addresses`` entry, empty when the postmaster
    was started with none. Absent information is answered ``True``: a probe that
    skips a family it cannot rule out reports a healthy cluster dead, which is
    the failure this whole helper exists to prevent.
    """
    lines = _pidfile_lines(pgdata)
    if len(lines) < 6:
        return True
    return bool(lines[5].strip())


#: What a liveness probe found. The middle answer is the whole reason these
#: three exist rather than a bool.
#:
#: ``closed``    nothing accepted a connection: no postmaster at all, or one
#:               still replaying WAL that has not opened its listen socket yet.
#: ``mute``      the listen socket accepted a connection and then said nothing.
#: ``answering`` the cluster spoke the PostgreSQL protocol back to us.
_CLOSED = "closed"
_MUTE = "mute"
_ANSWERING = "answering"

#: Seconds allowed for the connect itself, and for the server's first protocol
#: byte. The reply gets the longer budget on purpose: a healthy cluster answers
#: a startup packet in milliseconds, but a machine in the middle of an antivirus
#: scan can be slow enough that a tight timeout would convict a working server.
_PROBE_CONNECT_SECONDS = 2
_PROBE_REPLY_SECONDS = 5

#: Protocol version 3.0 as PostgreSQL encodes it in a StartupMessage.
_PG_PROTOCOL_3 = 196608


def _startup_packet() -> bytes:
    """A minimal PostgreSQL v3 StartupMessage.

    The credentials in it do not have to be usable. The probe reads whatever
    comes back and counts a refusal as proof of life, so this only has to be a
    packet a server is willing to answer.
    """
    body = struct.pack("!i", _PG_PROTOCOL_3) + b"user\x00postgres\x00database\x00postgres\x00\x00"
    return struct.pack("!i", len(body) + 4) + body


def _speaks_postgres(sock: socket.socket) -> bool:
    """Whether an already-open socket has a PostgreSQL server still talking on it.

    Sends a StartupMessage and waits for the first response byte. Which byte it
    is does not matter: ``R`` (an authentication request), ``E`` (an error, such
    as "the database system is starting up" or "sorry, too many clients
    already") and anything else all prove a server is there to say so. Only
    silence, EOF or a reset mean the thing behind the socket cannot serve.

    Counting an error as healthy is the deliberate half. This asks whether a
    server is alive, not whether we may log in, and the two failures are not
    equally bad: refusing to boot because a probe could not authenticate would
    break working machines, while trusting a socket that never speaks is what
    shipped.

    A postmaster keeps its listen socket open for as long as the process lives,
    so a bare ``connect`` succeeds against one that can no longer start a
    backend and reports it healthy. That is how a launcher announces the
    database ready and fails to connect to it in the same breath, which is what
    a user saw on a released build: the ready stage passed and every asyncpg
    connect after it died with a reset mid-handshake.
    """
    try:
        sock.settimeout(_PROBE_REPLY_SECONDS)
        sock.sendall(_startup_packet())
        first = sock.recv(1)
    except OSError:
        return False
    if not first:
        return False
    try:
        # Leave the way a client should, so a probe does not litter the server
        # log with an incomplete-startup-packet warning on every attempt.
        sock.sendall(b"X\x00\x00\x00\x04")
    except OSError:
        pass
    return True


def _probe_cluster(pgdata: Path) -> str:
    """How this cluster answers right now: ``closed``, ``mute`` or ``answering``.

    The unix socket is tried first where the cluster has one. That order is not
    a preference, it is the only reading that cannot be answered by a stranger:
    a system PostgreSQL on 5432 would accept a TCP connect and satisfy a probe
    asking about a cluster in a temporary directory it has never heard of. The
    socket path comes out of this cluster's own pidfile and belongs to it alone.

    TCP is tried when the pidfile reports a listen address, or when it is too
    short to say. Windows clusters answer here; on Linux and macOS the
    postmaster pixeltable-pgserver starts has no TCP listener at all, and asking
    it for one is how a healthy cluster gets reported dead.

    ``mute`` is reported only when something did accept a connection, so the
    distinction survives a cluster that offers two families and answers on
    neither: an open socket anywhere outranks a closed one everywhere.
    """
    saw_open_socket = False

    sock_path = _unix_socket_path(pgdata)
    if sock_path is not None and hasattr(socket, "AF_UNIX"):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(_PROBE_CONNECT_SECONDS)
                s.connect(str(sock_path))
                saw_open_socket = True
                if _speaks_postgres(s):
                    return _ANSWERING
        except OSError:
            pass

    if _listens_on_tcp(pgdata):
        port = _port_from_pidfile(pgdata)
        if port is not None:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=_PROBE_CONNECT_SECONDS) as s:
                    saw_open_socket = True
                    if _speaks_postgres(s):
                        return _ANSWERING
            except OSError:
                pass

    return _MUTE if saw_open_socket else _CLOSED


def _accepts_a_connection(pgdata: Path) -> bool:
    """One attempt to reach this cluster, answered only by the cluster itself.

    Kept as the yes/no reading the waiting loops want. It is true only for
    ``answering``: an open socket with nothing behind it is not a database, and
    treating it as one is the defect this module carried into a release.
    """
    return _probe_cluster(pgdata) == _ANSWERING


def _cluster_answers(pgdata: Path, timeout_seconds: float) -> bool:
    """True when this cluster accepts a connection, on any family it offers.

    Separate from :func:`_wait_until_connectable`, which exists to sit out a
    multi minute crash recovery and deliberately pauses after it succeeds so the
    following attach finds a finished pidfile. This one asks a much smaller
    question, whether a cluster we have just been told is ready is actually
    there, so it answers the moment the socket opens and costs a healthy boot
    nothing. Always tries at least once, however small the window.
    """
    deadline = time.monotonic() + max(timeout_seconds, 0.0)
    while True:
        if _accepts_a_connection(pgdata):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.5)


def _wait_until_connectable(pgdata: Path, deadline: float) -> bool:
    """Block until the embedded postmaster accepts connections, or deadline.

    Connects with a raw socket, which succeeds as soon as recovery finishes and
    the postmaster opens its listen socket. This is far more robust than parsing
    the pidfile, which is incomplete while recovery runs. Returns ``True`` if it
    became connectable before ``deadline``, else ``False``.

    Shares :func:`_accepts_a_connection` with the ready-stage probe rather than
    repeating the connect, because the address family a cluster listens on is a
    property of the cluster and not of the reason we are asking.

    Says so periodically while it waits. The caller emits one ``pg:progress``
    marker before calling this and then nothing at all until it returns, which
    on a slow recovery is up to the whole boot budget of silence - ten minutes
    by default. Both readers of that silence get it wrong: the user watches a
    line that stopped counting down, and the launcher, which decides a backend
    is stuck when it has said nothing for a while, cannot tell a cluster that is
    working from one that is wedged. A heartbeat is what makes the difference
    visible, so it is progress reporting and not decoration.
    """
    next_heartbeat = time.monotonic() + _RECOVERY_HEARTBEAT_SECONDS
    while time.monotonic() < deadline:
        if _accepts_a_connection(pgdata):
            # Give PostgreSQL a breath after the socket opens so the very next
            # get_server() attach finds status == 'ready'.
            time.sleep(1.0)
            return True
        now = time.monotonic()
        if now >= next_heartbeat:
            next_heartbeat = now + _RECOVERY_HEARTBEAT_SECONDS
            emit_stage(
                "pg",
                "progress",
                f"Recovering the local database, this can take a few minutes ({max(int(deadline - now), 0)}s left)",
            )
        time.sleep(2.0)
    return False


def _decode_pg_log(raw: bytes) -> str | None:
    """Turn bytes of ``<pgdata>/log`` into the characters its readers see.

    The codec is the one ``Path.read_text()`` uses with no encoding, because
    that is what ``pixeltable-pgserver`` calls; UTF-8 is tried second for a
    build running in UTF-8 mode. The newlines are normalised because on Windows
    the postmaster's output lands in this file as CRLF while every text-mode
    read of it hands back bare newlines, and two spellings of the same lines
    never compare equal. ``None`` when nothing decodes it.
    """
    for encoding in (locale.getpreferredencoding(False), "utf-8"):
        try:
            decoded = raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
        return decoded.replace("\r\n", "\n").replace("\r", "\n")
    return None


class _PgLogEchoCap(logging.Filter):
    """Keep a boot's echo of ``<pgdata>/log`` down to the lines that boot wrote.

    ``pixeltable-pgserver`` hands ``pg_ctl`` the cluster log with ``-l``, which
    opens it for append, and when ``pg_ctl`` then fails or times out it logs the
    WHOLE file: ``self.log.read_text()`` in ``ensure_postgres_running``. Nothing
    truncates or rotates that file, so on the tenth start it replays nine earlier
    starts, and on the hundredth it replays ninety-nine. The desktop launcher
    pumps this process's output into ``desktop-launcher.log``, so what a user saw
    on opening the application was every FATAL line their installation had ever
    produced, stamped with the time it was re-read rather than the time it
    happened.

    That is expensive twice over. The user is alarmed by months of dead history,
    and anyone reading the report counts those lines and reads a long-standing
    installation as a badly broken one.

    The cap is a filter rather than a rotation because the history has to stay
    where it is. Support asks a user for that file, so deleting the oldest part
    of it on a schedule trades one problem for a worse one. This only shortens
    what reaches the stream: the boot records how large the file was before it
    started, and an oversized record from that library has exactly that prefix
    replaced by a line naming where it still lives. What remains is what this
    boot produced, which is the part anyone diagnosing this boot needs.

    Anything still over the limit after that is trimmed from the front, keeping
    the tail, because the end of a PostgreSQL log is where it says why it
    stopped.
    """

    def __init__(self) -> None:
        super().__init__()
        self._log: Path | None = None
        self._baseline = 0
        self._armed = False

    def rebase(self, log: Path) -> None:
        """Record how far the log had already grown before this boot appends to it."""
        self._log = log
        try:
            self._baseline = log.stat().st_size
            self._armed = True
        except FileNotFoundError:
            # A fresh cluster has no log at all yet. That is a definite answer
            # rather than a missing one: this boot inherits nothing, so whatever
            # the file holds afterwards is its own.
            self._baseline = 0
            self._armed = True
        except OSError:
            # The size is unknown. A baseline of zero would read as "the file
            # was empty", and everything in it would then be claimed as this
            # boot's own work. Decline to answer instead of answering wrongly.
            self._baseline = 0
            self._armed = False

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            # A record we cannot render is a record we cannot measure. Let the
            # logging machinery deal with it exactly as it would without us.
            return True
        if len(message) <= _PG_LOG_ECHO_LIMIT:
            return True
        record.msg = self._condense(message)
        # Clearing the args matters: the condensed text is already formatted, and
        # a PostgreSQL line holding a per cent sign would otherwise be re-read as
        # a format spec and raise inside the handler.
        record.args = ()
        return True

    def _condense(self, message: str) -> str:
        history = self._history()
        if history and history in message:
            inherited = history.count("\n")
            message = message.replace(
                history,
                f"[{inherited} earlier lines, from runs before this one, left in {self._log}]\n",
            )
        if len(message) <= _PG_LOG_ECHO_LIMIT:
            return message
        kept = message[-_PG_LOG_ECHO_LIMIT:]
        return f"[{len(message) - len(kept)} characters trimmed, the full log is at {self._log}]\n{kept}"

    def _history(self) -> str:
        """The log as it stood at :meth:`rebase`, spelled the way the library reads it.

        The spelling is :func:`_decode_pg_log`'s job, and it decides whether the
        prefix is found at all: get it wrong and the cap silently degrades from
        stripping the history to merely trimming the echo.

        A file now smaller than the baseline was replaced rather than appended
        to, so none of what it holds was inherited and there is nothing to
        strip. Saying so here keeps a caller from having to order its steps
        around this.
        """
        if self._log is None or self._baseline <= 0:
            return ""
        try:
            if self._log.stat().st_size < self._baseline:
                return ""
            with self._log.open("rb") as handle:
                head = handle.read(self._baseline)
        except OSError:
            return ""
        return _decode_pg_log(head) or ""

    def appended_since_rebase(self, log: Path) -> str | None:
        """What ``log`` has gained since :meth:`rebase`, or ``None`` when unknown.

        ``None`` is "ask the file yourself": this cap is tracking a different
        file, was never armed, could not measure the file when it was armed, or
        the file has been replaced since. It is never "nothing was added", which
        is the empty string and is a real answer about a real start.
        """
        if self._log != log or not self._armed:
            return None
        try:
            if log.stat().st_size < self._baseline:
                return None
            with log.open("rb") as handle:
                handle.seek(self._baseline)
                fresh = handle.read()
        except OSError:
            return None
        return _decode_pg_log(fresh)


#: The single installed :class:`_PgLogEchoCap`. :func:`boot` can run more than
#: once in a process (the CLI's commands, the tests), and a filter added per call
#: would stack up copies that each re-scan the file.
_pg_log_echo_cap: _PgLogEchoCap | None = None


def _cap_pg_log_echo(pgdata: Path) -> _PgLogEchoCap:
    """Arm the log-echo cap for the boot that is about to run, and return it.

    Installing on the logger rather than on a handler is deliberate: :func:`boot`
    runs before the application configures logging, so the library's records
    reach the launcher through ``logging.lastResort``, which has no handler of
    ours to attach to. A filter on the logger runs in ``Logger.handle``, before
    any of that is decided.
    """
    global _pg_log_echo_cap
    if _pg_log_echo_cap is None:
        _pg_log_echo_cap = _PgLogEchoCap()
        logging.getLogger(_PGSERVER_LOGGER).addFilter(_pg_log_echo_cap)
    _pg_log_echo_cap.rebase(pgdata / "log")
    return _pg_log_echo_cap


def _launcher_log_path() -> Path:
    """Best-effort path to the desktop launcher log the STAGE markers land in.

    The Tauri desktop shell pumps this process's stdout (where :func:`emit_stage`
    writes) into ``~/.openestimate/desktop-launcher.log``. Naming it in the fatal
    log line points a stuck user straight at the file that holds the real cause.
    """
    return Path.home() / ".openestimate" / "desktop-launcher.log"


def _pg_failure_detail(pgdata: Path, last_exc: Exception | None) -> str:
    """Build a short human-readable reason for an embedded-PG boot failure.

    Carries the REAL underlying error (exception type and its message, not just
    the class name) plus the tail of the PostgreSQL log, so the ``STAGE:pg:fail``
    marker the launcher shows names an actionable cause instead of an opaque one.

    The tail is taken from what THIS start appended, not from the end of the
    file. They are the same thing only when the start reached PostgreSQL: a
    ``pg_ctl`` that fails before the postmaster writes a line leaves the last
    three lines of the file belonging to some run months ago, and this string is
    rendered on the failure screen as the cause of what is happening now. That
    is the misreading this whole change is about, and it is worse here than in
    the log, because this screen is the only thing a user whose window will not
    paint can read. When the start added nothing, say so.
    """
    detail = "Could not start the local database"
    if last_exc is not None:
        message = str(last_exc).replace("\n", " ").replace("\r", " ").strip()
        if message and message != type(last_exc).__name__:
            detail += f": {type(last_exc).__name__}: {message[:200]}"
        else:
            detail += f": {type(last_exc).__name__}"
    log = pgdata / "log"
    try:
        if log.exists():
            cap = _pg_log_echo_cap
            fresh = cap.appended_since_rebase(log) if cap is not None else None
            if fresh is None:
                # Nobody noted where this start began, so the whole file is all
                # we can honestly offer. This is the pre-existing behaviour.
                fresh = log.read_text(encoding="utf-8", errors="ignore")
                empty_note = ""
            else:
                # Deliberately without the path: this goes on the launcher's
                # failure screen, which already carries the log location, and a
                # screen a user photographs for a report is the wrong place to
                # spell out their home directory.
                empty_note = " (this start wrote nothing to the postgres log)"
            tail = fresh.splitlines()[-3:]
            joined = " ".join(line.strip() for line in tail if line.strip())
            detail += f" (postgres log: {joined})" if joined else empty_note
    except OSError:
        pass
    return detail


def auto_migrate_legacy_sqlite(data_dir: Path | str) -> str:
    """One-time transparent SQLite -> embedded-PostgreSQL data migration.

    Runs only when ALL hold: embedded PG is running, a legacy
    ``<data_dir>/openestimate.db`` exists with content, the target is PostgreSQL,
    and the embedded cluster has no app rows yet (so an already-populated PG is
    never clobbered). On success the SQLite file is renamed to
    ``openestimate.db.migrated`` (with a numeric suffix if needed) so it never
    re-runs. Never raises -- returns a human-readable status string for the
    caller to log/print. A no-op (and safe) when the preconditions don't hold.
    """
    if _server is None:
        return "skip: embedded PostgreSQL not running"

    sqlite_file = Path(data_dir).expanduser() / "openestimate.db"
    try:
        if not sqlite_file.exists() or sqlite_file.stat().st_size == 0:
            return "skip: no legacy SQLite database to migrate"
    except OSError as exc:
        return f"skip: cannot stat {sqlite_file}: {exc!r}"

    sync_url = os.environ.get("DATABASE_SYNC_URL", "")
    if "postgresql" not in sync_url:
        return "skip: target is not PostgreSQL"

    try:
        from sqlalchemy import create_engine

        from app.scripts import migrate_sqlite_to_postgres as migrator
    except Exception as exc:  # noqa: BLE001
        logger.error("auto-migration unavailable: %r", exc)
        return f"error: migration module import failed: {exc!r}"

    dst = None
    src = None
    try:
        base = migrator._load_metadata()
        dst = create_engine(sync_url)
        base.metadata.create_all(dst)

        existing = migrator._target_has_rows(dst, base)
        if existing:
            return f"skip: embedded PostgreSQL already has data (e.g. '{existing}')"

        src = migrator._make_source_engine(f"sqlite:///{sqlite_file.as_posix()}")
        skipped = migrator._copy_all(src, dst, base, 1000)
        migrator._reset_sequences(dst, base)
    except Exception as exc:  # noqa: BLE001
        logger.exception("SQLite -> PostgreSQL auto-migration failed")
        return f"error: {exc!r}"
    finally:
        for eng in (src, dst):
            if eng is not None:
                try:
                    eng.dispose()
                except Exception:  # noqa: BLE001
                    pass

    # Rename the source so a later boot does not migrate again.
    backup = sqlite_file.with_name(sqlite_file.name + ".migrated")
    counter = 0
    while backup.exists():
        counter += 1
        backup = sqlite_file.with_name(f"{sqlite_file.name}.migrated.{counter}")
    try:
        sqlite_file.rename(backup)
        kept = backup.name
    except OSError:
        logger.warning("migrated but could not rename %s", sqlite_file)
        kept = sqlite_file.name + " (rename failed)"

    msg = f"migrated SQLite -> embedded PostgreSQL (skipped {skipped} unconvertible rows); legacy db kept as {kept}"
    logger.info(msg)
    return msg


def retain() -> None:
    """Pin the cluster so an application shutdown in this process leaves it running.

    The application stops the embedded cluster from its own shutdown handler,
    which is right when the application booted it. It is wrong when something
    longer-lived did: the test session boots one cluster for the whole run, and
    without this pin the first test that exercises the application's shutdown
    takes the database down for every test after it.

    The owner keeps the cluster and stops it with ``shutdown(force=True)``.
    """
    global _retained
    _retained = True


def _prune_dead_holders(server: object) -> int:
    """Forget recorded holders of the cluster whose processes no longer exist.

    ``pixeltable-pgserver`` keeps one process identifier per process that opened
    the cluster, in ``.handle_pids.json`` beside the data directory, and stops
    the postmaster on the way out only when the list it reads back names this
    process and nothing else. The list is appended to on the way in and edited
    on the way out, so a holder that was killed rather than allowed to exit
    never removes itself and every later process reads a list that still names
    it. Nothing in the library prunes the leftovers.

    That turns a clean stop into a one-time event. Until this release the only
    way this application stopped on Windows was by ending its process tree, so
    every machine that has run it already carries identifiers that will never be
    removed: measured on an upgraded install, nine recorded holders of which
    eight belonged to processes that no longer existed. Without this prune the
    graceful stop below would be skipped on exactly the machines it was written
    for, and skipped silently, because a skipped stop and a completed one look
    identical from outside.

    Only identifiers whose process demonstrably does not exist are dropped, and
    never this process's own. The opposite mistake is the dangerous one: drop a
    holder that is alive and the cluster is stopped underneath a process still
    using it, so anything uncertain, including :mod:`psutil` being unavailable,
    counts as alive and is kept. Removal goes through the library's own list
    object rather than rewriting the file, so the two cannot disagree about the
    format, and the whole thing is advisory: a failure here leaves the previous
    behaviour rather than preventing the stop from being attempted.

    Returns the number of identifiers dropped.
    """
    try:
        pid_list = getattr(server, "global_process_id_list", None)
        if pid_list is None:
            return 0
        recorded = list(pid_list.get())
        mine = os.getpid()
        dead = [pid for pid in recorded if pid != mine and not _pid_alive(pid)]
        for pid in dead:
            pid_list.get_and_remove(pid)
        if dead:
            logger.debug("dropped %d recorded holder(s) of the embedded cluster that no longer exist", len(dead))
        else:
            others = [pid for pid in recorded if pid != mine]
            if others:
                # Say this out loud. A stop that is skipped and a stop that
                # completed look identical from outside, which is how the
                # skipped case went unnoticed in the first place, and the two
                # reasons to skip need telling apart: another process really is
                # using the cluster, or this machine cannot tell.
                logger.info(
                    "the embedded cluster is recorded as held by %d other live process(es), leaving it running",
                    len(others),
                )
        return len(dead)
    except Exception:  # noqa: BLE001
        logger.debug("could not prune the embedded PostgreSQL holder list", exc_info=True)
        return 0


#: Budgets of the desktop stop: a fast shutdown checkpoints and disconnects
#: every session, immediate is the crash-safe fallback. Together they stay well
#: inside the launcher's wait, unlike the library's sixty second default.
_DESKTOP_FAST_STOP_SECONDS = 20
_DESKTOP_IMMEDIATE_STOP_SECONDS = 4


def _stop_for_desktop(server: object) -> bool:
    """Stop the cluster the desktop app booted, whoever else is recorded as a holder.

    The library stops the postmaster only when this process is its last
    recorded holder, so a stale or foreign entry left it running after the app
    closed, and its own stop waits up to a minute. The desktop app always stops
    its database on exit, so this ignores the holder list, bounds the wait and
    logs the timing. Returns ``True`` once no postmaster remains; ``False``
    leaves the library's stop to run as the fallback.
    """
    try:
        from app.config import desktop_mode

        if not desktop_mode():
            return False
        pgdata = Path(getattr(server, "pgdata"))  # noqa: B009
        pid = _read_pidfile_pid(pgdata)
        if pid is None or not _pid_alive(pid):
            return True
        pg_ctl = _pg_ctl_path()
        if pg_ctl is None:
            return False
        for mode, wait in (("fast", _DESKTOP_FAST_STOP_SECONDS), ("immediate", _DESKTOP_IMMEDIATE_STOP_SECONDS)):
            began = time.monotonic()
            try:
                subprocess.run(  # noqa: S603
                    [str(pg_ctl), "-D", str(pgdata), "-m", mode, "-w", "-t", str(wait), "stop"],
                    capture_output=True,
                    timeout=wait + 5,
                    check=False,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("pg_ctl stop -m %s failed at %s: %r", mode, pgdata, exc)
            gone = not _pid_alive(pid)
            logger.info(
                "embedded PostgreSQL pg_ctl stop -m %s took %.2fs (stopped=%s)", mode, time.monotonic() - began, gone
            )
            if gone:
                with contextlib.suppress(Exception):
                    server.global_process_id_list.get_and_remove(os.getpid())  # type: ignore[attr-defined]
                return True
    except Exception:  # noqa: BLE001
        logger.warning("desktop PostgreSQL stop failed", exc_info=True)
    return False


def shutdown(*, force: bool = False) -> None:
    """Stop the embedded cluster if this process booted one (safe to always call).

    A cluster pinned by :func:`retain` is left alone unless ``force`` is passed,
    which only its owner should do.
    """
    global _server, _retained
    if _server is None:
        return
    if _retained and not force:
        logger.debug("embedded PostgreSQL is retained by its owner, leaving it running")
        return
    _retained = False
    try:
        if _stop_for_desktop(_server):
            return
        # The library stops the postmaster only when the holders it reads back
        # are this process alone, and it never drops one a killed holder left
        # behind. Prune those first or the stop below is quietly skipped.
        _prune_dead_holders(_server)
        _server.cleanup()
        # Routine stop: keep it at debug so a shutdown that happens BECAUSE
        # startup failed cannot add log noise on top of the real cause. Genuine
        # cleanup errors below still log with a traceback.
        logger.debug("embedded PostgreSQL stopped")
    except Exception:  # noqa: BLE001
        logger.debug("embedded PostgreSQL cleanup failed", exc_info=True)
    finally:
        _server = None
