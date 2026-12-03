"""Separa a evidência oficial do acompanhamento interno."""
from alembic import op
import sqlalchemy as sa

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("rm_occurrences",sa.Column("official_status",sa.String(80),nullable=True))
    op.add_column("rm_occurrence_items",sa.Column("official_approval",sa.String(20),nullable=True))

def downgrade():
    op.drop_column("rm_occurrence_items","official_approval")
    op.drop_column("rm_occurrences","official_status")
