"""SQLite persistence for manuscripts, charts, proofs and sign-off freezes."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager

MAX_CHARTS = 4
MAX_SERIES = 10
MIN_POINTS = 2
MAX_POINTS = 40

SCHEMA = """
CREATE TABLE IF NOT EXISTS manuscript (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    n_points    INTEGER NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS series (
    id             INTEGER PRIMARY KEY,
    manuscript_id  INTEGER NOT NULL REFERENCES manuscript(id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    UNIQUE(manuscript_id, name)
);

CREATE TABLE IF NOT EXISTS chart (
    id             INTEGER PRIMARY KEY,
    manuscript_id  INTEGER NOT NULL REFERENCES manuscript(id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at     TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(manuscript_id, name)
);

CREATE TABLE IF NOT EXISTS chart_series (
    chart_id   INTEGER NOT NULL REFERENCES chart(id) ON DELETE CASCADE,
    series_id  INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    y_values   TEXT NOT NULL,
    PRIMARY KEY (chart_id, series_id)
);

CREATE TABLE IF NOT EXISTS proof (
    id             INTEGER PRIMARY KEY,
    manuscript_id  INTEGER NOT NULL REFERENCES manuscript(id) ON DELETE CASCADE,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    is_current     INTEGER NOT NULL DEFAULT 0,
    payload        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proof_conflict (
    id             INTEGER PRIMARY KEY,
    manuscript_id  INTEGER NOT NULL REFERENCES manuscript(id) ON DELETE CASCADE,
    created_at     TEXT NOT NULL DEFAULT (datetime('now')),
    is_active      INTEGER NOT NULL DEFAULT 1,
    payload        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chart_freeze (
    chart_id    INTEGER NOT NULL REFERENCES chart(id) ON DELETE CASCADE,
    series_id   INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE,
    proof_id    INTEGER NOT NULL REFERENCES proof(id),
    extracted   INTEGER NOT NULL,
    style       TEXT,
    signed_at   TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (chart_id, series_id)
);
"""

# Idempotent startup migrations, applied in order and tracked by
# PRAGMA user_version. Each statement must be safe to run on old volumes.
MIGRATIONS = [
    # v1: the old approve route froze EVERY series of the manuscript-wide
    # proof, even series absent from the signed chart. Those over-broad locks
    # could make later re-proofs falsely report "no solution". Signed charts
    # are immutable, so a freeze row without a matching chart_series row is
    # always a legacy mis-lock and can be safely dropped.
    """DELETE FROM chart_freeze
       WHERE NOT EXISTS (
           SELECT 1 FROM chart_series cs
           WHERE cs.chart_id = chart_freeze.chart_id
             AND cs.series_id = chart_freeze.series_id
       )""",
]


_DEFAULT_PATH = None


def set_default_path(path):
    """Override the database path process-wide (used by the app factory)."""
    global _DEFAULT_PATH
    _DEFAULT_PATH = path


def db_path():
    if _DEFAULT_PATH:
        return _DEFAULT_PATH
    return os.environ.get(
        "PROOF_DB", os.path.join(os.getcwd(), "data", "proofs.db")
    )


def init_db(path=None):
    path = path or db_path()
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with sqlite3.connect(path) as conn:
        # An existing zero-byte file is not a valid SQLite database; create
        # the schema from scratch instead of failing on "no such table".
        already = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='manuscript'"
        ).fetchone()
        if not already:
            conn.executescript(SCHEMA)
        _apply_migrations(conn)
        conn.commit()


def _apply_migrations(conn):
    """Run pending idempotent migrations tracked by PRAGMA user_version."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for index, statement in enumerate(MIGRATIONS, start=1):
        if index <= version:
            continue
        conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {index}")


@contextmanager
def get_conn(path=None):
    path = path or db_path()
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------- queries ----------

def get_manuscript(conn, manuscript_id):
    return conn.execute(
        "SELECT * FROM manuscript WHERE id = ?", (manuscript_id,)
    ).fetchone()


def list_manuscripts(conn):
    return conn.execute(
        "SELECT * FROM manuscript ORDER BY id"
    ).fetchall()


def list_series(conn, manuscript_id):
    return conn.execute(
        "SELECT * FROM series WHERE manuscript_id = ? ORDER BY id",
        (manuscript_id,),
    ).fetchall()


def list_charts(conn, manuscript_id):
    return conn.execute(
        "SELECT * FROM chart WHERE manuscript_id = ? ORDER BY id",
        (manuscript_id,),
    ).fetchall()


def get_chart(conn, chart_id):
    return conn.execute(
        "SELECT * FROM chart WHERE id = ?", (chart_id,)
    ).fetchone()


def chart_rows(conn, chart_id):
    return conn.execute(
        """SELECT cs.series_id, s.name AS series_name, cs.y_values
           FROM chart_series cs JOIN series s ON s.id = cs.series_id
           WHERE cs.chart_id = ? ORDER BY cs.series_id""",
        (chart_id,),
    ).fetchall()


def chart_values(conn, chart_id):
    """{series_id: [int y]} for one chart."""
    return {
        row["series_id"]: json.loads(row["y_values"])
        for row in chart_rows(conn, chart_id)
    }


def manuscript_chart_values(conn, manuscript_id):
    """{chart_id: {series_id: [int y]}} for the whole manuscript."""
    out = {}
    for chart in list_charts(conn, manuscript_id):
        out[chart["id"]] = chart_values(conn, chart["id"])
    return out


def current_proof(conn, manuscript_id):
    row = conn.execute(
        "SELECT * FROM proof WHERE manuscript_id = ? AND is_current = 1",
        (manuscript_id,),
    ).fetchone()
    if row is None:
        return None
    payload = json.loads(row["payload"])
    payload["id"] = row["id"]
    payload["created_at"] = row["created_at"]
    return payload


def freeze_map(conn, manuscript_id):
    """series_id -> {"extracted": bool, "style": name|None, "charts": [ids]}

    A series may be frozen via several approved charts; by construction the
    current proof kept them consistent, and we merge defensively.
    """
    rows = conn.execute(
        """SELECT cf.series_id, cf.extracted, cf.style, cf.chart_id
           FROM chart_freeze cf
           JOIN chart c ON c.id = cf.chart_id
           WHERE c.manuscript_id = ?
           ORDER BY cf.series_id, cf.chart_id""",
        (manuscript_id,),
    ).fetchall()
    frozen = {}
    for row in rows:
        sid = row["series_id"]
        entry = frozen.setdefault(
            sid, {"extracted": bool(row["extracted"]),
                  "style": row["style"], "charts": []}
        )
        entry["charts"].append(row["chart_id"])
        if entry["style"] is None and row["style"] is not None:
            entry["style"] = row["style"]
    return frozen


def approved_chart_ids(conn, manuscript_id):
    return [
        row["chart_id"]
        for row in conn.execute(
            """SELECT DISTINCT cf.chart_id FROM chart_freeze cf
               JOIN chart c ON c.id = cf.chart_id
               WHERE c.manuscript_id = ?""",
            (manuscript_id,),
        ).fetchall()
    ]


def is_chart_approved(conn, chart_id):
    return conn.execute(
        "SELECT 1 FROM chart_freeze WHERE chart_id = ? LIMIT 1", (chart_id,)
    ).fetchone() is not None


def latest_conflict(conn, manuscript_id):
    row = conn.execute(
        """SELECT * FROM proof_conflict WHERE manuscript_id = ?
           AND is_active = 1 ORDER BY id DESC LIMIT 1""",
        (manuscript_id,),
    ).fetchone()
    if row is None:
        return None
    payload = json.loads(row["payload"])
    payload["created_at"] = row["created_at"]
    return payload


def save_proof(conn, manuscript_id, payload):
    # A new successful proof supersedes any previously reported conflict.
    conn.execute(
        "UPDATE proof_conflict SET is_active = 0 WHERE manuscript_id = ?",
        (manuscript_id,),
    )
    conn.execute(
        "UPDATE proof SET is_current = 0 WHERE manuscript_id = ?",
        (manuscript_id,),
    )
    cur = conn.execute(
        "INSERT INTO proof (manuscript_id, is_current, payload) VALUES (?, 1, ?)",
        (manuscript_id, json.dumps(payload, ensure_ascii=False)),
    )
    return cur.lastrowid


def save_conflict(conn, manuscript_id, payload):
    conn.execute(
        "INSERT INTO proof_conflict (manuscript_id, payload) VALUES (?, ?)",
        (manuscript_id, json.dumps(payload, ensure_ascii=False)),
    )


def write_freeze(conn, chart_id, proof_id, styles, extracted):
    conn.execute("DELETE FROM chart_freeze WHERE chart_id = ?", (chart_id,))
    for sid, style in styles.items():
        conn.execute(
            """INSERT INTO chart_freeze
               (chart_id, series_id, proof_id, extracted, style)
               VALUES (?, ?, ?, ?, ?)""",
            (chart_id, sid, proof_id, 1 if sid in extracted else 0, style),
        )
