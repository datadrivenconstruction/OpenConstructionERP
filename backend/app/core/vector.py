# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Vector database integration - LanceDB (embedded) or Qdrant (server).

Default: LanceDB - embedded vector DB, runs in-process like SQLite.
No Docker, no server, no network. Data at ~/.openestimator/data/vectors/.

Alternative: Qdrant - for server/production deployments.
Switch via VECTOR_BACKEND=qdrant env var.

Usage:
    from app.core.vector import vector_db, encode_texts, vector_status

    vectors = encode_texts(["concrete wall 24cm C30/37"])
    vector_db().add(items)
    results = vector_db().search(query_vector, region="DE_BERLIN", limit=10)
"""

import logging
import threading
import time
from pathlib import Path
from typing import Any

from app.core.semantic_switch import SemanticSearchDisabled, semantic_search_enabled

logger = logging.getLogger(__name__)

COST_TABLE = "cost_items"
# Legacy default - kept as a fallback so existing CWICR LanceDB tables built
# with all-MiniLM-L6-v2 still load.  The active model is now resolved per call
# from `Settings.embedding_model_name` (multilingual by default).
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIM = 384
QDRANT_SNAPSHOT_DIM = 3072  # Dimension for pre-built Qdrant snapshots from GitHub

# ── Multi-collection schemas ─────────────────────────────────────────────
#
# Generic collection schema used by every non-cost collection (BOQ, documents,
# tasks, risks, BIM elements, …).  All collections share this exact shape so
# the EmbeddingAdapter layer in `core/vector_index.py` can write to any one
# of them through the same code path.
#
#   id          UUID string - matches the source row PK
#   vector      list[float] - embedding (dimension = settings.embedding_model_dim)
#   text        canonical text that was embedded (for snippet rendering)
#   tenant_id   UUID string - multi-tenant scope filter
#   project_id  UUID string or "" - per-project scope filter
#   module      short module name ("boq", "documents", …)
#   payload     JSON string - light metadata for hit rendering without an
#               extra Postgres roundtrip (title, status, ordinal, etc.)
GENERIC_FIELDS: tuple[str, ...] = (
    "id",
    "vector",
    "text",
    "tenant_id",
    "project_id",
    "module",
    "payload",
)


# ── Embedding ──────────────────────────────────────────────────────────────


_embedder_instance: Any = None
_embedder_tried: bool = False

# Serialises the construction of the singleton above, and nothing else.
#
# ``get_embedder`` is reachable from several threads at once - the embedding
# pool's worker threads, the default asyncio executor, any request handler that
# needs a vector - and building the model takes seconds. Without this lock every
# thread that arrives while the first one is still inside
# ``SentenceTransformer(...)`` sees ``_embedder_instance is None`` and builds its
# own copy. They all then assign to the same global, so all but the last are
# dropped on the floor: the cost is paid, the memory is held until the garbage
# collector gets to them, and the log shows one "Loaded" line per loser.
#
# Measured, macos-latest, desktop-release run 33841183277: three simultaneous
# constructions, three "Loaded sentence-transformers model" lines 138 ms apart,
# then SIGSEGV before the pool could report itself initialised. Three is
# ``min(4, os.cpu_count())`` on that runner, which is the number of warm-up jobs
# the embedding pool submits at startup.
#
# The fast path stays lock-free: once the singleton exists, callers return it
# without touching the lock at all.
_embedder_load_lock = threading.Lock()


def _has_module(name: str) -> bool:
    """Check if a module is importable WITHOUT actually importing it.

    Used during startup to report availability of optional dependencies
    (qdrant-client, sentence-transformers) without triggering heavy
    native imports like torch - which on Windows + Anaconda can cause
    MKL/OMP DLL conflicts that terminate the process silently.
    """
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _resolve_active_model() -> tuple[str, int]:
    """Resolve the embedding model name + dim from settings.

    Returns ``(model_name, dim)``.  Settings are consulted lazily so that
    test fixtures can override them via the env var ``EMBEDDING_MODEL_NAME``
    without restarting the process.
    """
    try:
        from app.config import get_settings

        s = get_settings()
        return s.embedding_model_name, s.embedding_model_dim
    except Exception:
        return EMBEDDING_MODEL, EMBEDDING_DIM


_active_model_name: str | None = None


def reset_embedder() -> None:
    """Clear the failure latch so the next ``get_embedder`` call retries.

    :func:`get_embedder` latches its failure for the lifetime of the process on
    purpose (see its docstring - a stuck retry loop once starved the request
    path of the GIL). That latch is correct while nothing changes underneath
    it, and wrong the moment something does: a first boot with no weights on
    disk fails the load, sets the latch, and then the background download
    finishes into a process that will never look again. Semantic search would
    stay unavailable until a restart, which makes the download decorative.

    So the installer calls this the instant weights land, exactly as
    ``reset_qdrant_client`` exists for the client the first boot-time probe
    latched to ``None``.

    A *working* embedder is deliberately left alone. Clearing one would send
    the next request that needs it into a cold model load - tens of seconds,
    inside a request thread, at a moment the user did not ask for and cannot
    see. That is precisely the blocking this whole feature promises never to
    do, and the prize for paying it is at most a better model than the one
    already answering. It gets picked up on the next restart instead.
    """
    global _embedder_instance, _embedder_tried, _active_model_name
    # Under the same lock as the load, or a reset that lands while a load is
    # running is undone by that load's own failure latch a second later.
    with _embedder_load_lock:
        if _embedder_instance is not None:
            return
        _embedder_tried = False
        _active_model_name = None


def _candidate_sources(name: str) -> list[str]:
    """Return what to hand ``SentenceTransformer`` for the model ``name``.

    A locally installed copy comes first: the installer puts complete weights
    under the platform's data directory, and loading from that path works with
    no network at all, which is the whole point of having downloaded them.
    The bare hub id stays as the second candidate so an installation that
    never ran the installer behaves exactly as it did before - the loader
    resolves it through its own cache, and downloads it if it must.

    That last clause is exactly what an operator switches off with a falsy
    ``OE_DOWNLOAD_EMBEDDING_MODEL``, so the hub id is dropped when the lock is
    set. Without this the lock governed only the explicit installer while this
    loader still reached the network on first embed: measured on a first run
    with the lock set, the log carried thirty-four requests to the model hub.
    They were fast only because a cache happened to be warm, and on the
    air-gapped unit the lock exists for they are a stall, not a fetch.

    With the lock set and no local copy there is nothing left to try, and
    returning nothing is the honest answer: the caller logs that no model could
    be loaded and semantic search stays off, which beats a slow failure that
    looks like a hang.
    """
    try:
        from app.core.embedding_installer import find_installed_model

        local = find_installed_model(name)
    except Exception:  # noqa: BLE001 - a missing installer is not a reason to stop loading
        local = None

    try:
        from app.core.embedding_installer import hub_fetch_allowed

        # On the desktop the hub id is also withheld until the user asks for
        # the model, because resolving it is an unasked download.
        locked = not hub_fetch_allowed()
    except Exception:  # noqa: BLE001 - same reasoning as above
        locked = False

    if local is not None:
        return [str(local)] if locked else [str(local), name]
    return [] if locked else [name]


def get_embedder():
    """Get singleton embedding model.

    Resolution order:
        1. ``settings.embedding_model_name`` (multilingual-e5-small by default)
        2. ``settings.embedding_model_fallback`` (all-MiniLM-L6-v2)

    Uses sentence-transformers (PyTorch) directly.  FastEmbed is skipped
    because its ONNX model cache can become corrupted and hang on
    initialisation on Windows + Anaconda.

    Failure mode: once both primary and fallback models fail to load
    (offline install, broken HF cache, torch meta-tensor bug), the
    singleton stays ``None`` and ``_embedder_tried`` flips to ``True``
    so subsequent calls return ``None`` without re-running the multi-
    second download cascade. The cost-vector upsert path observed this
    in v2.9.30 - a stuck background task was hitting both models in a
    loop ~every second, burning ~10s of CPU per iteration and starving
    the match-elements request path of the GIL.
    """
    if _embedder_instance is not None:
        return _embedder_instance
    # Switched off in Settings: answer like a missing model, but without
    # setting ``_embedder_tried``, so turning it on works without a restart.
    if not semantic_search_enabled():
        return None
    # Short-circuit: a prior call exhausted both candidate models.
    # Without this guard every caller pays the multi-second retry cost.
    if _embedder_tried:
        return None

    with _embedder_load_lock:
        # Both checks again, because the thread that held the lock while we
        # waited for it has usually just answered the question. Repeating them
        # is what turns N concurrent callers into one load; skipping them is
        # what made a desktop build die on its second launch.
        if _embedder_instance is not None:
            return _embedder_instance
        if _embedder_tried:
            return None
        return _load_embedder()


def _resolve_device() -> str | None:
    """Decide which torch device the encoder is built on.

    ``None`` means say nothing and let sentence-transformers pick, which is what
    happened everywhere before this function existed and is still what happens
    on a normal server install.

    A frozen build gets ``"cpu"``, and that is the whole point of this function.
    Left to itself sentence-transformers selects the best accelerator it can
    see, which on any Apple Silicon machine is Metal: the log of the run that
    prompted this reads ``No device provided, using mps``. A frozen bundle
    dispatching inference to Metal from several threads at once is a
    combination we neither test nor need, and on macOS it does not survive.

    Measured, desktop-release run 33851623420, macos-latest, the restart leg:
    the encoder loads exactly once and successfully, the process then raises
    SIGSEGV before the pool reports itself initialised, and the last line
    before the crash is the multiprocessing resource tracker complaining about
    a leaked semaphore. The same leg with ``OE_VECTOR_POOL_WORKERS=0`` serves
    normally, which is the bisect that puts the fault in the pool or in what it
    warms rather than in the model load. What the pool does immediately after
    the load is run several encode calls at once against the one model object.

    The accelerator buys little here in any case. This is a 384 dimensional
    sentence encoder embedding short strings, and a desktop workspace is not
    the machine anyone chose for throughput.

    ``OE_VECTOR_DEVICE`` overrides both branches, so a person who wants Metal on
    their own desktop build can ask for it, and so this can be measured from
    both sides rather than only asserted.
    """
    import os
    import sys

    override = (os.environ.get("OE_VECTOR_DEVICE") or "").strip()
    if override:
        return override

    if getattr(sys, "frozen", False):
        return "cpu"

    try:
        from app.config import desktop_mode

        if desktop_mode():
            return "cpu"
    except Exception:  # noqa: BLE001 - config is not worth a failed model load
        pass

    return None


def _load_embedder():
    """Build the singleton. Only ever called with ``_embedder_load_lock`` held.

    Split out of :func:`get_embedder` so the lock scope is one line and reads as
    one: everything here writes the module globals and must not run twice.
    """
    global _embedder_instance, _embedder_tried, _active_model_name

    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:
        logger.warning("sentence-transformers not installed: %s", exc)
        _embedder_tried = True
        return None

    # A model load commits a few hundred MB at once. On a machine that has
    # already run out of commit memory it fails inside native code, and a
    # failure there is not always an exception: desktop reports show an access
    # violation a minute later. Declining here leaves semantic search off and
    # the rest of the application up.
    low = _commit_too_low_for("model load", _MIN_COMMIT_MB_FOR_LOAD)
    if low:
        _embedder_tried = True
        return None

    device = _resolve_device()
    primary, dim = _resolve_active_model()
    fallback_name = EMBEDDING_MODEL
    try:
        from app.config import get_settings

        fallback_name = get_settings().embedding_model_fallback or EMBEDDING_MODEL
    except Exception:
        pass

    for candidate in (primary, fallback_name):
        # A locally installed copy is tried before the bare hub id. The name we
        # record stays the hub id either way, so status pages keep naming the
        # model rather than a directory on someone's disk.
        for source in _candidate_sources(candidate):
            try:
                if device is None:
                    _embedder_instance = SentenceTransformer(source)
                else:
                    _embedder_instance = SentenceTransformer(source, device=device)
                _active_model_name = candidate
                logger.info(
                    "Loaded sentence-transformers model: %s from %s (~%dd) on device %s",
                    candidate,
                    source,
                    dim,
                    device or "chosen by sentence-transformers",
                )
                return _embedder_instance
            except Exception as exc:
                logger.warning("Failed to load embedding model %s from %s: %s", candidate, source, exc)
                if _is_out_of_memory(exc):
                    # Trying the next candidate would load a second model into
                    # the memory the first one could not get. That is what the
                    # customer log shows: e5 failed with os error 1455, the
                    # fallback was fetched and loaded anyway, and the process
                    # died with an access violation shortly after.
                    logger.warning(
                        "Out of memory while loading the embedding model; semantic search stays off "
                        "until the next start instead of loading a fallback model"
                    )
                    _embedder_tried = True
                    return None
                continue

    logger.warning("No embedding model could be loaded (tried %s, %s)", primary, fallback_name)
    _embedder_tried = True
    return None


def embedder_status() -> dict[str, Any]:
    """Report whether the embedding model can answer, and why not when it cannot.

    Cheap on purpose: it never triggers a load, so a status page cannot pay the
    multi-second download cascade that :func:`get_embedder` guards against. The
    states are distinct because the remedies are: a missing library is an
    install, a failed load is usually a model that has not been fetched yet or a
    broken cache, and "not_loaded" simply means nothing has asked for a vector
    since the process started.
    """
    name, dim = _resolve_active_model()
    if _embedder_instance is not None:
        return {"available": True, "state": "ready", "model": active_model_name(), "dimension": dim}
    if not _has_module("sentence_transformers"):
        return {"available": False, "state": "library_missing", "model": name, "dimension": dim}
    if not semantic_search_enabled():
        return {"available": False, "state": "disabled", "model": name, "dimension": dim}
    if _embedder_tried:
        return {"available": False, "state": "load_failed", "model": name, "dimension": dim}
    return {"available": False, "state": "not_loaded", "model": name, "dimension": dim}


def active_model_name() -> str:
    """Return the model name currently loaded into memory, or the configured
    name if nothing has been loaded yet.  Used by ``vector_status()`` and the
    multi-collection layer to detect drift between an indexed collection and
    the live model.
    """
    if _active_model_name:
        return _active_model_name
    name, _ = _resolve_active_model()
    return name


# Commit memory (RAM plus page file) the OS must still be able to promise
# before heavy native work starts. Below it, the work is declined with an
# ordinary exception rather than risked as a native allocation failure.
_MIN_COMMIT_MB_FOR_LOAD = 1024
_MIN_COMMIT_MB_FOR_ENCODE = 384

# Desktop: one inference at a time, in small batches. Concurrent forward
# passes on the one model object multiply peak memory, and the attention
# buffers of a 64-text batch at full sequence length run to hundreds of MB on
# their own. The embedding pool docstring records the earlier frozen-build
# SIGSEGV that only went away with the pool off.
_DESKTOP_BATCH_SIZE = 16
_SERVER_BATCH_SIZE = 64
_desktop_encode_lock = threading.Lock()


def _is_desktop() -> bool:
    try:
        from app.config import desktop_mode

        return desktop_mode()
    except Exception:  # noqa: BLE001 - config is not worth a failed encode
        return False


def _is_out_of_memory(exc: BaseException) -> bool:
    from app.core.crash_diagnostics import is_out_of_memory_error

    return is_out_of_memory_error(exc)


def _commit_too_low_for(what: str, floor_mb: int) -> bool:
    """True, with a warning, when available commit memory is under ``floor_mb``.

    Unknown counts as enough: the probe exists to avoid a known wall, not to
    refuse work on a platform that reports nothing.
    """
    from app.core.crash_diagnostics import available_commit_mb

    avail = available_commit_mb()
    if avail is None or avail >= floor_mb:
        return False
    logger.warning(
        "Skipping embedding %s: only %.0f MB of memory left (RAM plus page file), need %d MB",
        what,
        avail,
        floor_mb,
    )
    return True


def encode_texts(texts: list[str]) -> list[list[float]]:
    """Encode texts to vectors. Works with both FastEmbed and sentence-transformers."""
    if _embedder_instance is None and not semantic_search_enabled():
        raise SemanticSearchDisabled()
    if _is_desktop():
        if _commit_too_low_for("inference", _MIN_COMMIT_MB_FOR_ENCODE):
            raise RuntimeError("Not enough free memory for semantic indexing right now")
        with _desktop_encode_lock:
            return _encode_texts_unlocked(texts, _DESKTOP_BATCH_SIZE)
    return _encode_texts_unlocked(texts, _SERVER_BATCH_SIZE)


def _encode_texts_unlocked(texts: list[str], batch_size: int) -> list[list[float]]:
    embedder = get_embedder()
    if embedder is None:
        # Of the two named, sentence-transformers is in requirements-desktop.lock
        # and fastembed is not, so a bundle here is missing one it does ship: the
        # repair wording rather than DESKTOP_NO_EXTRA. get_embedder() only ever
        # tries sentence-transformers anyway.
        from app.core.self_upgrade import repair_hint  # noqa: PLC0415

        raise RuntimeError(
            "No embedding model available. " + repair_hint("Install fastembed or sentence-transformers.")
        )

    # FastEmbed returns generator
    if hasattr(embedder, "embed"):
        return [v.tolist() for v in embedder.embed(texts)]

    # sentence-transformers returns numpy array
    return embedder.encode(texts, show_progress_bar=False, batch_size=batch_size).tolist()


async def encode_texts_async(texts: list[str]) -> list[list[float]]:
    """Async wrapper - dispatch encode based on current concurrency.

    Smart routing (see ``app.core.embedding_pool``):
        * If the configured pool is up AND another encode is currently
          in flight, dispatch this call to the pool so the two calls
          run on different workers in parallel.
        * Otherwise (no in-flight calls, or pool disabled), run encode
          inline via ``asyncio.to_thread`` - this avoids the IPC
          overhead a process pool would add for what's already a fast
          single call.

    The smart route gives us best-of-both-worlds:
        single-call p50 stays at ~300 ms (no pool overhead);
        50× concurrent p95 drops because the pool absorbs the burst.
    """
    import asyncio

    # Empty input - skip both pool dispatch and the embedder altogether.
    if not texts:
        return []

    try:
        from app.core import embedding_pool as _pool_mod
    except Exception:
        _pool_mod = None  # type: ignore[assignment]

    # Increment in-flight count so the NEXT concurrent caller sees
    # ``inflight > 1`` and routes to the pool. Wrap the whole call so
    # even on exception we decrement - a leak would mean every future
    # call routes to the pool unnecessarily.
    if _pool_mod is not None:
        _pool_mod._inflight += 1
    try:
        # Route to pool ONLY if (a) the pool is up and (b) at least
        # one OTHER call is in flight (so this one would otherwise
        # serialise behind it). With ``inflight == 1`` we're alone -
        # encode inline.
        if _pool_mod is not None and _pool_mod._pool is not None and _pool_mod._inflight > 1:
            try:
                pooled = await _pool_mod.encode_texts_pooled(texts)
                if pooled is not None:
                    return pooled
            except Exception:
                pass

        return await asyncio.to_thread(encode_texts, texts)
    finally:
        if _pool_mod is not None:
            _pool_mod._inflight = max(0, _pool_mod._inflight - 1)


# ── LanceDB (default, embedded) ───────────────────────────────────────────


def _get_vector_dir() -> Path:
    """Resolve LanceDB storage directory."""
    from app.config import get_settings

    settings = get_settings()
    if settings.vector_data_dir:
        p = Path(settings.vector_data_dir)
    else:
        from app.core.home_state import LEGACY_HOME_ROOT, home_state_dir_or_legacy

        p = home_state_dir_or_legacy(LEGACY_HOME_ROOT, "data", "vectors")
    p.mkdir(parents=True, exist_ok=True)
    return p


_lancedb_instance: Any = None
_lancedb_tried: bool = False


def _get_lancedb():
    """Get singleton LanceDB connection. Retries if previously failed."""
    global _lancedb_instance, _lancedb_tried
    if _lancedb_instance is not None:
        return _lancedb_instance
    if not semantic_search_enabled():
        return None
    # Retry each time if not yet connected (e.g. package installed after startup)
    try:
        import lancedb

        db_path = str(_get_vector_dir())
        _lancedb_instance = lancedb.connect(db_path)
        logger.info("LanceDB connected at %s", db_path)
        return _lancedb_instance
    except ImportError as exc:
        # lancedb ships in the optional [vector] extra; app.main already warns
        # once at boot, so a plain install must not log an ERROR on every start.
        if not _lancedb_tried:
            logger.info("LanceDB not installed (optional [vector] extra): %s", exc)
            _lancedb_tried = True
        return None
    except Exception as exc:
        if not _lancedb_tried:
            logger.error("Failed to connect LanceDB: %s", exc)
            _lancedb_tried = True
        return None


def _lancedb_ensure_table(db: Any) -> bool:
    """Ensure cost_items table exists."""
    try:
        tables = db.table_names()
        if COST_TABLE not in tables:
            import pyarrow as pa

            schema = pa.schema(
                [
                    pa.field("id", pa.string()),
                    pa.field("vector", pa.list_(pa.float32(), EMBEDDING_DIM)),
                    pa.field("code", pa.string()),
                    pa.field("description", pa.string()),
                    pa.field("unit", pa.string()),
                    pa.field("rate", pa.float64()),
                    pa.field("region", pa.string()),
                ]
            )
            db.create_table(COST_TABLE, schema=schema)
            logger.info("Created LanceDB table: %s", COST_TABLE)
        return True
    except Exception as exc:
        logger.error("Failed to ensure LanceDB table: %s", exc)
        return False


def _lancedb_status() -> dict[str, Any]:
    """Get LanceDB status."""
    db = _get_lancedb()
    if db is None:
        return {"connected": False, "engine": "lancedb", "error": "LanceDB init failed"}

    try:
        tables = db.table_names()
        info: dict[str, Any] = {
            "connected": True,
            "engine": "lancedb",
            "path": str(_get_vector_dir()),
            "tables": len(tables),
        }
        if COST_TABLE in tables:
            tbl = db.open_table(COST_TABLE)
            info["cost_collection"] = {
                "vectors_count": tbl.count_rows(),
                "points_count": tbl.count_rows(),
                "status": "ready",
                "dimension": _lancedb_dimension(tbl),
            }
        else:
            info["cost_collection"] = None
        # Multi-collection inventory - every non-cost collection registered by
        # the EmbeddingAdapter layer.  Lightweight: just a row count per table.
        generic_collections: dict[str, dict[str, Any]] = {}
        for table_name in tables:
            if table_name == COST_TABLE:
                continue
            try:
                tbl = db.open_table(table_name)
                generic_collections[table_name] = {
                    "vectors_count": tbl.count_rows(),
                    "status": "ready",
                }
            except Exception as exc:  # pragma: no cover - defensive
                generic_collections[table_name] = {"status": "error", "error": str(exc)}
        info["collections"] = generic_collections
        # LAZY checks - never instantiate heavy torch/qdrant during status.
        # Loading torch during startup on Windows + Anaconda can trigger
        # a silent MKL/OMP DLL conflict that terminates the process.
        #
        # ``can_restore_snapshots`` is False on LanceDB by design: the
        # Qdrant snapshot endpoint (3072-d embeddings, ~1.1 GB per region)
        # requires a running Qdrant server. Having ``qdrant_client``
        # pip-installed doesn't imply Qdrant is reachable - and the UI
        # used the flag to route clicks into the Qdrant path, which
        # raised "Qdrant not available" from /vector/restore-snapshot on
        # every region click. The LanceDB path (/vector/load-github)
        # already covers all regions with 384-d embeddings; snapshots
        # are a Qdrant-only feature.
        info["can_restore_snapshots"] = False
        info["can_generate_locally"] = _has_module("sentence_transformers")
        info["embedding_dim"] = EMBEDDING_DIM
        info["backend"] = "lancedb"
        info["model_name"] = active_model_name()
        return info
    except Exception as exc:
        return {"connected": False, "engine": "lancedb", "error": str(exc)}


# ── Multi-collection LanceDB helpers ─────────────────────────────────────


import re as _re

# Allowlist for string fields interpolated into LanceDB WHERE expressions.
# Only printable ASCII minus single-quote and backslash are allowed so a
# caller-supplied region / project_id / tenant_id can never break out of
# the surrounding ``field = '<value>'`` literal.  The cap (128 chars) is
# generous - real values are ≤ 64 chars.
_LANCEDB_SAFE_STRING_RE = _re.compile(r"^[^\x00-\x1f\x7f'\\]{1,128}$")


def _safe_quote_scalar(value: str, field: str = "field") -> str | None:
    """Validate and single-quote a scalar string for a LanceDB WHERE literal.

    Returns the quoted string (``'value'``) when the input passes the
    allowlist, or ``None`` when it must be rejected.  Callers MUST treat
    a ``None`` return as "drop this filter" - never fall through to
    interpolating the raw value.

    The allowlist is intentionally restrictive (printable ASCII excluding
    ``'`` and ``\\``) so the function stays correct even when LanceDB
    changes its SQL parser internals.  Legitimate CWICR region codes and
    UUID strings all pass; only crafted injection payloads fail.
    """
    if not isinstance(value, str) or not value:
        return None
    if not _LANCEDB_SAFE_STRING_RE.match(value):
        logger.warning(
            "LanceDB filter: unsafe %s value rejected (injection guard): %r",
            field,
            value[:80],
        )
        return None
    return f"'{value}'"


def _safe_quote_ids(raw_ids: list[Any]) -> list[str]:
    """Validate and quote a list of row ids for inclusion in a LanceDB SQL filter.

    LanceDB has no parameterised query API for the ``WHERE`` clause we
    need on ``DELETE``, so we have to interpolate strings.  This helper
    is the boundary check that prevents SQL injection: every id is
    re-parsed as a strict UUID, and anything that fails parsing is
    silently dropped (the adapter layer always passes UUIDs from
    SQLAlchemy ``GUID()`` columns, so a parse failure indicates either a
    bug or an attack).

    Returns a list of single-quoted UUID strings ready for ``IN (...)``.
    """
    import uuid as _uuid

    out: list[str] = []
    for raw in raw_ids:
        try:
            parsed = _uuid.UUID(str(raw))
        except (ValueError, AttributeError, TypeError):
            logger.debug("Dropping non-UUID id from LanceDB filter: %r", raw)
            continue
        out.append(f"'{parsed}'")
    return out


def _ensure_generic_table(db: Any, collection_name: str, dim: int) -> bool:
    """Ensure a generic LanceDB table for a non-cost collection exists.

    The schema is uniform across every collection so the EmbeddingAdapter
    layer (``core/vector_index.py``) can write to any collection through a
    single code path.  Idempotent: returns True if the table already exists
    or was just created.
    """
    try:
        if collection_name in db.table_names():
            return True
        import pyarrow as pa

        schema = pa.schema(
            [
                pa.field("id", pa.string()),
                pa.field("vector", pa.list_(pa.float32(), dim)),
                pa.field("text", pa.string()),
                pa.field("tenant_id", pa.string()),
                pa.field("project_id", pa.string()),
                pa.field("module", pa.string()),
                pa.field("payload", pa.string()),
            ]
        )
        db.create_table(collection_name, schema=schema)
        logger.info("Created LanceDB collection: %s (%dd)", collection_name, dim)
        return True
    except Exception as exc:
        logger.error("Failed to ensure LanceDB collection %s: %s", collection_name, exc)
        return False


def _lancedb_index_generic(collection_name: str, items: list[dict], dim: int) -> int:
    """Upsert generic items into a non-cost LanceDB collection.

    Each item must have all of ``GENERIC_FIELDS``.  Existing rows with the
    same ``id`` are deleted before insert (LanceDB has no native upsert).
    """
    db = _get_lancedb()
    if db is None:
        raise RuntimeError("LanceDB not available")
    if not items:
        return 0
    if not _ensure_generic_table(db, collection_name, dim):
        raise RuntimeError(f"Cannot ensure collection {collection_name}")

    tbl = db.open_table(collection_name)
    quoted_ids = _safe_quote_ids([it["id"] for it in items])
    if quoted_ids:
        try:
            tbl.delete(f"id IN ({', '.join(quoted_ids)})")
        except Exception:
            pass
    tbl.add(items)
    return len(items)


def _lancedb_search_generic(
    collection_name: str,
    query_vector: list[float],
    *,
    project_id: str | None = None,
    tenant_id: str | None = None,
    limit: int = 10,
    extra_where: str | None = None,
) -> list[dict]:
    """Search a generic LanceDB collection for similar vectors."""
    db = _get_lancedb()
    if db is None:
        return []
    try:
        if collection_name not in db.table_names():
            return []
        tbl = db.open_table(collection_name)
    except Exception:
        return []

    q = tbl.search(query_vector).limit(limit)
    where_parts: list[str] = []
    if project_id:
        safe_pid = _safe_quote_scalar(project_id, "project_id")
        if safe_pid:
            where_parts.append(f"project_id = {safe_pid}")
    if tenant_id:
        safe_tid = _safe_quote_scalar(tenant_id, "tenant_id")
        if safe_tid:
            where_parts.append(f"tenant_id = {safe_tid}")
    if extra_where:
        where_parts.append(extra_where)
    if where_parts:
        # An id list must narrow the candidates before the nearest-neighbour cut.
        q = q.where(" AND ".join(where_parts), prefilter=bool(extra_where))

    results = q.to_list()
    return [
        {
            "id": r["id"],
            "score": round(max(0.0, 1.0 - r.get("_distance", 0)), 4),
            "text": r.get("text", ""),
            "tenant_id": r.get("tenant_id", ""),
            "project_id": r.get("project_id", ""),
            "module": r.get("module", ""),
            "payload": r.get("payload", "{}"),
        }
        for r in results
    ]


def _lancedb_delete_generic(collection_name: str, ids: list[str]) -> int:
    """Delete items by id from a generic collection.

    Each id is validated as a strict UUID before being interpolated into
    the LanceDB filter via :func:`_safe_quote_ids`, blocking the
    string-interpolation injection vector that would otherwise exist on
    a backend that takes attacker-supplied row ids.
    """
    db = _get_lancedb()
    if db is None or not ids:
        return 0
    try:
        if collection_name not in db.table_names():
            return 0
        tbl = db.open_table(collection_name)
        quoted_ids = _safe_quote_ids(ids)
        if not quoted_ids:
            return 0
        tbl.delete(f"id IN ({', '.join(quoted_ids)})")
        return len(quoted_ids)
    except Exception as exc:
        logger.warning("delete_generic %s failed: %s", collection_name, exc)
        return 0


#: Columns of a generic record other than the vector, in schema order.
_GENERIC_RECORD_FIELDS: tuple[str, ...] = tuple(f for f in GENERIC_FIELDS if f != "vector")


def _lancedb_get_generic(collection_name: str, row_id: str) -> dict | None:
    """Return the stored record for ``row_id`` without its vector, or None.

    The id goes through the same strict-UUID check as the delete path before it
    is interpolated into the filter. Any failure answers None ("not stored").
    """
    db = _get_lancedb()
    if db is None:
        return None
    quoted_ids = _safe_quote_ids([row_id])
    if not quoted_ids:
        return None
    try:
        if collection_name not in db.table_names():
            return None
        rows = (
            db.open_table(collection_name)
            .search()
            .where(f"id = {quoted_ids[0]}")
            .select(list(_GENERIC_RECORD_FIELDS))
            .limit(1)
            .to_list()
        )
    except Exception as exc:
        logger.debug("get_generic %s failed: %s", collection_name, exc)
        return None
    if not rows:
        return None
    return {f: rows[0].get(f, "") for f in _GENERIC_RECORD_FIELDS}


def _lancedb_count_generic(collection_name: str) -> int:
    """Return row count for a generic collection (0 if missing)."""
    db = _get_lancedb()
    if db is None:
        return 0
    try:
        if collection_name not in db.table_names():
            return 0
        return db.open_table(collection_name).count_rows()
    except Exception:
        return 0


def _lancedb_index(items: list[dict]) -> int:
    """Index items into LanceDB. Each item: {id, vector, code, description, unit, rate, region}.

    Cost item IDs originate from ``CostItem.id`` (a SQLAlchemy ``GUID()``
    column) so they're always UUID strings - :func:`_safe_quote_ids`
    enforces that as a defence-in-depth boundary check.
    """
    db = _get_lancedb()
    if db is None:
        raise RuntimeError("LanceDB not available")
    _lancedb_ensure_table(db)

    if not items:
        return 0

    tbl = db.open_table(COST_TABLE)

    # Delete existing items with same IDs (upsert)
    quoted_ids = _safe_quote_ids([it["id"] for it in items])
    if quoted_ids:
        try:
            tbl.delete(f"id IN ({', '.join(quoted_ids)})")
        except Exception:
            pass  # Table might be empty

    tbl.add(items)
    return len(items)


def _lancedb_search(
    query_vector: list[float],
    region: str | None = None,
    limit: int = 10,
    ids: list[str] | None = None,
) -> list[dict]:
    """Search LanceDB for similar vectors."""
    db = _get_lancedb()
    if db is None:
        return []

    try:
        tbl = db.open_table(COST_TABLE)
    except Exception:
        return []

    q = tbl.search(query_vector).limit(limit)
    where_parts: list[str] = []
    if region:
        safe_region = _safe_quote_scalar(region, "region")
        if safe_region:
            where_parts.append(f"region = {safe_region}")
    if ids is not None:
        quoted = _safe_quote_ids(ids)
        if not quoted:
            return []
        where_parts.append(f"id IN ({', '.join(quoted)})")
    if where_parts:
        # Filter before the nearest-neighbour cut, so the top-k comes from the subset.
        q = q.where(" AND ".join(where_parts), prefilter=True)

    results = q.to_list()
    return [
        {
            "id": r["id"],
            "score": round(max(0.0, 1.0 - r.get("_distance", 0)), 4),
            "code": r.get("code", ""),
            "description": r.get("description", ""),
            "unit": r.get("unit", ""),
            "rate": r.get("rate", 0.0),
            "region": r.get("region", ""),
        }
        for r in results
    ]


# ── Qdrant (server mode) ──────────────────────────────────────────────────


_qdrant_instance: Any = None
_qdrant_tried: bool = False
_qdrant_last_attempt_ts: float = 0.0
_QDRANT_RETRY_COOLDOWN_S: float = 5.0
# Bounded connect/request timeout (seconds) for the Qdrant probe. Keep it
# tight: ``vector_status()`` runs this on every ``/api/system/status`` poll
# (offloaded to a worker thread by the caller), so a wedged or unreachable
# Qdrant must fail fast rather than hang the probe thread for tens of
# seconds. 2s is comfortably above a healthy localhost round-trip.
_QDRANT_CONNECT_TIMEOUT_S: float = 2.0


def reset_qdrant_client() -> None:
    """Drop the cached client so the next ``_get_qdrant`` call reconnects.

    Called by ``/api/v1/match_elements/qdrant/install`` after a successful
    spawn - without this the rest of the backend keeps returning
    ``"Qdrant not reachable"`` because the first boot-time probe latched
    a ``None`` client. Cheap to call: no-op when nothing is cached.
    """
    global _qdrant_instance, _qdrant_tried, _qdrant_last_attempt_ts
    _qdrant_instance = None
    _qdrant_tried = False
    _qdrant_last_attempt_ts = 0.0


def _get_qdrant():
    """Get Qdrant client (only used when VECTOR_BACKEND=qdrant).

    First call attempts a connection and caches the result. On failure
    we record the timestamp and rate-limit reconnect attempts to once
    every ``_QDRANT_RETRY_COOLDOWN_S`` so a brief network blip doesn't
    turn into a permanently-disabled vector backend for the lifetime
    of the process. Explicit reconnect available via
    ``reset_qdrant_client()`` (called by the install endpoint).
    """
    global _qdrant_instance, _qdrant_tried, _qdrant_last_attempt_ts
    if _qdrant_instance is not None:
        return _qdrant_instance
    if _qdrant_tried:
        # Self-healing: retry after the cooldown so a delayed Qdrant
        # spawn (manual start, supervisor restart, brief container
        # restart) recovers without a process restart.
        if (time.monotonic() - _qdrant_last_attempt_ts) < _QDRANT_RETRY_COOLDOWN_S:
            return None
    _qdrant_tried = True
    _qdrant_last_attempt_ts = time.monotonic()
    try:
        from qdrant_client import QdrantClient

        from app.config import get_settings

        url = get_settings().qdrant_url or "http://localhost:6333"
        client = QdrantClient(
            url=url,
            timeout=_QDRANT_CONNECT_TIMEOUT_S,
            check_compatibility=False,
        )
        client.get_collections()
        _qdrant_instance = client
        logger.info("Connected to Qdrant at %s", url)
        return client
    except Exception as exc:
        logger.info("Qdrant not available: %s", exc)
        return None


# ── Public API (auto-selects backend) ──────────────────────────────────────


def _backend() -> str:
    from app.config import get_settings

    return get_settings().vector_backend


def _lancedb_dimension(tbl: Any) -> int | None:
    """Width of the ``vector`` column, or None if the table has none."""
    try:
        return int(tbl.schema.field("vector").type.list_size)
    except Exception:  # noqa: BLE001 - absent or not a fixed-size list
        return None


def vector_status() -> dict[str, Any]:
    """Get vector DB status."""
    if _backend() == "qdrant":
        client = _get_qdrant()
        if client is None:
            return {"connected": False, "engine": "qdrant", "error": "Qdrant not reachable"}
        try:
            from app.core.vector import COST_TABLE as CT

            collections = [c.name for c in client.get_collections().collections]
            info: dict[str, Any] = {"connected": True, "engine": "qdrant", "collections": len(collections)}
            if CT in collections:
                col = client.get_collection(CT)
                # qdrant-client >=1.9 dropped ``CollectionInfo.vectors_count``;
                # prefer ``points_count`` and fall back resiliently so a
                # client version bump can never crash collection-info reads.
                count = getattr(col, "points_count", None)
                if count is None:
                    count = getattr(col, "vectors_count", None)
                if count is None:
                    try:
                        count = client.count(CT).count
                    except Exception:
                        count = 0
                count = int(count or 0)
                params = getattr(getattr(col, "config", None), "params", None)
                vec = getattr(params, "vectors", None)
                if isinstance(vec, dict):  # named vectors: take the first
                    vec = next(iter(vec.values()), None)
                info["cost_collection"] = {
                    "vectors_count": count,
                    "points_count": count,
                    "status": col.status.value if col.status else "unknown",
                    "dimension": getattr(vec, "size", None),
                }
            else:
                info["cost_collection"] = None
            info["can_restore_snapshots"] = True
            # Lazy - see note on _lancedb_status above.
            info["can_generate_locally"] = _has_module("sentence_transformers")
            info["embedding_dim"] = QDRANT_SNAPSHOT_DIM
            info["backend"] = "qdrant"
            return info
        except Exception:
            logger.warning("Qdrant status probe failed", exc_info=True)
            return {"connected": False, "engine": "qdrant", "error": "Qdrant status probe failed"}

    return _lancedb_status()


def _qdrant_vector_size(client: Any, name: str) -> int | None:
    """Return the configured vector dimension of an existing Qdrant collection.

    Handles both the single-unnamed-vector layout (``VectorParams``) and the
    named-vectors layout (``dict[str, VectorParams]``).  Returns ``None`` when
    the size cannot be determined so callers can fall back gracefully.
    """
    try:
        cfg = client.get_collection(name).config.params.vectors
    except Exception:
        return None
    size = getattr(cfg, "size", None)
    if size is not None:
        return int(size)
    if isinstance(cfg, dict) and cfg:
        first = next(iter(cfg.values()))
        size = getattr(first, "size", None)
        return int(size) if size is not None else None
    return None


def vector_index(items: list[dict]) -> int:
    """Index items into vector DB. Items: [{id, vector, code, description, unit, rate, region}]."""
    if _backend() == "qdrant":
        client = _get_qdrant()
        if client is None:
            raise RuntimeError("Qdrant not available")
        from qdrant_client.models import Distance, PointStruct, VectorParams

        # The collection dimension must match the vectors we are about to
        # write.  Those come from the active embedding model, so derive the
        # size from the data itself (falling back to the configured model dim
        # for an empty call).  Creating the cost collection at the fixed
        # GitHub-snapshot dimension instead made every local upsert fail with a
        # Qdrant 400 ("expected dim 3072, got 384"), so the catalogue badge
        # stayed stuck at 0 vectorised items (issue #170).
        vec_dim = (
            len(items[0]["vector"]) if items and items[0].get("vector") is not None else _resolve_active_model()[1]
        )

        collections = [c.name for c in client.get_collections().collections]
        if COST_TABLE not in collections:
            client.create_collection(COST_TABLE, vectors_config=VectorParams(size=vec_dim, distance=Distance.COSINE))
        else:
            # A collection left over from a different embedding model (for
            # example a 3072-d prebuilt snapshot that was later cleared) is
            # incompatible with locally generated vectors.  Rebuild it at the
            # correct size so indexing proceeds instead of 400-ing - the old
            # vectors could not be searched with the current model anyway.
            existing_dim = _qdrant_vector_size(client, COST_TABLE)
            if existing_dim is not None and existing_dim != vec_dim:
                logger.warning(
                    "Cost vector collection %r has dim %d but the active model "
                    "produces dim %d; rebuilding it to match the model.",
                    COST_TABLE,
                    existing_dim,
                    vec_dim,
                )
                client.delete_collection(COST_TABLE)
                client.create_collection(
                    COST_TABLE, vectors_config=VectorParams(size=vec_dim, distance=Distance.COSINE)
                )

        points = [
            PointStruct(
                id=it["id"], vector=it["vector"], payload={k: v for k, v in it.items() if k not in ("id", "vector")}
            )
            for it in items
        ]
        client.upsert(COST_TABLE, points=points)
        return len(points)

    return _lancedb_index(items)


def vector_search(
    query_vector: list[float],
    region: str | None = None,
    limit: int = 10,
    ids: list[str] | None = None,
) -> list[dict]:
    """Search for similar vectors.

    ``ids`` restricts the search to those cost items before ranking; the
    caller narrows them in SQL by catalogue, category and the like.
    """
    if ids is not None and not ids:
        return []
    if _backend() == "qdrant":
        client = _get_qdrant()
        if client is None:
            return []
        from qdrant_client.models import FieldCondition, Filter, HasIdCondition, MatchValue

        must: list[Any] = []
        if region:
            must.append(FieldCondition(key="region", match=MatchValue(value=region)))
        if ids is not None:
            must.append(HasIdCondition(has_id=list(ids)))
        search_filter = Filter(must=must) if must else None
        response = client.query_points(COST_TABLE, query=query_vector, query_filter=search_filter, limit=limit)
        return [{"id": h.id, "score": round(h.score, 4), **h.payload} for h in response.points]

    return _lancedb_search(query_vector, region, limit, ids)


# ── Multi-collection public API ──────────────────────────────────────────
#
# These functions are the entry points used by ``core/vector_index.py`` and
# every per-module ``vector_adapter.py``.  They mirror the cost-collection
# helpers above but accept a ``collection_name`` so the same code path can
# write to oe_boq_positions, oe_documents, oe_tasks, oe_risks, etc.
#
# The Qdrant branch lazy-creates collections with cosine distance and the
# embedding dimension from settings.  The LanceDB branch delegates to
# ``_ensure_generic_table`` / ``_lancedb_index_generic`` above.


def vector_index_collection(collection_name: str, items: list[dict]) -> int:
    """Upsert generic items into ``collection_name``.

    Each item must contain ``id, vector, text, tenant_id, project_id,
    module, payload`` (see ``GENERIC_FIELDS``).  ``payload`` must already
    be JSON-encoded as a string so the LanceDB schema stays uniform.
    """
    if not items:
        return 0
    _, dim = _resolve_active_model()

    if _backend() == "qdrant":
        client = _get_qdrant()
        if client is None:
            raise RuntimeError("Qdrant not available")
        from qdrant_client.models import Distance, PointStruct, VectorParams

        collections = [c.name for c in client.get_collections().collections]
        if collection_name not in collections:
            client.create_collection(
                collection_name,
                vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
            )

        points: list[Any] = []
        for it in items:
            payload_dict = it.get("payload")
            if isinstance(payload_dict, str):
                import json as _json

                try:
                    payload_dict = _json.loads(payload_dict)
                except Exception:
                    payload_dict = {}
            elif not isinstance(payload_dict, dict):
                payload_dict = {}
            qdrant_payload = {
                "text": it.get("text", ""),
                "tenant_id": it.get("tenant_id", ""),
                "project_id": it.get("project_id", ""),
                "module": it.get("module", ""),
                **payload_dict,
            }
            points.append(PointStruct(id=it["id"], vector=it["vector"], payload=qdrant_payload))
        client.upsert(collection_name, points=points)
        return len(points)

    return _lancedb_index_generic(collection_name, items, dim)


def vector_search_collection(
    collection_name: str,
    query_vector: list[float],
    *,
    project_id: str | None = None,
    tenant_id: str | None = None,
    limit: int = 10,
    ids: list[str] | None = None,
) -> list[dict]:
    """Search ``collection_name`` for nearest neighbours.

    ``ids`` restricts the ranking to those rows (an empty list matches nothing).

    Returns a list of hits with ``id, score, text, tenant_id, project_id,
    module, payload``.  ``payload`` is returned as a JSON string for
    LanceDB and as the original dict (re-serialised) for Qdrant - callers
    should treat it as opaque and let ``core/vector_index.py`` decode it.
    """
    if ids is not None and not ids:
        return []
    if _backend() == "qdrant":
        client = _get_qdrant()
        if client is None:
            return []
        from qdrant_client.models import FieldCondition, Filter, HasIdCondition, MatchValue

        must_clauses: list[Any] = []
        if ids is not None:
            must_clauses.append(HasIdCondition(has_id=list(ids)))
        if project_id:
            must_clauses.append(FieldCondition(key="project_id", match=MatchValue(value=project_id)))
        if tenant_id:
            must_clauses.append(FieldCondition(key="tenant_id", match=MatchValue(value=tenant_id)))
        search_filter = Filter(must=must_clauses) if must_clauses else None
        try:
            response = client.query_points(
                collection_name,
                query=query_vector,
                query_filter=search_filter,
                limit=limit,
            )
            results = response.points
        except Exception as exc:
            logger.debug("Qdrant search %s failed: %s", collection_name, exc)
            return []
        import json as _json

        # Reserved keys are extracted from the Qdrant payload via ``get``
        # (NOT ``pop``) so we never mutate the source dict - the qdrant
        # client may cache result objects and other consumers downstream
        # would otherwise see a stripped payload.
        _RESERVED = {"text", "tenant_id", "project_id", "module"}
        out: list[dict] = []
        for h in results:
            raw_payload = h.payload or {}
            if not isinstance(raw_payload, dict):
                raw_payload = {}
            text = str(raw_payload.get("text") or "")
            tid = str(raw_payload.get("tenant_id") or "")
            pid = str(raw_payload.get("project_id") or "")
            mod = str(raw_payload.get("module") or "")
            # Build the user-facing payload without the reserved keys, but
            # without touching the qdrant-owned dict.
            user_payload = {k: v for k, v in raw_payload.items() if k not in _RESERVED}
            out.append(
                {
                    "id": str(h.id),
                    "score": round(h.score, 4),
                    "text": text,
                    "tenant_id": tid,
                    "project_id": pid,
                    "module": mod,
                    "payload": _json.dumps(user_payload, ensure_ascii=False),
                }
            )
        return out

    return _lancedb_search_generic(
        collection_name,
        query_vector,
        project_id=project_id,
        tenant_id=tenant_id,
        limit=limit,
        extra_where=_ids_where(ids),
    )


def _ids_where(ids: list[str] | None) -> str | None:
    """LanceDB predicate for an id restriction, or None when there is none."""
    if ids is None:
        return None
    quoted = _safe_quote_ids(ids)
    return f"id IN ({', '.join(quoted)})" if quoted else "1 = 0"


def vector_delete_collection(collection_name: str, ids: list[str]) -> int:
    """Delete points by id from ``collection_name``.  Idempotent."""
    if not ids:
        return 0
    if _backend() == "qdrant":
        client = _get_qdrant()
        if client is None:
            return 0
        try:
            from qdrant_client.models import PointIdsList

            client.delete(
                collection_name,
                points_selector=PointIdsList(points=ids),  # type: ignore[arg-type]
            )
            return len(ids)
        except Exception as exc:
            logger.debug("Qdrant delete %s failed: %s", collection_name, exc)
            return 0
    return _lancedb_delete_generic(collection_name, ids)


def vector_get_collection_record(collection_name: str, row_id: str) -> dict | None:
    """Return what ``collection_name`` stores for ``row_id``, without the vector.

    The record has the shape ``vector_index_collection`` writes, minus
    ``vector``: ``id, text, tenant_id, project_id, module, payload``, with
    ``payload`` as a JSON string on both backends. Blocking I/O, so async
    callers run it in a thread.

    Returns:
        The stored record, or None when the collection or the row does not
        exist or the backend cannot answer. Callers treat None as "not stored".
    """
    if not row_id:
        return None
    if _backend() == "qdrant":
        client = _get_qdrant()
        if client is None:
            return None
        try:
            records = client.retrieve(collection_name, ids=[row_id], with_payload=True, with_vectors=False)
        except Exception as exc:
            logger.debug("Qdrant retrieve %s failed: %s", collection_name, exc)
            return None
        if not records:
            return None
        import json as _json

        # Split the flat Qdrant payload back into the generic record the same
        # way ``vector_search_collection`` does for a hit.
        raw_payload = records[0].payload or {}
        if not isinstance(raw_payload, dict):
            raw_payload = {}
        reserved = {"text", "tenant_id", "project_id", "module"}
        return {
            "id": str(records[0].id),
            "text": str(raw_payload.get("text") or ""),
            "tenant_id": str(raw_payload.get("tenant_id") or ""),
            "project_id": str(raw_payload.get("project_id") or ""),
            "module": str(raw_payload.get("module") or ""),
            "payload": _json.dumps(
                {k: v for k, v in raw_payload.items() if k not in reserved},
                ensure_ascii=False,
            ),
        }
    return _lancedb_get_generic(collection_name, row_id)


def vector_count_collection(collection_name: str) -> int:
    """Return point count for ``collection_name`` (0 if missing)."""
    if _backend() == "qdrant":
        client = _get_qdrant()
        if client is None:
            return 0
        try:
            col = client.get_collection(collection_name)
            # ``points_count`` first, ``vectors_count`` (older clients) next,
            # then a live count() - version-tolerant across qdrant-client.
            count = getattr(col, "points_count", None)
            if count is None:
                count = getattr(col, "vectors_count", None)
            if count is None:
                count = client.count(collection_name).count
            return int(count or 0)
        except Exception:
            return 0
    return _lancedb_count_generic(collection_name)


def vector_count_with_payload_substring(
    collection_name: str,
    substring: str,
) -> int:
    """Count vectors whose stringified payload contains ``substring``.

    Used to surface per-catalogue vectorisation progress to the UI: we
    embed payload as a JSON string with the catalogue's region code in
    it, so a LIKE substring is enough to count "how many vectors come
    from this catalogue" without parsing JSON server-side.

    Returns 0 on any failure path so the caller can keep the call site
    one-line.
    """
    if not substring:
        return 0
    # Sanitise: only allow CWICR-style ids (LETTERS/digits/underscore)
    # so a malicious caller can't inject SQL into the LanceDB filter
    # expression. The whitelist is intentionally tight - every legitimate
    # CWICR id matches it (e.g. ``RU_STPETERSBURG``, ``USA_USD``).
    import re  # noqa: PLC0415

    if not re.fullmatch(r"[A-Z0-9_]{1,32}", substring):
        return 0
    if _backend() == "qdrant":
        # Qdrant filter API requires a typed PayloadSelector; for the
        # purposes of this UI counter we fall back to the unfiltered
        # collection count, which over-reports but doesn't break.
        return vector_count_collection(collection_name)
    db = _get_lancedb()
    if db is None:
        return 0
    try:
        if collection_name not in db.table_names():
            return 0
        tbl = db.open_table(collection_name)
        return int(tbl.count_rows(filter=f"payload LIKE '%{substring}%'"))
    except Exception as exc:
        logger.debug("vector_count_with_payload_substring failed: %s", exc)
        return 0


def vector_count_for_region(region: str) -> int:
    """Count cost-item vectors for a single catalogue region.

    Reads the SAME store the ``/vector/index/`` action writes - the cost
    collection ``COST_TABLE`` (``cost_items``) on both backends - filtered by
    the dedicated ``region`` field. This is what the per-catalogue
    "vectorised" badge in the UI must reflect, so the count rises right after
    a vectorise run instead of staying stuck (issue #170). Returns 0 on any
    failure so the call site stays one line.

    Note: the older ``vector_count_with_payload_substring`` counted a
    different collection (``oe_cost_items``) against a non-existent
    ``payload`` column, which is why the loaded-databases count never moved.
    """
    if not region:
        return 0
    if _backend() == "qdrant":
        client = _get_qdrant()
        if client is None:
            return 0
        try:
            from qdrant_client.models import FieldCondition, Filter, MatchValue

            flt = Filter(must=[FieldCondition(key="region", match=MatchValue(value=region))])
            # Qdrant create_collection is lazy; an un-vectorised region's
            # collection may not exist yet, in which case count() raises.
            collections = [c.name for c in client.get_collections().collections]
            if COST_TABLE not in collections:
                return 0
            return int(client.count(COST_TABLE, count_filter=flt, exact=True).count)
        except Exception as exc:
            logger.debug("vector_count_for_region (qdrant) failed: %s", exc)
            return 0
    db = _get_lancedb()
    if db is None:
        return 0
    try:
        if COST_TABLE not in db.table_names():
            return 0
        safe = _safe_quote_scalar(region, "region")
        if safe is None:
            return 0
        return int(db.open_table(COST_TABLE).count_rows(filter=f"region = {safe}"))
    except Exception as exc:
        logger.debug("vector_count_for_region (lancedb) failed: %s", exc)
        return 0
