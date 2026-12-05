"""Initial schema"""

from alembic import op
import sqlalchemy as sa


revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('collections',
        sa.Column('slug', sa.String(length=100, collation='NOCASE'), nullable=False),
        sa.Column('last_number', sa.Integer(), nullable=False),
        sa.Column('next_number', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('slug')
    )
    op.create_table('rules',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('conditions', sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sqlite_autoincrement=True,
    )
    op.create_index(op.f('ix_rules_enabled'), 'rules', ['enabled'], unique=False)
    op.create_index(op.f('ix_rules_user_id'), 'rules', ['user_id'], unique=False)
    op.create_table('gaps',
        sa.Column('collection', sa.String(length=100, collation='NOCASE'), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('retry_at', sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(['collection'], ['collections.slug']),
        sa.PrimaryKeyConstraint('collection', 'number')
    )
    op.create_index('ix_gaps_due', 'gaps', ['collection', 'retry_at'], unique=False)
    op.create_table('gifts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('collection', sa.String(length=100, collation='NOCASE'), nullable=False),
        sa.Column('title', sa.String(), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('model', sa.String(), nullable=False),
        sa.Column('model_rarity', sa.Float(), nullable=True),
        sa.Column('backdrop', sa.String(), nullable=False),
        sa.Column('backdrop_rarity', sa.Float(), nullable=True),
        sa.Column('colors', sa.JSON(), nullable=False),
        sa.Column('symbol', sa.String(), nullable=False),
        sa.Column('symbol_rarity', sa.Float(), nullable=True),
        sa.Column('owner', sa.String(), nullable=True),
        sa.Column('url', sa.String(), nullable=False),
        sa.Column('detected_at', sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(['collection'], ['collections.slug']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('collection', 'number', name='uq_gift_number')
    )
    op.create_table('deliveries',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('gift_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('available_at', sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(['gift_id'], ['gifts.id']),
        sa.PrimaryKeyConstraint('user_id', 'gift_id')
    )
    op.create_index('ix_deliveries_due', 'deliveries', ['status', 'available_at', 'gift_id'], unique=False)


def downgrade():
    op.drop_index('ix_deliveries_due', table_name='deliveries')
    op.drop_table('deliveries')
    op.drop_table('gifts')
    op.drop_index('ix_gaps_due', table_name='gaps')
    op.drop_table('gaps')
    op.drop_index(op.f('ix_rules_user_id'), table_name='rules')
    op.drop_index(op.f('ix_rules_enabled'), table_name='rules')
    op.drop_table('rules')
    op.drop_table('collections')
