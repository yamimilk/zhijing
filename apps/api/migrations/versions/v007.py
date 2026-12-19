from alembic import op

revision = "007"
down_revision = "006"


def upgrade():
    op.execute("""CREATE INDEX attempts_schedule ON attempts (uid,pid,qid,version,id DESC)
                  INCLUDE (correct,at)""")
    op.execute("""CREATE INDEX attempts_errors ON attempts (uid,pid,id DESC) WHERE NOT correct""")


def downgrade():
    op.drop_index("attempts_errors", table_name="attempts")
    op.drop_index("attempts_schedule", table_name="attempts")
