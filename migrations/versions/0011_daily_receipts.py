"""Fila diária e histórico por recebimento."""
import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("rm_daily_receipts", sa.Column("id",sa.Integer,primary_key=True),
        sa.Column("organization",sa.String(80),nullable=False),sa.Column("store",sa.String(200),nullable=False),
        sa.Column("day",sa.String(10),nullable=False),sa.Column("sequence",sa.Integer,nullable=False),
        sa.Column("revision",sa.Integer,nullable=False),sa.Column("payload",sa.JSON,nullable=False),
        sa.Column("creator",sa.String(200),nullable=False),sa.Column("creation_key",sa.String(64),nullable=False),
        sa.Column("creation_hash",sa.String(64),nullable=False),
        sa.UniqueConstraint("organization","creator","creation_key",name="uq_daily_key"))
    op.create_index("ix_daily_queue","rm_daily_receipts",["organization","store","day","sequence","id"])
    op.create_table("rm_daily_audit",sa.Column("id",sa.Integer,primary_key=True),
        sa.Column("receipt_id",sa.Integer,sa.ForeignKey("rm_daily_receipts.id"),nullable=False),
        sa.Column("actor",sa.String(200),nullable=False),sa.Column("at",sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.Column("previous",sa.JSON),sa.Column("current",sa.JSON,nullable=False))

def downgrade():
    op.drop_table("rm_daily_audit")
    op.drop_table("rm_daily_receipts")
