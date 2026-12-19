from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    op.execute("ALTER TABLE user_projects ADD archived boolean NOT NULL DEFAULT false")
    op.execute("""CREATE TABLE model_choices (
        uid varchar(40) PRIMARY KEY REFERENCES users ON DELETE CASCADE,
        generate text NOT NULL, review text NOT NULL)""")
    op.execute("""CREATE TABLE study_sessions (
        id text PRIMARY KEY, uid varchar(40) REFERENCES users ON DELETE CASCADE NOT NULL,
        pid text NOT NULL, mode text NOT NULL, started timestamptz NOT NULL,
        deadline timestamptz, versions jsonb NOT NULL, answers jsonb NOT NULL DEFAULT '{}',
        UNIQUE(uid,pid))""")
    op.execute("""CREATE TABLE attempts (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        uid varchar(40) REFERENCES users ON DELETE CASCADE NOT NULL,
        pid text NOT NULL, qid text NOT NULL, version int NOT NULL,
        title text NOT NULL, submitted text NOT NULL, correct boolean NOT NULL,
        seconds integer NOT NULL, mode text NOT NULL, at timestamptz NOT NULL DEFAULT now())""")
    op.execute("CREATE INDEX attempts_scope ON attempts(uid,pid,at DESC)")


def downgrade():
    op.execute("DROP TABLE attempts,study_sessions,model_choices")
    op.execute("ALTER TABLE user_projects DROP COLUMN archived")
