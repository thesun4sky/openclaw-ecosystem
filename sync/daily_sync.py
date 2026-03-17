#!/usr/bin/env python3
"""
OpenClaw Ecosystem — Daily Memory Compression.

Reads latest state from PostgreSQL and auto-injects a curated summary
into MEMORY.md, which OpenClaw loads into every new session automatically.

Usage:
    python -m sync.daily_sync                    # Run daily sync
    python -m sync.daily_sync --memory-path /path/to/MEMORY.md
"""
import sys
import json
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.db_client import execute_sql, select
from core.notify import send_notification
from core.config import DEFAULT_TIMEZONE, WORKSPACE_DIR


def sync_to_memory_md(memory_path: str = None):
    """Read DB state and inject latest summary into MEMORY.md."""
    if memory_path is None:
        memory_path = Path(WORKSPACE_DIR) / "MEMORY.md" if WORKSPACE_DIR else Path("MEMORY.md")
    else:
        memory_path = Path(memory_path)

    tz = timezone(timedelta(hours=9)) if DEFAULT_TIMEZONE == "Asia/Seoul" else timezone.utc
    now = datetime.now(tz)
    now_str = now.strftime("%Y-%m-%d %H:%M")

    print(f"Daily sync → {memory_path}")

    # 1. Gather data
    sections = []

    # Active rules count
    try:
        rules = select("rules", {"is_active": True})
        insights_cnt = execute_sql("SELECT COUNT(*) as cnt FROM insights")
        mv_cnt = execute_sql("SELECT COUNT(*) as cnt FROM memory_vectors")
        n_rules = len(rules)
        n_insights = insights_cnt[0]["cnt"] if insights_cnt else 0
        n_mv = mv_cnt[0]["cnt"] if mv_cnt else 0
        sections.append(f"**Active rules**: {n_rules} | **Insights**: {n_insights} | **Memory vectors**: {n_mv}")
    except Exception as e:
        sections.append(f"DB stats unavailable: {e}")

    # Agent state
    try:
        state = execute_sql("SELECT entity_name, state_data FROM agent_state ORDER BY updated_at DESC LIMIT 3")
        if state:
            state_lines = []
            for s in state:
                sd = s.get("state_data") or {}
                regime = sd.get("regime", sd.get("status", "unknown"))
                state_lines.append(f"- {s['entity_name']}: {regime}")
            sections.append("### State\n" + "\n".join(state_lines))
    except Exception:
        pass

    # Active rules by category
    try:
        if rules:
            cat_map = {}
            for r in rules:
                cat = r.get("category", "other")
                cat_map.setdefault(cat, []).append(r.get("rule_code", "?"))
            rule_lines = []
            for cat, codes in sorted(cat_map.items()):
                display = ", ".join(codes[:6])
                if len(codes) > 6:
                    display += f" +{len(codes) - 6}"
                rule_lines.append(f"- {cat}: {display}")
            sections.append("### Active Rules\n" + "\n".join(rule_lines))
    except Exception:
        pass

    # Critical lessons (importance >= 5)
    try:
        lessons = execute_sql(
            "SELECT title, content FROM memory_vectors "
            "WHERE importance >= 5 ORDER BY created_at DESC LIMIT 3"
        )
        if lessons:
            lesson_lines = [f"- **{l['title']}**: {(l['content'] or '')[:80]}" for l in lessons]
            sections.append("### Critical Lessons\n" + "\n".join(lesson_lines))
    except Exception:
        pass

    # Top insights
    try:
        top = execute_sql(
            "SELECT title, category, reliability_score FROM insights "
            "ORDER BY reliability_score DESC LIMIT 5"
        )
        if top:
            ins_lines = [f"- [{i.get('category', '')}] {i.get('title', '')} (score {i.get('reliability_score', 0)})" for i in top]
            sections.append("### Top Insights\n" + "\n".join(ins_lines))
    except Exception:
        pass

    # Recent notifications
    try:
        recent = execute_sql(
            "SELECT sent_at, source, content FROM notification_log "
            "WHERE sent_at >= NOW() - INTERVAL '24 hours' ORDER BY sent_at DESC LIMIT 5"
        )
        if recent:
            notif_lines = [f"- [{r['source']}] {(r['content'] or '')[:60]}" for r in recent]
            sections.append("### Recent Notifications (24h)\n" + "\n".join(notif_lines))
    except Exception:
        pass

    # Build sync section
    sync_section = f"\n## Latest Status (auto-updated: {now_str})\n\n"
    sync_section += "\n\n".join(sections)

    # Write to MEMORY.md
    if memory_path.exists():
        text = memory_path.read_text(encoding="utf-8")
        marker = "\n## Latest Status"
        if marker in text:
            text = text[:text.index(marker)] + sync_section
        else:
            text = text.rstrip() + "\n" + sync_section
    else:
        text = f"# MEMORY.md — Agent Long-term Memory\n\n_Auto-generated_\n{sync_section}"

    memory_path.write_text(text, encoding="utf-8")
    size_kb = len(text.encode("utf-8")) / 1024
    print(f"  MEMORY.md updated ({size_kb:.1f} KB)")

    send_notification(
        f"Daily sync complete: {n_rules} rules, {n_insights} insights, {n_mv} vectors, MEMORY.md {size_kb:.1f}KB",
        source="daily_sync", category="sync",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--memory-path", type=str, help="Path to MEMORY.md")
    args = parser.parse_args()
    sync_to_memory_md(memory_path=args.memory_path)
