"""
OpenClaw Ecosystem — pgvector RAG Memory System.

Provides embedding generation, memory storage, session context building,
and semantic search for AI agent long-term knowledge management.
"""
import os
import hashlib
import logging
from typing import Optional

from .config import OPENAI_API_KEY, EMBEDDING_MODEL, EMBEDDING_DIMENSIONS
from .db_client import (
    execute_sql, get_cursor, vector_search,
    search_by_table, get_pending_embeddings, enqueue_embedding,
)

logger = logging.getLogger(__name__)


def _get_openai_client():
    from openai import OpenAI
    if not OPENAI_API_KEY:
        raise ValueError("OPENAI_API_KEY not set")
    return OpenAI(api_key=OPENAI_API_KEY)


def embed(text: str) -> list[float]:
    """Generate embedding vector using configured model."""
    client = _get_openai_client()
    resp = client.embeddings.create(input=text, model=EMBEDDING_MODEL)
    return resp.data[0].embedding


def embed_batch(texts: list[str]) -> list[list[float]]:
    """Batch embedding generation (max 2048 items)."""
    client = _get_openai_client()
    resp = client.embeddings.create(input=texts, model=EMBEDDING_MODEL)
    return [item.embedding for item in sorted(resp.data, key=lambda x: x.index)]


def content_hash(text: str) -> str:
    """SHA-256 hash of first 500 chars for deduplication."""
    return hashlib.sha256(text[:500].encode("utf-8")).hexdigest()


# ── Memory Storage ────────────────────────────────────

def store_memory(content: str, memory_type: str, title: str = None,
                 category: str = None, importance: int = 3,
                 source_table: str = None, source_id: int = None,
                 tags: list[str] = None, metadata: dict = None) -> Optional[int]:
    """Store content with embedding into memory_vectors. Returns row id."""
    h = content_hash(content)
    existing = execute_sql("SELECT id FROM memory_vectors WHERE content_hash = %s LIMIT 1", [h])
    if existing:
        return existing[0]["id"]  # dedup

    embedding = embed(content)
    vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
    sql = """
        INSERT INTO memory_vectors
          (memory_type, source_table, source_id, category, title, content,
           embedding, importance, tags, content_hash, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s, %s, %s, NOW())
        RETURNING id
    """
    with get_cursor() as cur:
        cur.execute(sql, [
            memory_type, source_table, source_id, category, title, content,
            vec_str, importance, tags, h,
        ])
        row = cur.fetchone()
        return row["id"] if row else None


def enqueue_memory(content: str, title: str = None,
                   importance: int = 4, tags: list[str] = None) -> None:
    """Lightweight queue-only memory storage (no embedding API call).
    The embedding is generated later by process_embedding_queue() or a cron job.
    """
    h = content_hash(content)
    existing = execute_sql("SELECT id FROM memory_vectors WHERE content_hash = %s LIMIT 1", [h])
    if existing:
        return  # dedup
    enqueue_embedding(
        source_table="conversation", source_id=0,
        content=content, title=title, priority=2,
    )


# ── Embedding Queue Processing ────────────────────────

def process_embedding_queue(batch_size: int = 50) -> int:
    """Process pending embedding items in batch."""
    pending = get_pending_embeddings(batch_size)
    if not pending:
        return 0

    texts = [row["content"] for row in pending]
    embeddings = embed_batch(texts)
    processed = 0

    for row, emb in zip(pending, embeddings):
        vec_str = "[" + ",".join(str(x) for x in emb) + "]"
        h = content_hash(row["content"])
        try:
            sql = """
                INSERT INTO memory_vectors
                  (memory_type, source_table, source_id, content, title, embedding, content_hash)
                VALUES (%s, %s, %s, %s, %s, %s::vector, %s)
                ON CONFLICT DO NOTHING
            """
            mem_type = "conversation" if row["source_table"] == "conversation" else row["source_table"]
            with get_cursor() as cur:
                cur.execute(sql, [
                    mem_type, row["source_table"], row["source_id"],
                    row["content"], row.get("title"), vec_str, h,
                ])
            with get_cursor() as cur:
                cur.execute(
                    "UPDATE embedding_queue SET status='done', processed_at=NOW() WHERE id=%s",
                    [row["id"]],
                )
            processed += 1
        except Exception as e:
            with get_cursor() as cur:
                cur.execute(
                    "UPDATE embedding_queue SET status='failed', error_msg=%s, attempts=attempts+1 WHERE id=%s",
                    [str(e), row["id"]],
                )
            logger.error(f"Embedding failed id={row['id']}: {e}")

    logger.info(f"Embedding queue: {processed}/{len(pending)} processed")
    return processed


# ── Session Context (RAG Core) ────────────────────────

