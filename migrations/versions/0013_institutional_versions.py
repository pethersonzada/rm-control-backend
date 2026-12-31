"""Modelos XLSX versionados e documentos emitidos; não modifica registros anteriores."""
import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("rm_institutional_templates",
        sa.Column("id",sa.Integer,primary_key=True),
        sa.Column("organization",sa.String(80),nullable=False),
        sa.Column("store",sa.String(200),nullable=False),
        sa.Column("kind",sa.String(30),nullable=False),
        sa.Column("version",sa.Integer,nullable=False),
        sa.Column("label",sa.String(120),nullable=False),
        sa.Column("sha256",sa.String(64),nullable=False),
        sa.Column("policy_hash",sa.String(64),nullable=False),
        sa.Column("ranges",sa.JSON,nullable=False),
        sa.Column("content",sa.LargeBinary,nullable=False),
        sa.Column("actor",sa.String(80),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint("organization","store","kind","version",name="uq_rm_template_version"),
        sa.UniqueConstraint("organization","store","kind","sha256","policy_hash",name="uq_rm_template_content"))
    op.create_table("rm_institutional_documents",
        sa.Column("id",sa.Integer,primary_key=True),
        sa.Column("template_id",sa.Integer,sa.ForeignKey("rm_institutional_templates.id"),nullable=False),
        sa.Column("fingerprint",sa.String(64),nullable=False),
        sa.Column("sha256",sa.String(64),nullable=False),
        sa.Column("records",sa.JSON,nullable=False),
        sa.Column("content",sa.LargeBinary,nullable=False),
        sa.Column("actor",sa.String(80),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),server_default=sa.func.now(),nullable=False),
        sa.UniqueConstraint("template_id","fingerprint",name="uq_rm_document_fingerprint"))

def downgrade():
    op.drop_table("rm_institutional_documents")
    op.drop_table("rm_institutional_templates")
