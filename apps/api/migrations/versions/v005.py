from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    op.execute("ALTER TABLE review_questions ADD kind text NOT NULL DEFAULT 'cloze', ADD verdict jsonb")
    op.execute("""CREATE TABLE chapters (
        id text PRIMARY KEY, project_id varchar(40) REFERENCES user_projects ON DELETE CASCADE NOT NULL,
        title text NOT NULL, parent_id text REFERENCES chapters, position integer NOT NULL)""")
    op.execute("""CREATE TABLE knowledge_points (
        id text PRIMARY KEY, chapter_id text REFERENCES chapters ON DELETE CASCADE NOT NULL,
        passage_id varchar(40) REFERENCES source_passages ON DELETE CASCADE NOT NULL,
        title text NOT NULL, quote text NOT NULL, score integer NOT NULL, reason text NOT NULL,
        UNIQUE(passage_id,quote))""")
    op.execute("""CREATE TABLE learning_state (
        project_id varchar(40) PRIMARY KEY REFERENCES user_projects ON DELETE CASCADE,
        scanned jsonb NOT NULL DEFAULT '[]', resolved jsonb NOT NULL DEFAULT '[]')""")
    op.execute("""CREATE TABLE learning_jobs (
        id text PRIMARY KEY, project_id varchar(40) REFERENCES user_projects ON DELETE CASCADE NOT NULL,
        kind text NOT NULL, status text NOT NULL, created timestamptz DEFAULT now(),
        touched timestamptz DEFAULT now(), total int NOT NULL, remaining jsonb NOT NULL,
        failed int DEFAULT 0, message text DEFAULT '', attempt int DEFAULT 1)""")


def downgrade():
    op.execute("DROP TABLE learning_jobs, learning_state, knowledge_points, chapters")
    op.execute("ALTER TABLE review_questions DROP COLUMN kind, DROP COLUMN verdict")