def get_session_context(query: str = None, top_k: int = 10) -> str:
    """Build session context markdown from vector search."""
    if query is None:
        query = "agent session context general knowledge"

    try:
        query_emb = embed(query)
    except Exception as e:
        logger.warning(f"Embedding failed, using fallback: {e}")
        return _fallback_context()

    rules = search_by_table("rules", query_emb, limit=5, active_only=True)
    insights = search_by_table("insights", query_emb, limit=5)
    memories = vector_search(query_emb, limit=top_k, min_importance=3)

    # Update access tracking
    accessed_ids = [r["id"] for r in memories]
    if accessed_ids:
        ids_str = ",".join(str(i) for i in accessed_ids)
        execute_sql(
            f"UPDATE memory_vectors SET last_accessed_at=NOW(), access_count=access_count+1 "
            f"WHERE id IN ({ids_str})"
        )

    lines = [f"## RAG Session Context", f"*Query: {query[:80]}*\n"]

    if rules:
        lines.append("### Relevant Rules")
        for r in rules[:3]:
            sim = r.get("similarity", 0)
            lines.append(f"- **{r.get('rule_code', '?')}** {r.get('title', '')} (sim {sim:.2f})")
            lines.append(f"  {(r.get('description') or '')[:150]}")
        lines.append("")

    if insights:
        lines.append("### Relevant Insights")
        for ins in insights[:3]:
            sim = ins.get("similarity", 0)
            lines.append(f"- [{ins.get('category', '')}] {ins.get('title', '')} (sim {sim:.2f})")
            lines.append(f"  {(ins.get('content') or '')[:200]}")
        lines.append("")

    if memories:
        lines.append("### Related Memories")
        for mem in memories[:4]:
            if mem.get("source_table") in ("insights", "rules"):
                continue
            sim = mem.get("similarity", 0)
            lines.append(f"- [{mem['memory_type']}] {mem.get('title', '')} (sim {sim:.2f})")
            lines.append(f"  {(mem.get('content') or '')[:150]}")

    # Lessons (importance >= 5)
    try:
        lessons = execute_sql(
            "SELECT title, content FROM memory_vectors "
            "WHERE importance >= 5 ORDER BY created_at DESC LIMIT 3"
        )
        if lessons:
            lines.append("\n### Critical Lessons")
            for l in lessons:
                lines.append(f"- **{l['title']}**: {(l['content'] or '')[:100]}")
    except Exception:
        pass

    return "\n".join(lines)


def _fallback_context() -> str:
    """Fallback when embedding fails — importance-based retrieval."""
    rules = execute_sql("SELECT rule_code, title FROM rules WHERE is_active=TRUE ORDER BY priority DESC LIMIT 5")
    lines = ["## Fallback Context\n", "### Active Rules"]
    for r in rules:
        lines.append(f"- [{r['rule_code']}] {r['title']}")
    return "\n".join(lines)


def get_auto_session_context() -> str:
    """Auto-detect current state and build session context."""
    query_parts = ["agent session"]

    try:
        state = execute_sql("SELECT state_data FROM agent_state ORDER BY updated_at DESC LIMIT 1")
        if state:
            sd = state[0].get("state_data") or {}
            if sd.get("regime"):
                query_parts.append(f"regime {sd['regime']}")
    except Exception:
        pass

    try:
        cfg = execute_sql("SELECT config_value FROM agent_config WHERE config_key='focus_areas' LIMIT 1")
        if cfg:
            val = cfg[0].get("config_value")
            if isinstance(val, dict):
                areas = val.get("areas", [])
                if areas:
                    query_parts.append(" ".join(areas[:3]))
    except Exception:
        pass

    return get_session_context(query=" ".join(query_parts))


def search_memory(question: str, top_k: int = 5) -> str:
    """Search memory vectors for a specific question. Returns markdown."""
    try:
        query_emb = embed(question)
        memories = vector_search(query_emb, limit=top_k, min_importance=2)
        rules = search_by_table("rules", query_emb, limit=3, active_only=True)
        insights = search_by_table("insights", query_emb, limit=3)

        lines = [f"## RAG Search Results (query: {question[:50]}...)"]
        if rules:
            lines.append("\n### Rules")
            for r in rules[:3]:
                lines.append(f"- {r.get('rule_code', '?')}: {r.get('title', '')} (sim {r.get('similarity', 0):.2f})")
        if insights:
            lines.append("\n### Insights")
            for i in insights[:3]:
                lines.append(f"- [{i.get('category', '')}] {i.get('title', '')} (sim {i.get('similarity', 0):.2f})")
        if memories:
            lines.append("\n### Memories")
            for m in memories[:3]:
                lines.append(f"- [{m['memory_type']}] {m.get('title', '')} (sim {m.get('similarity', 0):.2f})")
                lines.append(f"  {(m.get('content') or '')[:150]}")
        return "\n".join(lines)
    except Exception as e:
        return f"RAG search failed: {e}"


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="OpenClaw Vector Memory")
    parser.add_argument("--session-context", action="store_true")
    parser.add_argument("--search", type=str)
    parser.add_argument("--process-queue", action="store_true")
    args = parser.parse_args()

    if args.session_context:
        print(get_auto_session_context())
    elif args.search:
        print(search_memory(args.search))
    elif args.process_queue:
        n = process_embedding_queue()
        print(f"Processed: {n}")
    else:
        parser.print_help()
