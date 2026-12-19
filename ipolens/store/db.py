"""Evidence store (SQLAlchemy Core: SQLite for a laptop, PostgreSQL in the bank).

Append-only by construction:
  * `audit_events`, `decisions`, `versions`, `extractions` and `documents` reject UPDATE and DELETE at the
    database level (triggers), so even a privileged application bug cannot rewrite history.
  * every audit event carries hash(prev_hash + event): a hash chain. Altering or deleting any row breaks
    verification from that row on (`verify_chain`). With IPOLENS_AUDIT_KEY set the chain is an HMAC-SHA256
    chain, so even someone with write access to the database cannot forge a consistent chain without the key.
  * the chain head is read and extended inside one database-serialised transaction (PostgreSQL advisory
    transaction lock; SQLite BEGIN IMMEDIATE), with UNIQUE(prev_hash) as a backstop, so several workers or
    replicas can never fork the chain.
  * version numbers are UNIQUE per case, and `case_lock()` serialises work on one case across processes.
  * documents are stored content-addressed (sha256 file name), so a stored file cannot change without its
    identity changing.

Ops: `python -m ipolens.store.db verify` prints the verification result as JSON and exits 1 when it fails
(schedule it nightly). `python -m ipolens.store.db reap` marks interrupted jobs.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import gc
import hashlib
import hmac
import json
import os
import sys
import threading
import time
import zlib
from pathlib import Path

from sqlalchemy import (JSON, Column, Index, Integer, MetaData, String, Table, Text, UniqueConstraint, create_engine, event,
                        inspect, insert, select, text)
from sqlalchemy.engine import Engine

from ..core.config import ROOT, dumps

DB_URL = os.environ.get("IPOLENS_DB_URL", f"sqlite:///{(ROOT / 'var' / 'ipolens.db').as_posix()}")
OBJECTS = Path(os.environ.get("IPOLENS_OBJECT_DIR", ROOT / "var" / "objects"))
GENESIS = "0" * 64
CHAIN_LOCK_KEY = 0x1F0_5EA1            # advisory-lock key of the audit chain head (PostgreSQL)
CASE_LOCK_NS = 0x1F05                  # advisory-lock namespace for case locks (PostgreSQL)
CASE_LOCK_TIMEOUT = float(os.environ.get("IPOLENS_CASE_LOCK_TIMEOUT", "300"))
# keys that pipeline.compute() leaves out of snapshot_sha256, plus what the service adds after hashing
SNAPSHOT_HASH_EXCLUDE = ("computed_at", "timings", "snapshot_sha256", "extraction_id")

md = MetaData()
cases = Table("cases", md,
              Column("case_id", String(80), primary_key=True), Column("issuer", String(200)), Column("board", String(20)),
              Column("config_dir", Text), Column("created_by", String(80)), Column("created_at", String(40)), Column("meta", JSON))
documents = Table("documents", md,
                  Column("id", Integer, primary_key=True, autoincrement=True), Column("case_id", String(80), index=True),
                  Column("doc_id", String(40)), Column("file_name", String(255)), Column("doc_type", String(40)), Column("tier", Integer),
                  Column("sha256", String(64)), Column("size_bytes", Integer), Column("pages", Integer), Column("version_date", String(20)),
                  Column("source_owner", String(200)), Column("confidentiality", String(20)), Column("storage_path", Text),
                  Column("ingested_at", String(40)), Column("ingested_by", String(80)), Column("meta", JSON))
extractions = Table("extractions", md,
                    Column("id", Integer, primary_key=True, autoincrement=True), Column("case_id", String(80), index=True),
                    Column("mode", String(20)), Column("model", String(120)), Column("created_at", String(40)), Column("created_by", String(80)),
                    Column("artifact", JSON), Column("artifact_sha256", String(64)))
decisions = Table("decisions", md,
                  Column("id", Integer, primary_key=True, autoincrement=True), Column("case_id", String(80), index=True),
                  Column("extraction_id", Integer, index=True), Column("kind", String(30)), Column("exception_id", String(120)),
                  Column("action", String(30)), Column("payload", JSON), Column("reason", Text), Column("actor", String(80)),
                  Column("role", String(30)), Column("at", String(40)))
versions = Table("versions", md,
                 Column("id", Integer, primary_key=True, autoincrement=True), Column("case_id", String(80), index=True),
                 Column("version", Integer), Column("extraction_id", Integer), Column("decision_count", Integer),
                 Column("snapshot", JSON), Column("snapshot_sha256", String(64)), Column("created_at", String(40)),
                 Column("created_by", String(80)), Column("trigger", Text),
                 # small copies of snapshot["summary"] and snapshot["gate"], so listings never load the snapshot blob
                 Column("summary", JSON), Column("gate", JSON),
                 UniqueConstraint("case_id", "version", name="ux_versions_case_version"))
comments = Table("comments", md,
                 Column("id", Integer, primary_key=True, autoincrement=True), Column("case_id", String(80), index=True),
                 Column("target", String(120)), Column("text", Text), Column("actor", String(80)), Column("role", String(30)), Column("at", String(40)))
audit_events = Table("audit_events", md,
                     Column("seq", Integer, primary_key=True, autoincrement=True), Column("case_id", String(80), index=True),
                     Column("ts", String(40)), Column("actor", String(80)), Column("role", String(30)), Column("action", String(60)),
                     Column("target", Text), Column("before", Text), Column("after", Text), Column("reason", Text),
                     Column("version", Integer), Column("prev_hash", String(64)), Column("hash", String(64)),
                     Column("meta", Text),          # canonical JSON text; part of the event hash when present
                     Column("alg", String(10)),     # "sha256" or "hmac"; NULL on events written before this column existed
                     UniqueConstraint("prev_hash", name="ux_audit_prev_hash"))
jobs = Table("jobs", md,
             Column("id", String(40), primary_key=True), Column("case_id", String(80)), Column("kind", String(40)),
             Column("status", String(20)), Column("progress", Integer), Column("message", Text), Column("created_at", String(40)),
             Column("finished_at", String(40)), Column("created_by", String(80)))

APPEND_ONLY = ("audit_events", "decisions", "versions", "extractions", "documents")
VERSION_META_COLS = [c for c in versions.c if c.name != "snapshot"]
# columns added after the first release: (table, column, SQL type), applied to older databases on open
_ADDED_COLUMNS = (("versions", "summary", "JSON"), ("versions", "gate", "JSON"), ("audit_events", "meta", "TEXT"),
                  ("audit_events", "alg", "VARCHAR(10)"))
_UNIQUE_INDEXES = (("ux_versions_case_version", "versions", "case_id, version"), ("ux_audit_prev_hash", "audit_events", "prev_hash"))


class StoreUpgradeError(RuntimeError):
    pass


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _audit_key() -> bytes | None:
    k = os.environ.get("IPOLENS_AUDIT_KEY", "").strip()
    return k.encode() if k else None


def snapshot_hash(snap: dict) -> str:
    """The hash pipeline.compute() stamps on a snapshot, recomputed from the stored snapshot."""
    return hashlib.sha256(dumps({k: v for k, v in snap.items() if k not in SNAPSHOT_HASH_EXCLUDE}).encode()).hexdigest()


def _case_key(case_id: str) -> int:
    return zlib.crc32(case_id.encode()) & 0x7FFFFFFF


class _FileLock:
    """Exclusive OS lock on a small side file. Works across processes (and across threads holding separate handles)
    on Windows and POSIX, and is independent of SQLite's own locks, so it cannot deadlock against normal writes."""

    def __init__(self, path: Path, timeout: float):
        self.path, self.timeout, self.fh = path, timeout, None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a+b")
        deadline = time.monotonic() + self.timeout
        delay = 0.01
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if time.monotonic() > deadline:
                    self.fh.close()
                    self.fh = None
                    raise TimeoutError(f"could not lock {self.path.name} within {self.timeout:.0f} s")
                time.sleep(delay)
                delay = min(delay * 2, 0.2)

    def release(self):
        if not self.fh:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        finally:
            self.fh.close()
            self.fh = None


