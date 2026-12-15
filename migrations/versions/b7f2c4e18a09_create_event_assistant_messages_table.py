"""Create event_assistant_messages table

Revision ID: b7f2c4e18a09
Revises: a4c8e91d2b30
Create Date: 2026-12-14 22:32:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'b7f2c4e18a09'
down_revision = 'a4c8e91d2b30'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'event_assistant_messages',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('event_id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('role', sa.String(length=20), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('response_type', sa.String(length=30), server_default='informational', nullable=False),
        sa.Column('data_references', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('assumptions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('proposed_action', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("role IN ('user', 'assistant')", name='ck_assistant_msgs_valid_role'),
        sa.CheckConstraint(
            "response_type IN ('informational', 'recommendation', 'action_proposal')",
            name='ck_assistant_msgs_valid_type',
        ),
        sa.ForeignKeyConstraint(['event_id'], ['events.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('event_assistant_messages', schema=None) as batch_op:
        batch_op.create_index(
            'ix_assistant_msgs_event_user_created',
            ['event_id', 'user_id', 'created_at'],
            unique=False,
        )


def downgrade():
    with op.batch_alter_table('event_assistant_messages', schema=None) as batch_op:
        batch_op.drop_index('ix_assistant_msgs_event_user_created')

    op.drop_table('event_assistant_messages')
