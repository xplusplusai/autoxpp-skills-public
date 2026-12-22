#!/usr/bin/env python3
"""
sql.py — Reusable read-only SQL CLI for the autoxpp skill system.

=============================================================================
TOP RULES (read before invoking)

  1. READ-ONLY. The JIT DB role is Reader. This script additionally rejects
     any statement matching INSERT / UPDATE / DELETE / DROP / ALTER / CREATE
     / TRUNCATE / EXEC / MERGE before hitting the database. If a caller needs
     writes, use odata.py or the UI — never this script.

  2. TEST OR ANALYSIS ONLY. Use for test-case assertions, bug investigation,
     or schema exploration. Never on production. JIT credentials are
     dev/sandbox only.

  3. CACHE: ~/.autoxpp/ude-configs.json → udeConfigs[].sqlCache
     (user-level, per-machine, ~24h expiry). The connection string / user /
     password are NEVER printed to stdout or logs. Only server + database +
     expiry are reported.
=============================================================================

Companion to odata.py. Where odata.py handles CRUD via OData entities,
sql.py handles the gaps: internal tables without an OData entity,
aggregate / GROUP BY / COUNT / SUM queries, cross-table JOINs, and
schema exploration.

Design: skills invoke this script with CLI arguments. They NEVER write
a new SQL helper. JIT credentials live per-env in
    ~/.autoxpp/ude-configs.json → udeConfigs[].sqlCache
written by `/autoxpp-sql-jit`. This script reads the cache, checks
expiry, and runs the query via pyodbc.

Safety rails:
- Read-only: refuses INSERT / UPDATE / DELETE / DROP / ALTER / CREATE /
  TRUNCATE / EXEC / MERGE at the statement level (defense in depth; the
  JIT role is Reader anyway).
- Default TOP 1000: if the SELECT has no TOP or no WHERE, prepends
  TOP 1000 to prevent accidental full-table scans.
- No secrets to stdout: never prints the connection string, user, or
  password. Only server + database + expiry (informational fields).

Dependencies: Python stdlib + pyodbc. Falls back to pymssql if pyodbc
is missing. If neither is available, emits a clear install hint and
exits 1.

Usage:

  # Run an inline query
  python sql.py query \\
    --env <env-name> \\
    --sql "SELECT TOP 10 ItemId, Qty FROM InventTrans WHERE DataAreaId = '<DA>'"

  # Run from a .sql file
  python sql.py query \\
    --env <env-name> \\
    --file ./investigate.sql

  # Check credential status without running a query
  python sql.py status --env <env-name>

  # Table output (human-readable) instead of JSON
  python sql.py query --env <env-name> --sql "SELECT ..." --format table

Cache schema — see ~/.autoxpp/ude-configs.json → udeConfigs[].sqlCache:

  {
    "schemaVersion": 3,
    "udeConfigs": [{ "name": "<env-name>", "sqlCache": {
        "connectionString": "Server=<server>.database.windows.net;Database=<db>;User Id=<user>;Password=<pw>;Encrypt=True;TrustServerCertificate=False;",
        "server": "<server>.database.windows.net",
        "database": "<db-name>",
        "user": "<jit-user>",
        "expiresOn": "<ISO-8601>",
        "acquiredOn": "<ISO-8601>",
        "role": "Reader"
      }}]
  }
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

CACHE_PATH = Path(os.path.expanduser("~/.autoxpp/ude-configs.json"))

WRITE_STATEMENT_PATTERN = re.compile(
    r"^\s*(insert|update|delete|drop|alter|create|truncate|exec(ute)?|merge)\b",
    re.IGNORECASE | re.MULTILINE,
)
SELECT_WITHOUT_TOP_PATTERN = re.compile(
    r"^\s*select\b(?!\s+top\b)", re.IGNORECASE | re.MULTILINE,
)
WHERE_CLAUSE_PATTERN = re.compile(r"\bwhere\b", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Cache + expiry
# ---------------------------------------------------------------------------

def load_cache() -> dict[str, Any]:
    if not CACHE_PATH.exists():
        fail("cache-missing", f"No config at {CACHE_PATH}. Create ude-configs.json first.")
    with CACHE_PATH.open("r", encoding="utf-8") as f:
        cache = json.load(f)
    if cache.get("schemaVersion", 0) < 3:
        fail("cache-stale", f"{CACHE_PATH} schemaVersion {cache.get('schemaVersion')} < 3. Upgrade to merged schema.")
    return cache


def get_entry(env: str) -> dict[str, Any]:
    cache = load_cache()
    envs = cache.get("udeConfigs", [])
    for e in envs:
        if e.get("name") == env:
            entry = e.get("sqlCache")
            if not entry:
                fail("env-not-cached", f"Env '{env}' has no sqlCache in ude-configs.json. Run /autoxpp-sql-jit.")
            return entry
    available = sorted(e.get("name", "?") for e in envs)
    fail(
        "env-not-cached",
        f"No env '{env}' in ude-configs.json. Available: {available}.",
    )


def parse_expiry(entry: dict[str, Any]) -> dt.datetime | None:
    raw = entry.get("expiresOn")
    if not raw:
        return None
    try:
        # Support both naive and offset-bearing ISO strings.
        return dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def check_expiry(entry: dict[str, Any], *, margin_seconds: int = 300) -> tuple[bool, str]:
    """Return (ok, detail). ok=False if expired or within the margin."""
    exp = parse_expiry(entry)
    if not exp:
        return True, "expiresOn not set; skipping expiry check"
    now = dt.datetime.now(exp.tzinfo) if exp.tzinfo else dt.datetime.now()
    remaining = (exp - now).total_seconds()
    if remaining <= 0:
        return False, f"expired at {exp.isoformat()}"
    if remaining <= margin_seconds:
        return False, f"expires in {int(remaining)}s (<{margin_seconds}s margin)"
    return True, f"{int(remaining)}s remaining"


# ---------------------------------------------------------------------------
# Safety rails
# ---------------------------------------------------------------------------

def reject_write_statement(sql: str) -> None:
    match = WRITE_STATEMENT_PATTERN.search(sql)
    if match:
        fail(
            "write-blocked",
            f"sql.py refuses write statements. Found '{match.group(1).upper()}' in query. "
            "JIT role is Reader anyway; this is defense in depth.",
        )


def inject_top_safety(sql: str, top: int | None) -> str:
    """If the SELECT has no TOP and no WHERE, inject TOP <top> (default 1000)."""
    effective = top if top is not None else 1000
    if top is None:
        # Only auto-inject when there's no WHERE — if the user filtered, trust them.
        if WHERE_CLAUSE_PATTERN.search(sql):
            return sql
    # Inject TOP for the first SELECT that lacks it.
    new_sql, n = SELECT_WITHOUT_TOP_PATTERN.subn(
        f"SELECT TOP {effective}", sql, count=1,
    )
    return new_sql if n else sql


# ---------------------------------------------------------------------------
# Driver loading
# ---------------------------------------------------------------------------

def get_driver():
    try:
        import pyodbc  # noqa: F401
        return "pyodbc"
    except ImportError:
        pass
    try:
        import pymssql  # noqa: F401
        return "pymssql"
    except ImportError:
        pass
    fail(
        "driver-missing",
        "Neither pyodbc nor pymssql is installed. Run one of:\n"
        "  pip install pyodbc    (preferred; uses system ODBC Driver 17/18 for SQL Server)\n"
        "  pip install pymssql   (fallback; bundled TDS implementation)",
    )


def normalize_conn_str(conn_str: str) -> str:
    """Convert ADO.NET connection string keys to ODBC equivalents."""
    replacements = [
        (re.compile(r'\bUser Id\s*=', re.IGNORECASE), 'UID='),
        (re.compile(r'\bPassword\s*=', re.IGNORECASE), 'PWD='),
        (re.compile(r'\bEncrypt\s*=\s*True\b', re.IGNORECASE), 'Encrypt=yes'),
        (re.compile(r'\bEncrypt\s*=\s*False\b', re.IGNORECASE), 'Encrypt=no'),
        (re.compile(r'\bTrustServerCertificate\s*=\s*True\b', re.IGNORECASE), 'TrustServerCertificate=yes'),
        (re.compile(r'\bTrustServerCertificate\s*=\s*False\b', re.IGNORECASE), 'TrustServerCertificate=no'),
    ]
    for pattern, replacement in replacements:
        conn_str = pattern.sub(replacement, conn_str)
    return conn_str


def connect(entry: dict[str, Any]):
    driver = get_driver()
    conn_str = entry["connectionString"]
    if driver == "pyodbc":
        import pyodbc
        conn_str = normalize_conn_str(conn_str)
        if "driver=" not in conn_str.lower():
            for d in ("ODBC Driver 17 for SQL Server", "ODBC Driver 18 for SQL Server"):
                if d in pyodbc.drivers():
                    conn_str = f"Driver={{{d}}};{conn_str}"
                    break
        return pyodbc.connect(conn_str), driver
    import pymssql
    # pymssql wants individual params — parse the ODBC-style string.
    params = {}
    for part in conn_str.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        params[k.strip().lower()] = v.strip()
    return (
        pymssql.connect(
            server=params.get("server", "").replace("tcp:", ""),
            database=params.get("database", ""),
            user=params.get("user id", params.get("uid", "")),
            password=params.get("password", params.get("pwd", "")),
        ),
        driver,
    )


# ---------------------------------------------------------------------------
# Query execution + output
# ---------------------------------------------------------------------------

def run_query(entry: dict[str, Any], sql: str) -> dict[str, Any]:
    conn, driver = connect(entry)
    try:
        cursor = conn.cursor()
        cursor.execute(sql)
        if cursor.description is None:
            # Non-SELECT that slipped past the safety rail (shouldn't happen).
            return {"rowCount": 0, "columns": [], "rows": []}
        columns = [col[0] for col in cursor.description]
        raw_rows = cursor.fetchall()
        rows = [dict(zip(columns, map(serialize, row))) for row in raw_rows]
        return {"rowCount": len(rows), "columns": columns, "rows": rows, "driver": driver}
    finally:
        conn.close()


def serialize(value: Any) -> Any:
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    # Decimal, UUID, etc.
    try:
        json.dumps(value)
        return value
    except TypeError:
        return str(value)


# ---------------------------------------------------------------------------
# Output formatters
# ---------------------------------------------------------------------------

def emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, default=str))


def emit_table(payload: dict[str, Any]) -> None:
    cols = payload["columns"]
    rows = payload["rows"]
    if not rows:
        print("(no rows)")
        return
    widths = [max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in cols]
    header = " | ".join(c.ljust(w) for c, w in zip(cols, widths))
    sep = "-+-".join("-" * w for w in widths)
    print(header)
    print(sep)
    for r in rows:
        print(" | ".join(str(r.get(c, "")).ljust(w) for c, w in zip(cols, widths)))
    print(f"\n({payload['rowCount']} row{'s' if payload['rowCount'] != 1 else ''})")


def emit_csv(payload: dict[str, Any]) -> None:
    import csv
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(payload["columns"])
    for row in payload["rows"]:
        writer.writerow([row.get(c, "") for c in payload["columns"]])


# ---------------------------------------------------------------------------
# Failure helper
# ---------------------------------------------------------------------------

def fail(error: str, detail: str, *, expires_on: str | None = None) -> None:
    out: dict[str, Any] = {"status": "error", "error": error, "detail": detail}
    if expires_on:
        out["credentialExpiresOn"] = expires_on
    print(json.dumps(out, indent=2))
    sys.exit(1)


# ---------------------------------------------------------------------------
# Subcommand: status
# ---------------------------------------------------------------------------

def cmd_status(args: argparse.Namespace) -> None:
    entry = get_entry(args.env)
    ok, detail = check_expiry(entry)
    payload = {
        "status": "ok" if ok else "expired",
        "env": args.env,
        "server": entry.get("server"),
        "database": entry.get("database"),
        "role": entry.get("role"),
        "credentialExpiresOn": entry.get("expiresOn"),
        "acquiredOn": entry.get("acquiredOn"),
        "expiryDetail": detail,
    }
    print(json.dumps(payload, indent=2))
    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------------------
# Subcommand: query
# ---------------------------------------------------------------------------

def cmd_query(args: argparse.Namespace) -> None:
    # Resolve the SQL text.
    if args.file:
        try:
            sql = Path(args.file).read_text(encoding="utf-8")
        except OSError as e:
            fail("file-unreadable", f"Cannot read --file {args.file}: {e}")
    elif args.sql:
        sql = args.sql
    else:
        fail("no-query", "Provide --sql '<query>' or --file <path>.")

    sql = sql.strip()
    if not sql:
        fail("no-query", "Empty query.")

    # Safety rails.
    reject_write_statement(sql)
    sql = inject_top_safety(sql, args.top)

    # Cached creds + expiry.
    entry = get_entry(args.env)
    ok, detail = check_expiry(entry)
    if not ok:
        fail(
            "credentials-expired",
            f"JIT credentials for '{args.env}' {detail}. Run /autoxpp-sql-jit to refresh.",
            expires_on=entry.get("expiresOn"),
        )

    # Run.
    try:
        result = run_query(entry, sql)
    except Exception as e:  # pyodbc.Error / pymssql.Error / OSError / ...
        fail(
            "query-failed",
            f"{type(e).__name__}: {e}",
            expires_on=entry.get("expiresOn"),
        )

    payload = {
        "status": "ok",
        **result,
        "credentialExpiresOn": entry.get("expiresOn"),
    }

    if args.format == "table":
        emit_table(payload)
    elif args.format == "csv":
        emit_csv(payload)
    else:
        emit_json(payload)
    sys.exit(0)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    p = argparse.ArgumentParser(
        prog="sql.py",
        description=(
            "Read-only SQL CLI for D365 F&O JIT credentials. Reads creds from "
            "~/.autoxpp/ude-configs.json → udeConfigs[].sqlCache (populated by /autoxpp-sql-jit)."
        ),
    )
    sub = p.add_subparsers(dest="command", required=True)

    pq = sub.add_parser("query", help="Run a SELECT query")
    pq.add_argument("--env", required=True, help="Env name in ude-configs.json")
    group = pq.add_mutually_exclusive_group()
    group.add_argument("--sql", help="Inline SQL query string")
    group.add_argument("--file", help="Path to a .sql file")
    pq.add_argument(
        "--format",
        choices=["json", "table", "csv"],
        default="json",
        help="Output format (default: json)",
    )
    pq.add_argument(
        "--top",
        type=int,
        default=None,
        help="Inject TOP N if the query has none (default 1000 when no WHERE clause)",
    )
    pq.set_defaults(func=cmd_query)

    ps = sub.add_parser("status", help="Show cache state and expiry for an env")
    ps.add_argument("--env", required=True)
    ps.set_defaults(func=cmd_status)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
