"""Persist verified access identity and reserve retired store codes."""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("rm_access_requests", sa.Column("verified_email", sa.String(320), nullable=True))
    op.add_column("rm_access_requests", sa.Column("identity_issued_at", sa.BigInteger(), nullable=True))
    op.create_table(
        "rm_retired_store_codes",
        sa.Column("organization", sa.String(80), primary_key=True),
        sa.Column("code", sa.String(200), primary_key=True),
    )


def downgrade():
    op.drop_table("rm_retired_store_codes")
    op.drop_column("rm_access_requests", "identity_issued_at")
    op.drop_column("rm_access_requests", "verified_email")
