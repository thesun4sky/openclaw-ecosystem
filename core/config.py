"""
OpenClaw Ecosystem — Configuration loader.
Reads from .env file and environment variables.
"""
import os
from pathlib import Path
from typing import Optional


def _load_env(env_path: Path = None):
    """Load .env file into os.environ (without python-dotenv dependency)."""
    if env_path is None:
        env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(), value.strip())


_load_env()

# Database
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://localhost/openclaw_agent")

# Embedding
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "text-embedding-3-small")
EMBEDDING_DIMENSIONS = int(os.environ.get("EMBEDDING_DIMENSIONS", "1536"))

# Notifications — Telegram
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# Notifications — Slack
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "")

# Timezone
DEFAULT_TIMEZONE = os.environ.get("DEFAULT_TIMEZONE", "UTC")

# Agent
AGENT_ID = os.environ.get("AGENT_ID", "default")
WORKSPACE_DIR = os.environ.get("OPENCLAW_WORKSPACE", "")
SESSIONS_DIR = os.environ.get("OPENCLAW_SESSIONS_DIR", "")
