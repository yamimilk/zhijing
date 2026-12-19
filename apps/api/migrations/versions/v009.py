from alembic import op

revision = "009"
down_revision = "008"


def upgrade():
    op.execute("ALTER TABLE users ADD personal_models jsonb NOT NULL DEFAULT '{}'")


def downgrade():
    op.execute("ALTER TABLE users DROP COLUMN personal_models")
