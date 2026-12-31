"""Keep conversation provenance on chat jobs after conversation deletion.

Revision ID: 0062
Revises: 0061
"""

import sqlalchemy as sa
from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ai_jobs", sa.Column("chat_conversation_id", sa.UUID(), nullable=True))
    op.add_column("ai_jobs", sa.Column("chat_deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_ai_jobs_chat_conversation", "ai_jobs", ["organization_id", "chat_conversation_id"])
    # A caller-supplied job key alone is insufficient provenance. Require
    # the persisted assistant turn, its originating user turn and execution
    # to agree, with the same owner and tenant as the conversation.
    op.execute(sa.text("""
        WITH verified AS (
            SELECT job.id AS job_id,
                   CAST(min(CAST(convo.id AS text)) AS uuid) AS conversation_id
            FROM conversation_messages AS answer
            JOIN conversation_messages AS question
              ON question.id = answer.answers_message_id
             AND question.role = 'user'
             AND question.conversation_id = answer.conversation_id
             AND question.organization_id = answer.organization_id
            JOIN conversations AS convo
              ON convo.id = answer.conversation_id
             AND convo.organization_id = answer.organization_id
            JOIN ai_executions AS execution
              ON execution.id = answer.ai_execution_id
             AND execution.organization_id = convo.organization_id
             AND execution.parent_type = 'ai_job'
            JOIN ai_jobs AS job
              ON job.id = execution.ai_job_id
             AND job.organization_id = convo.organization_id
             AND job.created_by_user_id = convo.user_id
             AND job.stage = 'chat'
             AND job.job_key = 'chat-' || CAST(question.id AS text)
            WHERE answer.role = 'assistant'
              AND answer.grounding ->> 'ai_job_key' = job.job_key
            GROUP BY job.id
            HAVING count(DISTINCT convo.id) = 1
        )
        UPDATE ai_jobs AS job
           SET chat_conversation_id = verified.conversation_id
          FROM verified
         WHERE job.id = verified.job_id
    """))


def downgrade() -> None:
    op.drop_index("ix_ai_jobs_chat_conversation", table_name="ai_jobs")
    op.drop_column("ai_jobs", "chat_deleted_at")
    op.drop_column("ai_jobs", "chat_conversation_id")
