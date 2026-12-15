"""Create event_vendors table

Revision ID: a4c8e91d2b30
Revises: f203d9c4460a
Create Date: 2026-12-14 22:25:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a4c8e91d2b30'
down_revision = 'f203d9c4460a'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'event_vendors',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('event_id', sa.UUID(), nullable=False),
        sa.Column('created_by_user_id', sa.UUID(), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('category', sa.String(length=100), nullable=False),
        sa.Column('contact_person', sa.String(length=150), nullable=True),
        sa.Column('email', sa.String(length=255), nullable=True),
        sa.Column('phone', sa.String(length=40), nullable=True),
        sa.Column('quoted_price', sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column('currency', sa.String(length=3), server_default='USD', nullable=False),
        sa.Column('budget_category', sa.String(length=120), nullable=True),
        sa.Column('booking_status', sa.String(length=30), server_default='not_contacted', nullable=False),
        sa.Column('notes', sa.Text(), server_default='', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "booking_status IN ('not_contacted', 'contacted', 'quotation_received', 'confirmed', 'cancelled')",
            name='ck_event_vendors_valid_status',
        ),
        sa.CheckConstraint(
            'quoted_price IS NULL OR quoted_price >= 0',
            name='ck_event_vendors_price_nonneg',
        ),
        sa.CheckConstraint(
            'char_length(currency) = 3',
            name='ck_event_vendors_currency_len',
        ),
        sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['event_id'], ['events.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('event_vendors', schema=None) as batch_op:
        batch_op.create_index('ix_event_vendors_event_id', ['event_id'], unique=False)
        batch_op.create_index('ix_event_vendors_event_category', ['event_id', 'category'], unique=False)
        batch_op.create_index('ix_event_vendors_event_status', ['event_id', 'booking_status'], unique=False)


def downgrade():
    with op.batch_alter_table('event_vendors', schema=None) as batch_op:
        batch_op.drop_index('ix_event_vendors_event_status')
        batch_op.drop_index('ix_event_vendors_event_category')
        batch_op.drop_index('ix_event_vendors_event_id')

    op.drop_table('event_vendors')
