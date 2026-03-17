#!/usr/bin/env python3
"""
OpenClaw Ecosystem — Conversation Memory Sync.

Parses OpenClaw session JSONL files to extract knowledge-bearing messages,
classifies them by importance, and stores embeddings in pgvector.

Usage:
    python -m sync.sync_conversation                # Incremental
    python -m sync.sync_conversation --full-sweep   # Full sweep before reset
    python -m sync.sync_conversation --dry-run      # Extract only, no storage
"""
import sys
import os
import json
import re
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path
from collections import Counter

import yaml

sys.path.insert(0, str(Path(__file__).parent.parent))
from core.db_client import execute_sql, select_one, upsert
from core.notify import send_notification
from core.config import AGENT_ID, SESSIONS_DIR, DEFAULT_TIMEZONE

SYNC_STATE_KEY = "conversation_sync_state"


def load_keyword_config(config_path: str = None) -> dict:
    """Load keyword classifier from YAML config."""
    if config_path is None:
        config_path = Path(__file__).parent.parent / "config" / "keywords.yaml"
    try:
        with open(config_path) as f:
            return yaml.safe_load(f)
    except Exception:
        return {
            "rule_keywords": ["change", "modify", "update", "add", "remove"],
            "confirm_keywords": ["ok", "confirmed", "yes", "approved"],
            "correction_keywords": ["no", "wrong", "incorrect", "revert"],
            "importance_rules": {"correction": 5, "rule_change": 5, "strategy_discussion": 4, "confirmation": 3},
            "trusted_senders": [],
        }


def get_session_file(sessions_dir: str = None) -> Path | None:
    """Find the active session JSONL for the agent's primary channel."""
    sd = Path(sessions_dir or SESSIONS_DIR)
    sessions_json = sd / "sessions.json"
    if not sessions_json.exists():
        return None
    try:
        with open(sessions_json) as f:
            data = json.load(f)
        for key, session in data.items():
            if AGENT_ID in key and "telegram" in key:
                sf = session.get("sessionFile")
                if sf and Path(sf).exists():
                    return Path(sf)
    except Exception:
        pass
    return None


def get_sync_state() -> dict:
    try:
        row = select_one("agent_config", {"config_key": SYNC_STATE_KEY})
        if row:
            val = row.get("config_value")
            return json.loads(val) if isinstance(val, str) else (val or {})
    except Exception:
        pass
    return {"last_synced_id": None, "last_synced_at": None, "total_synced": 0}


def save_sync_state(state: dict):
    try:
        upsert("agent_config", {
            "config_key": SYNC_STATE_KEY,
            "config_value": json.dumps(state, ensure_ascii=False),
            "updated_by": "sync_conversation",
        }, conflict_cols=["config_key"])
    except Exception:
        pass


def extract_sender_id(text: str) -> str | None:
    m = re.search(r'"sender_id"\s*:\s*"(\d+)"', text)
    return m.group(1) if m else None


def extract_user_text(text: str) -> str:
    """Strip OpenClaw metadata, return actual user message."""
    last_block_end = text.rfind("```")
    if last_block_end != -1:
        after = text[last_block_end + 3:].strip()
        if after:
            return after
    parts = text.split("\n\n")
    for part in reversed(parts):
        p = part.strip()
        if p and not p.startswith("Conversation info") and not p.startswith("Sender (") \
           and not p.startswith("[Queued") and not p.startswith("---") \
           and not p.startswith("```") and not p.startswith("Queued #"):
            return p
    return text.strip()


def classify_message(user_text: str, assistant_text: str, config: dict) -> tuple[bool, int, str]:
    """Classify a message pair for knowledge value."""
    combined = (user_text + " " + assistant_text).lower()

    if any(kw in combined for kw in ["heartbeat_ok", "[cron:", "✅ scan", "✅ premarket"]):
        return False, 0, ""
    if len(user_text) < 5:
        return False, 0, ""

    rule_kw = config.get("rule_keywords", [])
    confirm_kw = config.get("confirm_keywords", [])
    correction_kw = config.get("correction_keywords", [])
    importance_rules = config.get("importance_rules", {})

    rule_hits = sum(1 for kw in rule_kw if kw.lower() in combined)
    confirm_hits = sum(1 for kw in confirm_kw if kw.lower() in user_text.lower())
    correction_hits = sum(1 for kw in correction_kw if kw.lower() in user_text.lower())

    if correction_hits >= 1:
        return True, importance_rules.get("correction", 5), "correction"
    if rule_hits >= 2 and confirm_hits >= 1:
        return True, importance_rules.get("rule_change", 5), "rule_change"
    if rule_hits >= 2:
        return True, importance_rules.get("strategy_discussion", 4), "strategy_discussion"
    if confirm_hits >= 1 and len(user_text) > 10:
        return True, importance_rules.get("confirmation", 3), "confirmation"
    if any(c in user_text for c in ["?", "how", "what", "why"]):
        if len(assistant_text) > 200:
            return True, importance_rules.get("analysis", 3), "analysis"
    return False, 0, ""


