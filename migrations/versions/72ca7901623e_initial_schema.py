"""initial schema

Revision ID: 72ca7901623e
Revises: 
Create Date: 2026-12-31 11:56:55.585818

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '72ca7901623e'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('display_name', sa.String(length=120), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_users_email'), 'users', ['email'], unique=True)
    op.create_index(op.f('ix_users_id'), 'users', ['id'], unique=False)
    op.create_table('deals',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('brand_name', sa.String(length=200), nullable=False),
    sa.Column('amount', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('draft_due_date', sa.Date(), nullable=True),
    sa.Column('feedback_due_date', sa.Date(), nullable=True),
    sa.Column('posting_due_date', sa.Date(), nullable=True),
    sa.Column('draft_link', sa.String(length=2048), nullable=True),
    sa.Column('brand_review_token', sa.String(length=64), nullable=True),
    sa.Column('payment_status', sa.String(length=20), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_deals_brand_review_token'), 'deals', ['brand_review_token'], unique=True)
    op.create_index(op.f('ix_deals_id'), 'deals', ['id'], unique=False)
    op.create_index(op.f('ix_deals_status'), 'deals', ['status'], unique=False)
    op.create_index(op.f('ix_deals_user_id'), 'deals', ['user_id'], unique=False)
    op.create_table('deal_platforms',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('deal_id', sa.Integer(), nullable=False),
    sa.Column('platform', sa.String(length=20), nullable=False),
    sa.Column('destination_url', sa.String(length=2048), nullable=True),
    sa.Column('short_code', sa.String(length=32), nullable=True),
    sa.Column('promo_code', sa.String(length=100), nullable=True),
    sa.Column('click_count', sa.Integer(), nullable=False),
    sa.Column('live_post_url', sa.String(length=2048), nullable=True),
    sa.Column('posted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('views', sa.Integer(), nullable=True),
    sa.Column('retention_pct', sa.Float(), nullable=True),
    sa.ForeignKeyConstraint(['deal_id'], ['deals.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('deal_id', 'platform', name='uq_deal_platform')
    )
    op.create_index(op.f('ix_deal_platforms_deal_id'), 'deal_platforms', ['deal_id'], unique=False)
    op.create_index(op.f('ix_deal_platforms_id'), 'deal_platforms', ['id'], unique=False)
    op.create_index(op.f('ix_deal_platforms_short_code'), 'deal_platforms', ['short_code'], unique=True)
    op.create_table('draft_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('deal_id', sa.Integer(), nullable=False),
    sa.Column('event_type', sa.String(length=30), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['deal_id'], ['deals.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_draft_events_deal_id'), 'draft_events', ['deal_id'], unique=False)
    op.create_index(op.f('ix_draft_events_id'), 'draft_events', ['id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_draft_events_id'), table_name='draft_events')
    op.drop_index(op.f('ix_draft_events_deal_id'), table_name='draft_events')
    op.drop_table('draft_events')
    op.drop_index(op.f('ix_deal_platforms_short_code'), table_name='deal_platforms')
    op.drop_index(op.f('ix_deal_platforms_id'), table_name='deal_platforms')
    op.drop_index(op.f('ix_deal_platforms_deal_id'), table_name='deal_platforms')
    op.drop_table('deal_platforms')
    op.drop_index(op.f('ix_deals_user_id'), table_name='deals')
    op.drop_index(op.f('ix_deals_status'), table_name='deals')
    op.drop_index(op.f('ix_deals_id'), table_name='deals')
    op.drop_index(op.f('ix_deals_brand_review_token'), table_name='deals')
    op.drop_table('deals')
    op.drop_index(op.f('ix_users_id'), table_name='users')
    op.drop_index(op.f('ix_users_email'), table_name='users')
    op.drop_table('users')
