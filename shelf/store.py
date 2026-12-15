import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .engine import replay
from .triage import ACTIONS

STATES = ("Open", "Investigating", "Resolved", "Dismissed")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def packed(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


@contextmanager
def db(write=False):
    path = Path(os.getenv("SHELF_DB", "data/desk.sqlite"))
    path.parent.mkdir(exist_ok=True, parents=True)
    con = sqlite3.connect(path, timeout=8)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con
        con.commit()
    finally:
        con.close()


def initialize():
    with db(True) as c:
        c.executescript("""
  CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY,title TEXT NOT NULL,added TEXT NOT NULL,price_hash TEXT NOT NULL,receipt_hash TEXT NOT NULL,UNIQUE(price_hash,receipt_hash));
  CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY,batch INT NOT NULL REFERENCES batches(id),event TEXT UNIQUE NOT NULL,body TEXT NOT NULL,state TEXT NOT NULL,version INT NOT NULL DEFAULT 1);
  CREATE INDEX IF NOT EXISTS in_batch ON cases(batch,state);
  CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY,case_id INT NOT NULL REFERENCES cases(id),version INT NOT NULL,body TEXT NOT NULL,fingerprint TEXT NOT NULL,UNIQUE(case_id,version));
  CREATE TRIGGER IF NOT EXISTS locklog BEFORE UPDATE ON log BEGIN SELECT RAISE(ABORT,'Immutable event'); END;
  CREATE TRIGGER IF NOT EXISTS keep_log BEFORE DELETE ON log BEGIN SELECT RAISE(ABORT,'Immutable event'); END;
  CREATE TRIGGER IF NOT EXISTS lockfacts BEFORE UPDATE OF body,event,batch ON cases BEGIN SELECT RAISE(ABORT,'Immutable facts'); END;
  """)


def ingest(title, prices, receipts):
    title = title.strip()
    if not 1 <= len(title) <= 80:
        raise ValueError("Choose a batch title (1–80 characters).")
    rows = replay(prices, receipts)
    hashes = (digest(prices), digest(receipts))
    with db(True) as c:
        seen = c.execute(
            "SELECT id FROM batches WHERE price_hash=? AND receipt_hash=?", hashes
        ).fetchone()
        if seen:
            return seen["id"], False
        batch = c.execute(
            "INSERT INTO batches(title,added,price_hash,receipt_hash) VALUES (?,?,?,?)",
            (title, now(), *hashes),
        ).lastrowid
        try:
            c.executemany(
                "INSERT INTO cases(batch,event,body,state) VALUES (?,?,?,?)",
                [
                    (
                        batch,
                        row["event_id"],
                        packed(row),
                        "Clear" if row["outcome"] == "Matched" else "Open",
                    )
                    for row in rows
                ],
            )
        except sqlite3.IntegrityError as e:
            raise ValueError("Receipt ID already imported. No changes saved.") from e
        return batch, True


def batches():
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM batches ORDER BY id DESC")]


def queue(batch):
    with db() as c:
        return [
            dict(r)
            for r in c.execute(
                """SELECT id,event,state,version,json_extract(body,'$.store') store,json_extract(body,'$.sku') sku,json_extract(body,'$.product') product,
  json_extract(body,'$.outcome') outcome,json_extract(body,'$.ai.label') label,json_extract(body,'$.delta') delta
  FROM cases WHERE batch=? ORDER BY CASE WHEN state IN ('Open','Investigating') THEN 0 ELSE 1 END,abs(json_extract(body,'$.delta')) DESC,id""",
                (batch,),
            )
        ]


def trail(c, row):
    result = []
    prev = digest(row["body"].encode())
    for i, event in enumerate(
        c.execute("SELECT * FROM log WHERE case_id=? ORDER BY version", (row["id"],)), 2
    ):
        prev = digest((prev + event["body"]).encode())
        if event["fingerprint"] != prev or event["version"] != i:
            raise RuntimeError("Activity integrity failure.")
        result.append(dict(json.loads(event["body"]), hash=prev))
    if (
        len(result) + 1 != row["version"]
        or result
        and result[-1]["state"] != row["state"]
    ):
        raise RuntimeError("Revision mismatch.")
    return result


def case(identifier):
    with db() as c:
        row = c.execute("SELECT * FROM cases WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise LookupError("Unknown exception.")
        return dict(
            json.loads(row["body"]),
            id=identifier,
            batch=row["batch"],
            state=row["state"],
            version=row["version"],
            history=trail(c, row),
        )


class Conflict(ValueError):
    pass


def decide(identifier, version, state, reason, label):
    reason = reason.strip()
    if state not in STATES or label not in ACTIONS or not 8 <= len(reason) <= 500:
        raise ValueError(
            "Choose a valid decision and add 8–500 characters of evidence."
        )
    with db(True) as c:
        row = c.execute("SELECT * FROM cases WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise LookupError("Unknown exception.")
        if row["version"] != version:
            raise Conflict("Another review was saved. Reload before retrying.")
        old = row["state"]
        if (
            old == "Clear"
            or old in ("Resolved", "Dismissed")
            and state != "Open"
            or state == "Open"
            and old == "Open"
        ):
            raise ValueError("Invalid review transition. Reopen a closed case first.")
        history = trail(c, row)
        prev = history[-1]["hash"] if history else digest(row["body"].encode())
        entry = packed(
            dict(
                actor="Reviewer",
                state=state,
                reason=reason,
                label=label,
                when=now(),
                revision=version + 1,
                case_id=identifier,
            )
        )
        c.execute(
            "INSERT INTO log(case_id,version,body,fingerprint) VALUES (?,?,?,?)",
            (identifier, version + 1, entry, digest((prev + entry).encode())),
        )
        c.execute(
            "UPDATE cases SET version=version+1,state=? WHERE id=?", (state, identifier)
        )
        return row["batch"]


def seed():
    src = Path("samples")
    return ingest(
        "Toronto • Week 48",
        (src / "prices.csv").read_bytes(),
        (src / "receipts.csv").read_bytes(),
    )


if __name__ == "__main__":
    initialize()
    print("Sample batch", seed())
