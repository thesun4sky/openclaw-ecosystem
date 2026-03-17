"""
OpenClaw Ecosystem — Unified Notification System.

All agent notifications flow through this module:
  1. Send to external channel (Telegram/Slack/Discord)
  2. Log to notification_log table (audit trail)
  3. Optionally index to memory_vectors (RAG searchable)
"""
import os
import logging
import requests

from .config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, SLACK_WEBHOOK_URL
from .db_client import insert, execute_sql

logger = logging.getLogger(__name__)

_IMPORTANT_KEYWORDS = [
    "executed", "completed", "failed", "error", "critical",
    "approved", "rejected", "changed", "updated", "created",
]


def send_notification(
    text: str,
    source: str = "unknown",
    category: str = None,
    channel: str = "telegram",
    parse_mode: str = "HTML",
    save_to_memory: bool = None,
) -> bool:
    """
    Send notification to external channel + auto-log to DB.

    Args:
        text: Message content
        source: Originating module name
        category: Message classification (auto-guessed if None)
        channel: "telegram" | "slack" | "discord"
        save_to_memory: If True, also enqueue to memory_vectors. None = auto-detect.
    """
    success = False
    cat = category or _guess_category(text)

    # 1. Send to channel
    if channel == "telegram":
        success = _send_telegram(text, parse_mode)
    elif channel == "slack":
        success = _send_slack(text)
    else:
        logger.warning(f"Unknown channel: {channel}")

    # 2. Log to notification_log (always)
    try:
        insert("notification_log", {
            "source": source,
            "category": cat,
            "content": text[:4000],
            "channel": channel,
            "chat_id": TELEGRAM_CHAT_ID if channel == "telegram" else "",
            "success": success,
        })
    except Exception as e:
        logger.error(f"notification_log insert failed: {e}")

    # 3. Important notifications → memory_vectors queue
    should_save = save_to_memory
    if should_save is None:
        should_save = any(kw in text.lower() for kw in _IMPORTANT_KEYWORDS)
    if should_save:
        try:
            from .vector_memory import enqueue_memory
            enqueue_memory(
                content=f"[Alert] {source}: {text[:500]}",
                title=f"Alert {source}",
                importance=4 if cat in ("trade", "error") else 3,
                tags=["alert", source, cat],
            )
        except Exception:
            pass

    return success


def _send_telegram(text: str, parse_mode: str = "HTML") -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": parse_mode},
            timeout=10,
        )
        return resp.status_code == 200
    except Exception as e:
        logger.error(f"Telegram send failed: {e}")
        return False


def _send_slack(text: str) -> bool:
    if not SLACK_WEBHOOK_URL:
        return False
    try:
        resp = requests.post(
            SLACK_WEBHOOK_URL,
            json={"text": text},
            timeout=10,
        )
        return resp.status_code == 200
    except Exception as e:
        logger.error(f"Slack send failed: {e}")
        return False


def _guess_category(text: str) -> str:
    t = text.lower()
    if any(kw in t for kw in ["error", "failed", "critical", "exception"]):
        return "error"
    if any(kw in t for kw in ["executed", "completed", "processed"]):
        return "action"
    if any(kw in t for kw in ["analysis", "report", "summary", "diagnosis"]):
        return "analysis"
    if any(kw in t for kw in ["sync", "memory", "embedding"]):
        return "sync"
    return "general"
