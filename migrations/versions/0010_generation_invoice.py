"""Preserva a nota de geração separada das notas fiscais com série."""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("rm_occurrences", sa.Column("generation_invoice", sa.String(40), nullable=True))

def downgrade():
    op.drop_column("rm_occurrences", "generation_invoice")
