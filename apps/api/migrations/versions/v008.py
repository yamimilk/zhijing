from alembic import op

revision = "008"
down_revision = "007"


def upgrade():
    op.execute("ALTER TABLE user_projects ADD personal_models jsonb NOT NULL DEFAULT '{}'")


def downgrade():
    op.execute("ALTER TABLE user_projects DROP COLUMN personal_models")
