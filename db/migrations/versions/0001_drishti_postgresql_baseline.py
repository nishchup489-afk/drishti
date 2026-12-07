"""Create the crawler and indexer tables for a standalone Drishti database."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "crawl_host",
        sa.Column("host", sa.Text(), nullable=False),
        sa.Column(
            "next_allowed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("backoff_until", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("host"),
        postgresql_with={"fillfactor": 50},
    )
    op.create_table(
        "crawl_worker",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("hostname", sa.Text(), nullable=False),
        sa.Column("pid", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_active_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("concurrency", sa.Integer(), nullable=False),
        sa.Column("batch_size", sa.Integer(), nullable=False),
        sa.Column(
            "active_targets", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "indexer_worker",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("hostname", sa.Text(), nullable=False),
        sa.Column("pid", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_batch_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("concurrency", sa.Integer(), nullable=False),
        sa.Column("batch_size", sa.Integer(), nullable=False),
        sa.Column("indexed_total", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("failed_total", sa.BigInteger(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "robots_cache",
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("raw_content", sa.Text(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "expires_at > fetched_at", name="ck_robots_cache_expiration"
        ),
        sa.PrimaryKeyConstraint("origin"),
    )
    op.create_table(
        "search_terms",
        sa.Column("term", sa.Text(), nullable=False),
        sa.Column(
            "document_frequency",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "document_frequency >= 0", name="ck_search_terms_document_frequency"
        ),
        sa.CheckConstraint(
            "length(term) BETWEEN 1 AND 128", name="ck_search_terms_length"
        ),
        sa.PrimaryKeyConstraint("term"),
        postgresql_with={"fillfactor": 70},
    )
    op.create_index(
        "ix_search_terms_trgm",
        "search_terms",
        ["term"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"term": "gin_trgm_ops"},
    )
    op.create_table(
        "source",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("allowed_hosts", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column(
            "crawl_interval_seconds",
            sa.Integer(),
            server_default=sa.text("3600"),
            nullable=False,
        ),
        sa.Column(
            "is_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('website', 'rss', 'api')", name="ck_source_kind"),
        sa.CheckConstraint(
            "crawl_interval_seconds > 0", name="ck_source_crawl_interval"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
    )
    op.create_table(
        "vocabulary_change",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("added", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("removed", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        postgresql_with={"autovacuum_vacuum_scale_factor": 0.01},
    )
    op.create_table(
        "crawl_target",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "host",
            sa.Text(),
            sa.Computed(
                "coalesce(lower(substring(normalized_url from '^[a-z]+://([^/:?#]+)')), '')",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column("fetch_url", sa.Text(), nullable=False),
        sa.Column("normalized_url", sa.Text(), nullable=False),
        sa.Column("depth", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("kind", sa.Text(), server_default=sa.text("'page'"), nullable=False),
        sa.Column(
            "state", sa.Text(), server_default=sa.text("'queued'"), nullable=False
        ),
        sa.Column(
            "priority", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "next_fetch_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("last_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("discovered_from_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('page', 'sitemap', 'rss', 'api')", name="ck_crawl_target_kind"
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'leased', 'blocked', 'disabled')",
            name="ck_crawl_target_state",
        ),
        sa.CheckConstraint("depth >= 0", name="ck_crawl_target_depth"),
        sa.CheckConstraint("failure_count >= 0", name="ck_crawl_target_failure_count"),
        sa.ForeignKeyConstraint(
            ["discovered_from_id"], ["crawl_target.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["source.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_id", "normalized_url", name="uq_crawl_target_source_url"
        ),
    )
    op.create_index(
        "ix_crawl_target_frontier",
        "crawl_target",
        ["state", "next_fetch_at", "priority"],
        unique=False,
    )
    op.create_index(
        "ix_crawl_target_host_due",
        "crawl_target",
        ["host", sa.literal_column("priority DESC"), "depth", "next_fetch_at", "id"],
        unique=False,
        postgresql_where=sa.text("state = 'queued'"),
    )
    op.create_index(
        "ix_crawl_target_lease",
        "crawl_target",
        ["lease_until"],
        unique=False,
        postgresql_where=sa.text("state = 'leased'"),
    )
    op.create_index(
        op.f("ix_crawl_target_source_id"), "crawl_target", ["source_id"], unique=False
    )
    # The scheduler joins against crawl_host. Register hosts even for direct SQL inserts.
    op.execute("""
        CREATE FUNCTION crawl_target_register_hosts() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO crawl_host (host)
            SELECT DISTINCT host FROM new_targets ORDER BY host
            ON CONFLICT (host) DO NOTHING;
            RETURN NULL;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER crawl_target_register_hosts AFTER INSERT ON crawl_target
        REFERENCING NEW TABLE AS new_targets
        FOR EACH STATEMENT EXECUTE FUNCTION crawl_target_register_hosts()
    """)
    op.create_table(
        "crawl_attempt",
        sa.Column("telemetry", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("crawl_target_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("bytes_received", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('success', 'failed', 'blocked', 'not_modified')",
            name="ck_crawl_attempt_outcome",
        ),
        sa.CheckConstraint("bytes_received >= 0", name="ck_crawl_attempt_bytes"),
        sa.CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="ck_crawl_attempt_time",
        ),
        sa.CheckConstraint(
            "http_status BETWEEN 100 AND 599", name="ck_crawl_attempt_http_status"
        ),
        sa.ForeignKeyConstraint(
            ["crawl_target_id"],
            ["crawl_target.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_crawl_attempt_started_at", "crawl_attempt", ["started_at"], unique=False
    )
    op.create_index(
        "ix_crawl_attempt_target_started",
        "crawl_attempt",
        ["crawl_target_id", "started_at"],
        unique=False,
    )
    op.create_index(
        "ix_crawl_attempt_unfinished",
        "crawl_attempt",
        ["crawl_target_id"],
        unique=False,
        postgresql_where=sa.text("finished_at IS NULL"),
    )
    op.create_table(
        "document",
        sa.Column(
            "is_available", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("unavailable_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unavailable_http_status", sa.Integer(), nullable=True),
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column("last_crawl_target_id", sa.BigInteger(), nullable=True),
        sa.Column("canonical_url", sa.Text(), nullable=False),
        sa.Column("document_type", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("author", sa.Text(), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["last_crawl_target_id"], ["crawl_target.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["source.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("canonical_url"),
    )
    op.create_index(
        "ix_document_content_hash", "document", ["content_hash"], unique=False
    )
    op.create_index(
        op.f("ix_document_last_crawl_target_id"),
        "document",
        ["last_crawl_target_id"],
        unique=False,
    )
    op.create_index(
        "ix_document_last_seen_at", "document", ["last_seen_at"], unique=False
    )
    op.create_index(
        op.f("ix_document_source_id"), "document", ["source_id"], unique=False
    )
    op.create_index(
        "ix_document_type_published",
        "document",
        ["document_type", "published_at"],
        unique=False,
    )
    op.create_table(
        "crawl_event",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("attempt_id", sa.BigInteger(), nullable=False),
        sa.Column("worker_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["attempt_id"], ["crawl_attempt.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_crawl_event_attempt_id_id",
        "crawl_event",
        ["attempt_id", "id"],
        unique=False,
    )
    op.create_index(
        "ix_crawl_event_created_at", "crawl_event", ["created_at"], unique=False
    )
    op.create_table(
        "search_index",
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=False),
        sa.Column("code_vector", postgresql.TSVECTOR(), nullable=False),
        sa.Column("indexed_hash", sa.Text(), nullable=False),
        sa.Column(
            "indexed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("category", sa.Text(), server_default="articles", nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["document.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("document_id"),
    )
    op.create_index(
        op.f("ix_search_index_category"), "search_index", ["category"], unique=False
    )
    op.create_index(
        "ix_search_index_code_vector",
        "search_index",
        ["code_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_search_index_vector",
        "search_index",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_table("search_index")
    op.drop_table("crawl_event")
    op.drop_table("document")
    op.drop_table("crawl_attempt")
    op.drop_table("crawl_target")
    op.execute("DROP FUNCTION crawl_target_register_hosts()")
    op.drop_table("vocabulary_change")
    op.drop_table("source")
    op.drop_table("search_terms")
    op.drop_table("robots_cache")
    op.drop_table("indexer_worker")
    op.drop_table("crawl_worker")
    op.drop_table("crawl_host")
    # Other applications may also use pg_trgm.