def parse_session(session_file: Path, config: dict,
                  last_synced_id: str = None, full_sweep: bool = False) -> list[dict]:
    """Parse session JSONL and extract knowledge messages."""
    messages = []
    current_user = None
    past_sync = full_sweep or (last_synced_id is None)
    trusted = set(config.get("trusted_senders", []))

    with open(session_file) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("type") != "message":
                continue

            msg = entry.get("message", {})
            role = msg.get("role")
            msg_id = entry.get("id", "")
            timestamp = entry.get("timestamp", "")

            if not past_sync:
                if msg_id == last_synced_id:
                    past_sync = True
                continue

            if role == "user":
                content = msg.get("content", "")
                if isinstance(content, list):
                    content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
                sender_id = extract_sender_id(content)
                if trusted and sender_id not in trusted:
                    current_user = None
                    continue
                current_user = {
                    "id": msg_id, "timestamp": timestamp,
                    "sender_id": sender_id or "unknown",
                    "text": extract_user_text(content),
                }

            elif role == "assistant" and current_user:
                content = msg.get("content", "")
                if isinstance(content, list):
                    content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
                is_knowledge, importance, category = classify_message(
                    current_user["text"], content, config
                )
                if is_knowledge:
                    messages.append({
                        "msg_id": current_user["id"],
                        "timestamp": current_user["timestamp"],
                        "sender_id": current_user["sender_id"],
                        "user_text": current_user["text"],
                        "assistant_text": content[:1500],
                        "importance": importance,
                        "category": category,
                    })
                current_user = None
    return messages


def sync_to_memory(messages: list[dict], dry_run: bool = False) -> tuple[int, list[dict]]:
    """Store extracted messages as embeddings in memory_vectors."""
    if not messages:
        return 0, []
    from core.vector_memory import store_memory, content_hash

    stored, details = 0, []
    for msg in messages:
        content = (
            f"[{msg['timestamp'][:10]}] Conversation\n"
            f"User: {msg['user_text'][:300]}\n"
            f"Response: {msg['assistant_text'][:500]}"
        )
        if dry_run:
            print(f"  [DRY] {msg['category']:20s} imp={msg['importance']} {msg['user_text'][:60]}")
            stored += 1
            continue
        try:
            mem_id = store_memory(
                content=content, memory_type="conversation",
                title=f"{msg['category']} {msg['timestamp'][:10]}",
                category=msg["category"], importance=msg["importance"],
                tags=[msg["category"], msg["timestamp"][:10]],
            )
            if mem_id:
                stored += 1
                details.append({"category": msg["category"], "importance": msg["importance"], "summary": msg["user_text"][:80]})
        except Exception as e:
            print(f"  Error: {e}")
    return stored, details


def run_sync(full_sweep: bool = False, dry_run: bool = False, config_path: str = None):
    config = load_keyword_config(config_path)
    session_file = get_session_file()
    if not session_file:
        print("No active session file found.")
        return

    state = get_sync_state()
    last_id = None if full_sweep else state.get("last_synced_id")
    print(f"Conversation sync ({'full sweep' if full_sweep else 'incremental'})")
    print(f"  Session: {session_file.name}")
    print(f"  Last sync: {state.get('last_synced_at', 'never')} (total: {state.get('total_synced', 0)})")

    messages = parse_session(session_file, config, last_id, full_sweep)
    print(f"  Knowledge messages: {len(messages)}")
    if not messages:
        return

    cats = Counter(m["category"] for m in messages)
    for cat, cnt in cats.most_common():
        print(f"    {cat}: {cnt}")

    stored, details = sync_to_memory(messages, dry_run)
    print(f"  {'[DRY] ' if dry_run else ''}Stored: {stored}")

    if not dry_run and messages:
        last_msg = messages[-1]
        tz = timezone(timedelta(hours=9)) if DEFAULT_TIMEZONE == "Asia/Seoul" else timezone.utc
        state["last_synced_id"] = last_msg["msg_id"]
        state["last_synced_at"] = datetime.now(tz).isoformat()
        state["total_synced"] = state.get("total_synced", 0) + stored
        save_sync_state(state)

    if stored > 0 and not dry_run:
        lines = [f"Memory Sync: {stored} items stored"]
        for d in details[:5]:
            lines.append(f"  [{d['category']}] {d['summary'][:50]}")
        send_notification("\n".join(lines), source="conversation_sync", category="sync")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--full-sweep", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--config", type=str, help="Path to keywords.yaml")
    args = parser.parse_args()
    run_sync(full_sweep=args.full_sweep, dry_run=args.dry_run, config_path=args.config)
