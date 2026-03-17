# OpenClaw Ecosystem

> **Self-learning AI Agent Memory System for OpenClaw Platform**
>
> Turn ephemeral agent sessions into persistent, searchable knowledge with pgvector RAG.

## The Problem

AI agents lose their memory when sessions end. Today's lessons, user corrections, and learned patterns vanish tomorrow. The agent repeats the same mistakes.

## The Solution

A **3-layer memory architecture** that ensures zero knowledge loss:

```
Layer 1: Agent queues knowledge immediately during conversation
Layer 2: 30-min cron extracts knowledge from session logs automatically
Layer 3: Daily sweep captures everything before session reset
    → Next session starts with curated context auto-loaded via MEMORY.md
```

## Features

- **pgvector RAG Memory** — Semantic search across all agent knowledge
- **Conversation Auto-Extraction** — Parse session logs for decisions, corrections, rules
- **Unified Notifications** — Every alert logged to DB + optionally RAG-indexed
- **Daily Context Compression** — Auto-generate MEMORY.md with latest rules/status/lessons
- **Content Deduplication** — SHA-256 hash prevents duplicate knowledge entries
- **Domain-Agnostic** — Works for trading, DevOps, support, or any agent domain
- **Configurable Keywords** — YAML-based keyword classifier for any language

## Architecture

```
┌─────────────────────────────────────────────────────┐
│              COMMUNICATION LAYER                     │
│  Telegram / Slack ←→ OpenClaw Gateway ←→ Agent      │
└────────────────────────┬────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────┐
│                   AGENT LAYER                        │
│  IDENTITY.md + SOUL.md + AGENTS.md + MEMORY.md      │
│  (auto-loaded at session start by OpenClaw)          │
└────────────────────────┬────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────┐
│              DATA LAYER (PostgreSQL + pgvector)       │
│  rules | insights | memory_vectors | notification_log│
└────────────────────────┬────────────────────────────┘
                         │
┌────────────────────────▼────────────────────────────┐
│              AUTOMATION LAYER (Cron)                  │
│  conversation-sync (30min) | daily-sync (4:00 AM)    │
└─────────────────────────────────────────────────────┘
```

## Quick Start

```bash
# 1. Start PostgreSQL + pgvector
docker compose up -d

# 2. Configure
cp .env.example .env
# Edit .env with your DATABASE_URL and OPENAI_API_KEY

# 3. Install Python dependencies
pip install -r requirements.txt

# 4. Verify database
python -c "from core.db_client import health_check; print(health_check())"

# 5. Copy agent templates to your OpenClaw workspace
cp templates/AGENTS.md.template /path/to/workspace/AGENTS.md
cp templates/SOUL.md.template /path/to/workspace/SOUL.md
cp templates/MEMORY.md.template /path/to/workspace/MEMORY.md

# 6. Set up cron jobs (via OpenClaw or system crontab)
# Every 30 minutes: python -m sync.sync_conversation
# Daily at 04:00:  python -m sync.daily_sync
```

## Project Structure

```
openclaw-ecosystem/
├── core/                    # Domain-agnostic core modules
│   ├── db_client.py        # PostgreSQL + pgvector SSOT
│   ├── vector_memory.py    # RAG memory system
│   ├── notify.py           # Unified notifications
│   └── config.py           # Configuration loader
├── sync/                    # Memory synchronization
│   ├── sync_conversation.py # Session JSONL → pgvector
│   └── daily_sync.py       # DB → MEMORY.md compression
├── config/                  # Keyword classifiers
│   ├── keywords.yaml       # English (default)
│   └── keywords_ko.yaml    # Korean
├── templates/               # Agent identity templates
│   ├── AGENTS.md.template
│   ├── SOUL.md.template
│   └── MEMORY.md.template
├── schema.sql              # PostgreSQL + pgvector schema
├── docker-compose.yml      # One-click PostgreSQL setup
├── requirements.txt
└── .env.example
```

## Customization

| What | File | How |
|------|------|-----|
| Domain keywords | `config/keywords.yaml` | Add your domain's rule/confirm/correction words |
| Notification channel | `core/notify.py` | Swap Telegram for Slack/Discord |
| Embedding model | `.env` | Change `EMBEDDING_MODEL` |
| MEMORY.md sections | `sync/daily_sync.py` | Modify `sync_to_memory_md()` |
| Agent behavior | `templates/AGENTS.md` | Customize bootstrap sequence |

## How It Works

### The Learning Loop

```
Day 1: User corrects agent → correction stored (importance=5)
         ↓
    30-min cron extracts from session JSONL → pgvector embedding
         ↓
    4:00 AM daily sync → MEMORY.md updated with lesson
         ↓
Day 2: Agent loads MEMORY.md → sees yesterday's correction
         ↓
    Agent makes better decision → stored as success (importance=4)
         ↓
    Loop continues → agent improves over time
```

### Key Tables

| Table | Purpose |
|-------|---------|
| `memory_vectors` | RAG core — all knowledge with pgvector embeddings |
| `rules` | Active rules/policies with performance stats |
| `insights` | Domain knowledge with reliability scores |
| `notification_log` | Every alert sent, fully searchable |
| `agent_config` | Dynamic parameters (sync state, focus areas) |
| `agent_state` | Operational state SSOT |

## Based On

This project extracts the domain-agnostic patterns from [MomentumX](https://github.com/thesun4sky/momentumx-trading), a production AI trading agent that uses this architecture to manage 44 trading rules, 115 insights, and 200+ memory vectors across daily market operations.

## License

MIT
