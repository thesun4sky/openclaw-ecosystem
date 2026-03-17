-- OpenClaw Ecosystem — Core Database Schema
-- PostgreSQL 16 + pgvector

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ═══════════════════════════════════════════════════════
-- Trigger function for auto-updating updated_at
-- ═══════════════════════════════════════════════════════
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ═══════════════════════════════════════════════════════
-- 1. Rules / Policies
-- ═══════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS rules (
    id BIGSERIAL PRIMARY KEY,
    rule_code VARCHAR(50) UNIQUE NOT NULL,
    category VARCHAR(30) NOT NULL,
    title VARCHAR(200),
    description TEXT NOT NULL,
    conditions JSONB,
    exceptions JSONB,
    priority INTEGER DEFAULT 5,
    is_active BOOLEAN DEFAULT TRUE,
    performance_stats JSONB DEFAULT '{}',
    embedding VECTOR(1536),
    version INTEGER DEFAULT 1,
    created_by VARCHAR(50),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_rules_category ON rules(category, is_active);
CREATE INDEX IF NOT EXISTS idx_rules_hnsw ON rules USING hnsw (embedding vector_cosine_ops) WITH (m=16, ef_construction=64);
CREATE INDEX IF NOT EXISTS idx_rules_trgm ON rules USING gin (description gin_trgm_ops);

CREATE TRIGGER trg_rules_updated_at BEFORE UPDATE ON rules
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- ═══════════════════════════════════════════════════════
-- 2. Insights / Knowledge
-- ═══════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS insights (
    id BIGSERIAL PRIMARY KEY,
    category VARCHAR(30) NOT NULL,
    title VARCHAR(200),
    content TEXT NOT NULL,
    tags TEXT[],
    source VARCHAR(50),
    reliability_score SMALLINT DEFAULT 50,
    applied_count INTEGER DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    is_verified BOOLEAN DEFAULT FALSE,
    embedding VECTOR(1536),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_insights_category ON insights(category);
CREATE INDEX IF NOT EXISTS idx_insights_hnsw ON insights USING hnsw (embedding vector_cosine_ops) WITH (m=16, ef_construction=64);
CREATE INDEX IF NOT EXISTS idx_insights_trgm ON insights USING gin (content gin_trgm_ops);

CREATE TRIGGER trg_insights_updated_at BEFORE UPDATE ON insights
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- ═══════════════════════════════════════════════════════
-- 3. Memory Vectors (RAG Core)
-- ═══════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS memory_vectors (
    id BIGSERIAL PRIMARY KEY,
    memory_type VARCHAR(30),
    source_table VARCHAR(50),
    source_id BIGINT,
    category VARCHAR(50),
    title VARCHAR(300),
    content TEXT,
    embedding VECTOR(1536),
    importance INTEGER DEFAULT 3,
    content_hash VARCHAR(64),
    tags TEXT[],
    is_active BOOLEAN DEFAULT TRUE,
    access_count INTEGER DEFAULT 0,
    last_accessed_at TIMESTAMPTZ,
    source_created_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_mv_content_hash ON memory_vectors(content_hash) WHERE content_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_mv_hnsw ON memory_vectors USING hnsw (embedding vector_cosine_ops) WITH (m=32, ef_construction=64);
CREATE INDEX IF NOT EXISTS idx_mv_type ON memory_vectors(memory_type);
CREATE INDEX IF NOT EXISTS idx_mv_importance ON memory_vectors(importance DESC);
CREATE INDEX IF NOT EXISTS idx_mv_created ON memory_vectors(created_at DESC);

-- ═══════════════════════════════════════════════════════
-- 4. Embedding Queue (Async Processing)
-- ═══════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS embedding_queue (
    id BIGSERIAL PRIMARY KEY,
    source_table VARCHAR(50),
    source_id BIGINT,
    content TEXT NOT NULL,
    title VARCHAR(300),
    priority INTEGER DEFAULT 5,
    status VARCHAR(20) DEFAULT 'pending',
    attempts INTEGER DEFAULT 0,
    error_msg TEXT,
    processed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_eq_status ON embedding_queue(status, priority, created_at);

-- ═══════════════════════════════════════════════════════
-- 5. Notification Log (Audit Trail)
-- ═══════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS notification_log (
    id BIGSERIAL PRIMARY KEY,
    sent_at TIMESTAMPTZ DEFAULT NOW(),
    source VARCHAR(50) NOT NULL,
    category VARCHAR(30),
    content TEXT NOT NULL,
    channel VARCHAR(20) DEFAULT 'telegram',
    chat_id VARCHAR(50),
    success BOOLEAN DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS idx_notif_sent ON notification_log(sent_at DESC);
CREATE INDEX IF NOT EXISTS idx_notif_source ON notification_log(source);

-- ═══════════════════════════════════════════════════════
-- 6. Agent Config (Dynamic Parameters)
-- ═══════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS agent_config (
    config_key VARCHAR(100) PRIMARY KEY,
    config_value JSONB,
    updated_by VARCHAR(50),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- ═══════════════════════════════════════════════════════
-- 7. Agent State (Operational State SSOT)
-- ═══════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS agent_state (
    id BIGSERIAL PRIMARY KEY,
    entity_name VARCHAR(50) UNIQUE NOT NULL,
    state_data JSONB NOT NULL DEFAULT '{}',
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TRIGGER trg_state_updated_at BEFORE UPDATE ON agent_state
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- ═══════════════════════════════════════════════════════
-- 8. Session Context Cache
-- ═══════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS session_context_cache (
    id BIGSERIAL PRIMARY KEY,
    session_date DATE,
    context_params JSONB,
    context_md TEXT,
    token_count INTEGER,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
