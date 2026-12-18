import sqlalchemy as sa
from alembic import op

revision = "001"
down_revision = None


def upgrade():
    op.create_table(
        "progress",
        sa.Column("profile", sa.String, primary_key=True),
        sa.Column("project", sa.String, primary_key=True),
        sa.Column("question", sa.String, primary_key=True),
        sa.Column("correct", sa.Boolean),
        sa.Column("star", sa.Boolean, nullable=False, server_default=sa.false()),
    )


def downgrade():
    op.drop_table("progress")
