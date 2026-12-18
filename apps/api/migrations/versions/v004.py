import sqlalchemy as sa
from alembic import op

revision = "004"
down_revision = "003"


def upgrade():
    op.create_table(
        "source_documents",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("user_id", sa.String(40), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(40), sa.ForeignKey("user_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(200), nullable=False),
        sa.Column("file_ext", sa.String(16), nullable=False),
        sa.Column("file_hash", sa.String(64), nullable=False),
        sa.Column("byte_size", sa.Integer, nullable=False),
        sa.Column("storage_relpath", sa.String(256), nullable=False),
        sa.Column("parser_version", sa.String(32), nullable=False, server_default="local-v1"),
        sa.Column("parse_status", sa.String(24), nullable=False),
        sa.Column("parse_error", sa.String(500), nullable=False, server_default=""),
        sa.Column("passage_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "project_id", "file_hash", name="uq_source_documents_project_hash"),
    )
    op.create_index("ix_source_documents_user_project", "source_documents", ["user_id", "project_id"])
    op.add_column(
        "source_passages",
        sa.Column("document_id", sa.String(40), sa.ForeignKey("source_documents.id", ondelete="CASCADE")),
    )
    op.create_index("ix_source_passages_document_id", "source_passages", ["document_id"])


def downgrade():
    op.drop_index("ix_source_passages_document_id", table_name="source_passages")
    op.drop_column("source_passages", "document_id")
    op.drop_index("ix_source_documents_user_project", table_name="source_documents")
    op.drop_table("source_documents")