class Store:
    def __init__(self, url: str | None = None):
        self.url = url or DB_URL
        self._held = threading.local()           # re-entrant case locks: {case_id: depth} per thread
        self._thread_locks: dict[str, threading.Lock] = {}
        self._tl_guard = threading.Lock()
        self._lock = threading.Lock()            # kept for callers that used it; the chain no longer depends on it
        self.engine: Engine = self._make_engine()
        try:
            self._prepare()
        except StoreUpgradeError:
            if not self._sqlite_file():
                raise
            self._retire_sqlite_file()           # an old dev database that cannot be upgraded: keep it aside, start clean
            self.engine = self._make_engine()
            self._prepare()
        OBJECTS.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ engine and schema
    def _sqlite_file(self) -> Path | None:
        if not self.url.startswith("sqlite:///"):
            return None
        p = self.url.removeprefix("sqlite:///")
        return Path(p) if p and p != ":memory:" else None

    def _make_engine(self) -> Engine:
        f = self._sqlite_file()
        if f:
            f.parent.mkdir(parents=True, exist_ok=True)
        if self.url.startswith("sqlite"):
            eng = create_engine(self.url, future=True, connect_args={"timeout": 60, "check_same_thread": False})

            @event.listens_for(eng, "connect")
            def _pragma(dbapi_conn, _):
                dbapi_conn.isolation_level = None        # SQLAlchemy emits BEGIN itself (see _begin)
                c = dbapi_conn.cursor()
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA foreign_keys=ON")
                c.execute("PRAGMA busy_timeout=60000")
                c.close()

            @event.listens_for(eng, "begin")
            def _begin(conn):
                # BEGIN IMMEDIATE takes SQLite's write lock up front: used where a read decides the next write
                conn.exec_driver_sql("BEGIN IMMEDIATE" if conn.get_execution_options().get("sqlite_immediate") else "BEGIN")
            return eng
        return create_engine(self.url, future=True, pool_pre_ping=True)

    def _retire_sqlite_file(self):
        self.engine.dispose()
        f = self._sqlite_file()
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(f) + suffix)
            for attempt in range(20):                # Windows: a just-closed handle can linger for a moment
                if not p.exists():
                    break
                try:
                    p.rename(Path(f"{f}{suffix}.legacy-{stamp}"))
                    break
                except PermissionError:
                    if attempt == 19:
                        raise StoreUpgradeError(f"{f} needs to be recreated, but another process has it open; stop it and retry") from None
                    gc.collect()
                    time.sleep(0.1)

    def _prepare(self):
        f = self._sqlite_file()
        if not f:
            return self._prepare_locked()
        lock = _FileLock(f.parent / f"{f.name}.locks" / "schema.lock", 120)   # processes start together
        lock.acquire()
        try:
            self._prepare_locked()
        finally:
            lock.release()

    def _prepare_locked(self):
        insp = inspect(self.engine)
        existing = set(insp.get_table_names())
        md.create_all(self.engine)
        if existing:
            self._upgrade(existing)
        self._install_append_only()

    def _upgrade(self, existing: set[str]):
        """Bring a database created by an earlier build up to this schema (there are no migrations yet)."""
        insp = inspect(self.engine)
        with self.engine.begin() as c:
            for table, col, typ in _ADDED_COLUMNS:
                if table in existing and col not in {x["name"] for x in insp.get_columns(table)}:
                    c.execute(text(f'ALTER TABLE {table} ADD COLUMN "{col}" {typ}'))
        # backfill version summaries before versions become append-only
        with self.engine.begin() as c:
            if self.engine.dialect.name == "postgresql":
                c.execute(text("DROP TRIGGER IF EXISTS versions_append_only ON versions"))
            else:
                c.execute(text("DROP TRIGGER IF EXISTS versions_no_update"))
            rows = c.execute(select(versions.c.id, versions.c.snapshot).where(versions.c.summary.is_(None))).all()
            for vid, snap in rows:
                snap = snap or {}
                c.execute(versions.update().where(versions.c.id == vid).values(summary=snap.get("summary") or {}, gate=snap.get("gate") or {}))
        for name, table, cols in _UNIQUE_INDEXES:
            want = [x.strip() for x in cols.split(",")]
            have = [u["column_names"] for u in insp.get_unique_constraints(table)] + \
                   [i["column_names"] for i in insp.get_indexes(table) if i.get("unique")]
            if want in have:
                continue
            try:
                with self.engine.begin() as c:
                    c.execute(text(f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON {table} ({cols})"))
            except Exception as e:
                raise StoreUpgradeError(f"cannot add {name}: the existing {table} rows have duplicates "
                                        f"(written by an earlier multi-worker build). {e}") from None

    def _install_append_only(self):
        with self.engine.begin() as c:
            if self.engine.dialect.name == "sqlite":
                for t in APPEND_ONLY:
                    for op in ("UPDATE", "DELETE"):
                        c.execute(text(f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} "
                                       f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END;"))
            elif self.engine.dialect.name == "postgresql":
                c.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": CHAIN_LOCK_KEY + 1})   # replicas start together
                c.execute(text("CREATE OR REPLACE FUNCTION ipolens_append_only() RETURNS trigger AS $$ "
                               "BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END; $$ LANGUAGE plpgsql;"))
                for t in APPEND_ONLY:
                    c.execute(text(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}"))
                    c.execute(text(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                                   f"FOR EACH ROW EXECUTE FUNCTION ipolens_append_only()"))

    @contextlib.contextmanager
    def _write_tx(self):
        """A transaction that holds the chain's write serialisation from its first statement."""
        with self.engine.connect() as conn:
            if self.engine.dialect.name == "sqlite":
                conn.execution_options(sqlite_immediate=True)
            with conn.begin():
                if self.engine.dialect.name == "postgresql":
                    conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": CHAIN_LOCK_KEY})
                yield conn

    # ------------------------------------------------------------------ objects
    def put_object(self, data: bytes, suffix: str = ".pdf") -> tuple[str, Path]:
        h = hashlib.sha256(data).hexdigest()
        p = OBJECTS / f"{h}{suffix}"
        if not p.exists():
            p.write_bytes(data)
        return h, p

    # ------------------------------------------------------------------ case lock (cross-process)
    @contextlib.contextmanager
    def case_lock(self, case_id: str, timeout: float | None = None):
        """Serialise work on one case across threads, processes and replicas. Re-entrant within a thread."""
        held = getattr(self._held, "d", None)
        if held is None:
            held = self._held.d = {}
        if held.get(case_id):
            held[case_id] += 1
            try:
                yield
            finally:
                held[case_id] -= 1
            return
        timeout = CASE_LOCK_TIMEOUT if timeout is None else timeout
        with self._tl_guard:
            tl = self._thread_locks.setdefault(case_id, threading.Lock())
        if not tl.acquire(timeout=timeout):
            raise TimeoutError(f"case {case_id} is busy")
        try:
            if self.engine.dialect.name == "postgresql":
                with self.engine.connect() as conn:
                    deadline = time.monotonic() + timeout
                    while not conn.execute(text("SELECT pg_try_advisory_lock(:ns, :k)"), {"ns": CASE_LOCK_NS, "k": _case_key(case_id)}).scalar():
                        if time.monotonic() > deadline:
                            raise TimeoutError(f"case {case_id} is busy")
                        time.sleep(0.05)
                    conn.commit()
                    held[case_id] = 1
                    try:
                        yield
                    finally:
                        held.pop(case_id, None)
                        conn.execute(text("SELECT pg_advisory_unlock(:ns, :k)"), {"ns": CASE_LOCK_NS, "k": _case_key(case_id)})
                        conn.commit()
            else:
                f = self._sqlite_file()
                lock = None
                if f:
                    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in case_id)[:80]
                    lock = _FileLock(f.parent / f"{f.name}.locks" / f"{safe}-{_case_key(case_id):08x}.lock", timeout)
                    lock.acquire()
                held[case_id] = 1
                try:
                    yield
                finally:
                    held.pop(case_id, None)
                    if lock:
                        lock.release()
        finally:
            tl.release()

    # ------------------------------------------------------------------ audit
    @staticmethod
    def _event_hash(prev: str, ev: dict, key: bytes | None = None) -> str:
        fields = ("case_id", "ts", "actor", "role", "action", "target", "before", "after", "reason", "version")
        body = {k: ev.get(k) for k in fields}
        if ev.get("meta") not in (None, ""):
            body["meta"] = ev["meta"]                 # canonical JSON text; absent on older events, so they still verify
        msg = (prev + dumps(body)).encode()
        if key:
            return hmac.new(key, msg, hashlib.sha256).hexdigest()
        return hashlib.sha256(msg).hexdigest()

    def audit(self, case_id: str, actor: str, role: str, action: str, target: str = "", before="", after="",
              reason: str = "", version: int | None = None, meta: dict | None = None) -> dict:
        key = _audit_key()
        ev = {"case_id": case_id, "ts": _now(), "actor": actor, "role": role, "action": action, "target": str(target or ""),
              "before": "" if before is None else (before if isinstance(before, str) else dumps(before)),
              "after": "" if after is None else (after if isinstance(after, str) else dumps(after)),
              "reason": reason or "", "version": version, "meta": dumps(meta) if meta else None,
              "alg": "hmac" if key else "sha256"}
        with self._write_tx() as c:
            last = c.execute(select(audit_events.c.hash).order_by(audit_events.c.seq.desc()).limit(1)).scalar()
            prev = last or GENESIS
            ev["prev_hash"] = prev
            ev["hash"] = self._event_hash(prev, ev, key)
            c.execute(insert(audit_events).values(**ev))
        out = dict(ev)
        out["meta"] = meta or None
        return out

    def audit_events(self, case_id: str | None = None) -> list[dict]:
        """Events in chain order. `meta` is returned parsed (a dict or None)."""
        q = select(audit_events).order_by(audit_events.c.seq)
        if case_id:
            q = q.where(audit_events.c.case_id == case_id)
        with self.engine.connect() as c:
            out = []
            for r in c.execute(q):
                d = dict(r._mapping)
                d["meta"] = json.loads(d["meta"]) if d.get("meta") else None
                out.append(d)
            return out

    def verify_chain(self) -> dict:
        """Walk the whole chain, then check every stored version against its own hash and its audit event."""
        key = _audit_key()
        prev, n, broken, problems = GENESIS, 0, None, []
        seen_hmac = False
        gen: dict[tuple, str] = {}
        with self.engine.connect() as c:
            for r in c.execute(select(audit_events).order_by(audit_events.c.seq)):
                ev = dict(r._mapping)
                n += 1
                alg = ev.get("alg") or "sha256"
                if alg == "hmac":
                    seen_hmac = True
                    if not key:
                        problems.append({"seq": ev["seq"], "problem": "HMAC event, but IPOLENS_AUDIT_KEY is not set: cannot verify"})
                        broken = broken or ev["seq"]
                        prev = ev["hash"]
                        continue
                elif seen_hmac:
                    problems.append({"seq": ev["seq"], "problem": "plain SHA-256 event after the chain switched to HMAC (downgrade)"})
                    broken = broken or ev["seq"]
                expect = self._event_hash(prev, ev, key if alg == "hmac" else None)
                if ev["prev_hash"] != prev or expect != ev["hash"]:
                    problems.append({"seq": ev["seq"], "problem": "hash chain broken: an event was altered or removed"})
                    broken = broken or ev["seq"]
                if ev["action"] == "version_generated" and ev.get("version") is not None:
                    try:
                        gen[(ev["case_id"], int(ev["version"]))] = (json.loads(ev["after"] or "{}") or {}).get("sha256")
                    except (ValueError, AttributeError):
                        gen[(ev["case_id"], int(ev["version"]))] = None
                prev = ev["hash"]
            vcount = 0
            q = select(versions.c.case_id, versions.c.version, versions.c.snapshot, versions.c.snapshot_sha256).order_by(versions.c.id)
            for case_id, ver, snap, stored in c.execution_options(yield_per=20).execute(q):
                vcount += 1
                where = f"{case_id} v{ver}"
                if snapshot_hash(snap or {}) != stored:
                    problems.append({"version": where, "problem": "snapshot does not match its stored sha256"})
                if (case_id, ver) not in gen:
                    problems.append({"version": where, "problem": "no version_generated audit event"})
                elif gen.pop((case_id, ver)) != stored:
                    problems.append({"version": where, "problem": "stored sha256 differs from the audited sha256"})
            for (case_id, ver) in gen:
                problems.append({"version": f"{case_id} v{ver}", "problem": "audited version is missing from the versions table"})
        mode = "hmac" if key else "sha256"
        out = {"ok": not problems, "events": n, "head": prev, "mode": mode, "versions_checked": vcount, "problems": problems[:50]}
        if broken:
            out.update(broken_at_seq=broken, detail=next(p["problem"] for p in problems if p.get("seq") == broken))
        elif problems:
            out["detail"] = problems[0]["problem"]
        return out

    # ------------------------------------------------------------------ generic helpers
    def insert(self, table: Table, **values) -> int:
        if table is versions and isinstance(values.get("snapshot"), dict):
            values.setdefault("summary", values["snapshot"].get("summary") or {})
            values.setdefault("gate", values["snapshot"].get("gate") or {})
        with self.engine.begin() as c:
            r = c.execute(insert(table).values(**values))
            return r.inserted_primary_key[0] if r.inserted_primary_key else None

    @staticmethod
    def _where(q, table: Table, where: dict):
        for k, v in where.items():
            q = q.where(table.c[k] == v)
        return q

    def rows(self, table: Table, order=None, **where) -> list[dict]:
        q = self._where(select(table), table, where)
        if order is not None:
            q = q.order_by(order)
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(q)]

    def latest(self, table: Table, order_col=None, **where) -> dict | None:
        """The last row by `order_col` (default: primary key), fetched with ORDER BY … DESC LIMIT 1."""
        if order_col is None:
            order_col = list(table.primary_key.columns)[0]
        elif isinstance(order_col, str):
            order_col = table.c[order_col]
        q = self._where(select(table), table, where).order_by(order_col.desc()).limit(1)
        with self.engine.connect() as c:
            r = c.execute(q).first()
            return dict(r._mapping) if r else None

    def one(self, table: Table, order=None, **where) -> dict | None:
        """Same contract as before (the last matching row by `order`, else the last inserted), without loading every row."""
        return self.latest(table, order, **where)

    def version_meta(self, case_id: str) -> list[dict]:
        """Version rows in order, without the snapshot blob; `summary` and `gate` are small copies."""
        q = select(*VERSION_META_COLS).where(versions.c.case_id == case_id).order_by(versions.c.version)
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(q)]

    def update_job(self, job_id: str, **values):
        with self.engine.begin() as c:
            c.execute(jobs.update().where(jobs.c.id == job_id).values(**values))

    def reap_stale_jobs(self, max_age_s: int = 900) -> int:
        """Jobs left queued or running by a process that died: mark them as errors so nobody waits forever."""
        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=max_age_s)
        n = 0
        with self.engine.begin() as c:
            for jid, created in c.execute(select(jobs.c.id, jobs.c.created_at).where(jobs.c.status.in_(("queued", "running")))).all():
                try:
                    t = dt.datetime.fromisoformat(created)
                    t = t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
                except (TypeError, ValueError):
                    t = None
                if t is None or t <= cutoff:
                    c.execute(jobs.update().where(jobs.c.id == jid).values(status="error", message="interrupted (server restarted)",
                                                                           finished_at=_now()))
                    n += 1
        return n


def _main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "verify"
    st = Store()
    if cmd == "verify":
        res = st.verify_chain()
        print(json.dumps(res, indent=1, default=str))
        return 0 if res["ok"] else 1
    if cmd == "reap":
        print(json.dumps({"reaped": st.reap_stale_jobs(int(argv[1]) if len(argv) > 1 else 900)}))
        return 0
    print("usage: python -m ipolens.store.db [verify | reap [max_age_s]]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
