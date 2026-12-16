"""Evidence store (SQLAlchemy Core: SQLite for a laptop, PostgreSQL in the bank).

Append-only by construction:
  * `audit_events` and `decisions` reject UPDATE and DELETE at the database level (triggers),
    so even a privileged application bug cannot rewrite history.
  * every audit event carries sha256(prev_hash + event): a hash chain. Altering or deleting any
    row breaks verification from that row on (`verify_chain`).
  * documents are stored content-addressed (sha256 file name), so a stored file cannot change
    without its identity changing.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import threading
from pathlib import Path

from sqlalchemy import (JSON, Column, Integer, MetaData, String, Table, Text, create_engine, event, insert, select, text)
from sqlalchemy.engine import Engine

from ..core.config import ROOT, dumps

DB_URL = os.environ.get("IPOLENS_DB_URL", f"sqlite:///{(ROOT / 'var' / 'ipolens.db').as_posix()}")
OBJECTS = Path(os.environ.get("IPOLENS_OBJECT_DIR", ROOT / "var" / "objects"))
GENESIS = "0" * 64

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
                 Column("created_by", String(80)), Column("trigger", Text))
comments = Table("comments", md,
                 Column("id", Integer, primary_key=True, autoincrement=True), Column("case_id", String(80), index=True),
                 Column("target", String(120)), Column("text", Text), Column("actor", String(80)), Column("role", String(30)), Column("at", String(40)))
audit_events = Table("audit_events", md,
                     Column("seq", Integer, primary_key=True, autoincrement=True), Column("case_id", String(80), index=True),
                     Column("ts", String(40)), Column("actor", String(80)), Column("role", String(30)), Column("action", String(60)),
                     Column("target", Text), Column("before", Text), Column("after", Text), Column("reason", Text),
                     Column("version", Integer), Column("prev_hash", String(64)), Column("hash", String(64)))
jobs = Table("jobs", md,
             Column("id", String(40), primary_key=True), Column("case_id", String(80)), Column("kind", String(40)),
             Column("status", String(20)), Column("progress", Integer), Column("message", Text), Column("created_at", String(40)),
             Column("finished_at", String(40)), Column("created_by", String(80)))

APPEND_ONLY = ("audit_events", "decisions")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, url: str | None = None):
        self.url = url or DB_URL
        if self.url.startswith("sqlite:///"):
            Path(self.url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        self.engine: Engine = create_engine(self.url, future=True, pool_pre_ping=True)
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def _pragma(dbapi_conn, _):
                c = dbapi_conn.cursor()
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA foreign_keys=ON")
                c.close()
        md.create_all(self.engine)
        self._install_append_only()
        self._lock = threading.Lock()
        OBJECTS.mkdir(parents=True, exist_ok=True)

    def _install_append_only(self):
        with self.engine.begin() as c:
            if self.engine.dialect.name == "sqlite":
                for t in APPEND_ONLY:
                    for op in ("UPDATE", "DELETE"):
                        c.execute(text(f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} "
                                       f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END;"))
            elif self.engine.dialect.name == "postgresql":
                c.execute(text("CREATE OR REPLACE FUNCTION ipolens_append_only() RETURNS trigger AS $$ "
                               "BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END; $$ LANGUAGE plpgsql;"))
                for t in APPEND_ONLY:
                    c.execute(text(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}"))
                    c.execute(text(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                                   f"FOR EACH ROW EXECUTE FUNCTION ipolens_append_only()"))

    # ------------------------------------------------------------------ objects
    def put_object(self, data: bytes, suffix: str = ".pdf") -> tuple[str, Path]:
        h = hashlib.sha256(data).hexdigest()
        p = OBJECTS / f"{h}{suffix}"
        if not p.exists():
            p.write_bytes(data)
        return h, p

    # ------------------------------------------------------------------ audit
    @staticmethod
    def _event_hash(prev: str, ev: dict) -> str:
        body = dumps({k: ev.get(k) for k in ("case_id", "ts", "actor", "role", "action", "target", "before", "after", "reason", "version")})
        return hashlib.sha256((prev + body).encode()).hexdigest()

    def audit(self, case_id: str, actor: str, role: str, action: str, target: str = "", before="", after="",
              reason: str = "", version: int | None = None) -> dict:
        ev = {"case_id": case_id, "ts": _now(), "actor": actor, "role": role, "action": action, "target": str(target or ""),
              "before": "" if before is None else (before if isinstance(before, str) else dumps(before)),
              "after": "" if after is None else (after if isinstance(after, str) else dumps(after)),
              "reason": reason or "", "version": version}
        with self._lock, self.engine.begin() as c:
            last = c.execute(select(audit_events.c.hash).order_by(audit_events.c.seq.desc()).limit(1)).scalar()
            prev = last or GENESIS
            ev["prev_hash"] = prev
            ev["hash"] = self._event_hash(prev, ev)
            c.execute(insert(audit_events).values(**ev))
        return ev

    def audit_events(self, case_id: str | None = None) -> list[dict]:
        q = select(audit_events).order_by(audit_events.c.seq)
        if case_id:
            q = q.where(audit_events.c.case_id == case_id)
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(q)]

    def verify_chain(self) -> dict:
        prev = GENESIS
        n = 0
        for ev in self.audit_events():
            n += 1
            if ev["prev_hash"] != prev or self._event_hash(prev, ev) != ev["hash"]:
                return {"ok": False, "events": n, "broken_at_seq": ev["seq"], "detail": "hash chain broken: an event was altered or removed"}
            prev = ev["hash"]
        return {"ok": True, "events": n, "head": prev}

    # ------------------------------------------------------------------ generic helpers
    def insert(self, table: Table, **values) -> int:
        with self.engine.begin() as c:
            r = c.execute(insert(table).values(**values))
            return r.inserted_primary_key[0] if r.inserted_primary_key else None

    def rows(self, table: Table, order=None, **where) -> list[dict]:
        q = select(table)
        for k, v in where.items():
            q = q.where(table.c[k] == v)
        if order is not None:
            q = q.order_by(order)
        with self.engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(q)]

    def one(self, table: Table, order=None, **where) -> dict | None:
        r = self.rows(table, order=order, **where)
        return r[-1] if r else None

    def update_job(self, job_id: str, **values):
        with self.engine.begin() as c:
            c.execute(jobs.update().where(jobs.c.id == job_id).values(**values))
