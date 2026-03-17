"""
OpenClaw Ecosystem — PostgreSQL + pgvector SSOT Client.

Thread-safe connection pooling with full CRUD, vector search, and state management.
"""
import os
import json
import logging
from contextlib import contextmanager
from typing import Any, Optional

import psycopg2
import psycopg2.extras
import psycopg2.pool

from .config import DATABASE_URL

logger = logging.getLogger(__name__)

_pool: Optional[psycopg2.pool.ThreadedConnectionPool] = None


def get_pool() -> psycopg2.pool.ThreadedConnectionPool:
    global _pool
    if _pool is None:
        _pool = psycopg2.pool.ThreadedConnectionPool(
            minconn=1, maxconn=10, dsn=DATABASE_URL,
            cursor_factory=psycopg2.extras.RealDictCursor,
        )
    return _pool


@contextmanager
def get_conn():
    pool = get_pool()
    conn = pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


@contextmanager
def get_cursor():
    with get_conn() as conn:
        with conn.cursor() as cur:
            yield cur


def _serialize(v: Any) -> Any:
    """Serialize dicts and list-of-dicts to JSON strings for JSONB columns."""
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list) and v and isinstance(v[0], dict):
        return json.dumps(v, ensure_ascii=False)
    return v


# ── CRUD ──────────────────────────────────────────────

def select(table: str, filters: dict = None, columns: str = "*",
           order: str = None, limit: int = None) -> list[dict]:
    sql = f"SELECT {columns} FROM {table}"
    params = []
    if filters:
        clauses = [f"{k} = %s" for k in filters]
        params = list(filters.values())
        sql += " WHERE " + " AND ".join(clauses)
    if order:
        sql += f" ORDER BY {order}"
    if limit:
        sql += f" LIMIT {limit}"
    with get_cursor() as cur:
        cur.execute(sql, params or None)
        return [dict(r) for r in cur.fetchall()]


def select_one(table: str, filters: dict = None, columns: str = "*") -> Optional[dict]:
    rows = select(table, filters, columns, limit=1)
    return rows[0] if rows else None


def insert(table: str, data: dict, returning: str = "id") -> Any:
    cols = list(data.keys())
    vals = [_serialize(v) for v in data.values()]
    sql = (
        f"INSERT INTO {table} ({', '.join(cols)}) "
        f"VALUES ({', '.join(['%s'] * len(cols))}) "
        f"RETURNING {returning}"
    )
    with get_cursor() as cur:
        cur.execute(sql, vals)
        row = cur.fetchone()
        return dict(row) if row else None


def upsert(table: str, data: dict, conflict_cols: list[str],
           returning: str = "id") -> Any:
    cols = list(data.keys())
    vals = [_serialize(v) for v in data.values()]
    update_cols = [c for c in cols if c not in conflict_cols]
    update_set = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)
    sql = (
        f"INSERT INTO {table} ({', '.join(cols)}) "
        f"VALUES ({', '.join(['%s'] * len(cols))}) "
        f"ON CONFLICT ({', '.join(conflict_cols)}) "
        f"DO UPDATE SET {update_set} "
        f"RETURNING {returning}"
    )
    with get_cursor() as cur:
        cur.execute(sql, vals)
        row = cur.fetchone()
        return dict(row) if row else None


def update(table: str, data: dict, filters: dict) -> int:
    params = [_serialize(v) for v in data.values()] + list(filters.values())
    sql = (
        f"UPDATE {table} SET {', '.join(f'{k} = %s' for k in data)} "
        f"WHERE {' AND '.join(f'{k} = %s' for k in filters)}"
    )
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount


def execute_sql(sql: str, params=None) -> list[dict]:
    with get_cursor() as cur:
        cur.execute(sql, params)
        try:
            return [dict(r) for r in cur.fetchall()]
        except psycopg2.ProgrammingError:
            return []


# ── Vector Search ─────────────────────────────────────

def vector_search(embedding: list[float], memory_type: str = None,
                  limit: int = 10, min_importance: int = 1) -> list[dict]:
    vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
    conditions = ["is_active = TRUE", f"importance >= {min_importance}"]
    if memory_type:
        conditions.append(f"memory_type = '{memory_type}'")
    where = " AND ".join(conditions)
    sql = f"""
        SELECT id, memory_type, category, title, content, importance,
               1 - (embedding <=> '{vec_str}'::vector) AS similarity,
               tags, source_table
        FROM memory_vectors WHERE {where}
        ORDER BY embedding <=> '{vec_str}'::vector LIMIT {limit}
    """
    return execute_sql(sql)


def search_by_table(table: str, embedding: list[float], limit: int = 5,
                    active_only: bool = True) -> list[dict]:
    vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
    active = "AND is_active = TRUE" if active_only and table == "rules" else ""
    sql = f"""
        SELECT *, 1 - (embedding <=> '{vec_str}'::vector) AS similarity
        FROM {table} WHERE embedding IS NOT NULL {active}
        ORDER BY embedding <=> '{vec_str}'::vector LIMIT {limit}
    """
    return execute_sql(sql)


# ── State Management ──────────────────────────────────

def get_state(entity_name: str) -> dict:
    row = select_one("agent_state", {"entity_name": entity_name})
    return row if row else {"entity_name": entity_name, "state_data": {}}


def save_state(entity_name: str, state_data: dict) -> None:
    upsert("agent_state", {
        "entity_name": entity_name,
        "state_data": state_data,
        "updated_at": "NOW()",
    }, conflict_cols=["entity_name"])


# ── Embedding Queue ───────────────────────────────────

def enqueue_embedding(source_table: str, source_id: int,
                      content: str, title: str = None, priority: int = 5) -> None:
    insert("embedding_queue", {
        "source_table": source_table, "source_id": source_id,
        "content": content, "title": title, "priority": priority, "status": "pending",
    })


def get_pending_embeddings(limit: int = 50) -> list[dict]:
    return execute_sql(
        "SELECT * FROM embedding_queue WHERE status = 'pending' "
        "ORDER BY priority ASC, created_at ASC LIMIT %s", [limit]
    )


# ── Health Check ──────────────────────────────────────

def health_check() -> dict:
    try:
        exts = execute_sql(
            "SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'pg_trgm')"
        )
        tables = execute_sql(
            "SELECT COUNT(*) AS cnt FROM pg_tables WHERE schemaname='public'"
        )
        return {
            "status": "ok",
            "extensions": {r["extname"]: r["extversion"] for r in exts},
            "table_count": tables[0]["cnt"] if tables else 0,
        }
    except Exception as e:
        return {"status": "error", "error": str(e)}


if __name__ == "__main__":
    print(health_check())
