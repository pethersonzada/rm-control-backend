from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, LargeBinary, Numeric, String, UniqueConstraint, false, func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


class ExactDecimal(TypeDecorator):
    impl = Numeric(24, 8)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(String(40) if dialect.name == "sqlite" else self.impl)

    def process_bind_param(self, value, dialect):
        if value is not None and dialect.name == "sqlite":
            return str(value)
        return value

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        amount = Decimal(value)
        if dialect.name == "sqlite":
            return amount
        text = format(amount, "f")
        return Decimal(text.rstrip("0").rstrip(".") if "." in text else text)


class Base(DeclarativeBase):
    pass


class Occurrence(Base):
    __tablename__ = "rm_occurrences"
    __table_args__ = (
        UniqueConstraint("organization", "store", "code", name="uq_rm_occurrence_scope"),
        Index("ix_rm_occurrence_status", "organization", "store", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    store: Mapped[str] = mapped_column(String(200))
    code: Mapped[str] = mapped_column(String(40))
    origin: Mapped[str] = mapped_column(String(200))
    destination: Mapped[str] = mapped_column(String(200))
    load: Mapped[str] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(80))
    official_status: Mapped[str | None] = mapped_column(String(80))
    included_at: Mapped[str | None] = mapped_column(String(30))
    approved_at: Mapped[str | None] = mapped_column(String(30))
    received_at: Mapped[str | None] = mapped_column(String(30))
    returned_at: Mapped[str | None] = mapped_column(String(30))
    generation_invoice: Mapped[str | None] = mapped_column(String(40))
    bdv: Mapped[str | None] = mapped_column(String(40))
    is_test: Mapped[bool | None] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(String(20))
    items: Mapped[list["OccurrenceItem"]] = relationship(cascade="all, delete-orphan", lazy="selectin", order_by="OccurrenceItem.id")
    invoices: Mapped[list["OccurrenceInvoice"]] = relationship(cascade="all, delete-orphan", lazy="selectin", order_by="OccurrenceInvoice.id")


class OccurrenceItem(Base):
    __tablename__ = "rm_occurrence_items"
    __table_args__ = (
        UniqueConstraint("occurrence_id", "code", "package", name="uq_rm_occurrence_item"),
        Index("ix_rm_items_product", "code", "occurrence_id"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    occurrence_id: Mapped[int] = mapped_column(ForeignKey("rm_occurrences.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(500))
    quantity: Mapped[Decimal] = mapped_column(ExactDecimal())
    package: Mapped[str] = mapped_column(String(80))
    total: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    unit_value: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    category: Mapped[str | None] = mapped_column(String(200))
    official_approval: Mapped[str | None] = mapped_column(String(20))


class OccurrenceInvoice(Base):
    __tablename__ = "rm_occurrence_invoices"
    __table_args__ = (UniqueConstraint("occurrence_id", "number", "series", name="uq_rm_occurrence_invoice"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    occurrence_id: Mapped[int] = mapped_column(ForeignKey("rm_occurrences.id", ondelete="CASCADE"))
    number: Mapped[str] = mapped_column(String(20))
    series: Mapped[str] = mapped_column(String(10))


class ImportBatch(Base):
    __tablename__ = "rm_import_batches"
    __table_args__ = (UniqueConstraint("organization", "subject", "key", name="uq_rm_import_batch"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    subject: Mapped[str] = mapped_column(String(80))
    key: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64))
    count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditEvent(Base):
    __tablename__ = "rm_audit_events"
    __table_args__ = (Index("ix_rm_audit_scope", "organization", "store", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    store: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(40))
    occurrence_id: Mapped[int] = mapped_column(ForeignKey("rm_occurrences.id"))
    previous_status: Mapped[str | None] = mapped_column(String(80))
    next_status: Mapped[str | None] = mapped_column(String(80))
    details: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FirebaseMembership(Base):
    __tablename__ = "rm_firebase_memberships"
    __table_args__ = (
        UniqueConstraint("project_id", "uid", name="uq_rm_firebase_uid"),
        UniqueConstraint("organization", "subject", name="uq_rm_firebase_subject"),
        CheckConstraint("role IN ('viewer', 'importer', 'admin')", name="ck_rm_firebase_role"),
        Index("ix_rm_firebase_org", "project_id", "organization", "role"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(String(100))
    uid: Mapped[str] = mapped_column(String(128))
    subject: Mapped[str] = mapped_column(String(80))
    organization: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(20))
    stores: Mapped[list[str]] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean)


    can_delegate_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class MembershipAudit(Base):
    __tablename__ = "rm_membership_audit"
    __table_args__ = (Index("ix_rm_membership_audit_org", "project_id", "organization", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(String(100))
    organization: Mapped[str] = mapped_column(String(80))
    actor: Mapped[str] = mapped_column(String(80))
    target_uid: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(40))
    previous: Mapped[dict | None] = mapped_column(JSON)
    current: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Store(Base):
    __tablename__ = "rm_stores"
    __table_args__ = (UniqueConstraint("organization", "code", name="uq_rm_store_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    code: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class RetiredStoreCode(Base):
    __tablename__ = "rm_retired_store_codes"
    organization: Mapped[str] = mapped_column(String(80), primary_key=True)
    code: Mapped[str] = mapped_column(String(200), primary_key=True)


class StoreAudit(Base):
    __tablename__ = "rm_store_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    actor: Mapped[str] = mapped_column(String(80))
    store_code: Mapped[str] = mapped_column(String(200))
    previous: Mapped[dict | None] = mapped_column(JSON)
    current: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccessRequest(Base):
    __tablename__ = "rm_access_requests"
    __table_args__ = (
        UniqueConstraint("project_id", "uid", name="uq_rm_access_request_uid"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_rm_access_request_status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(String(100))
    uid: Mapped[str] = mapped_column(String(128))
    organization: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20))
    verified_email: Mapped[str | None] = mapped_column(String(320))
    identity_issued_at: Mapped[int | None] = mapped_column(BigInteger)
    reviewer: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NativeTicket(Base):
    __tablename__ = "rm_native_tickets"
    __table_args__ = (UniqueConstraint("organization", "store", "external_code", name="uq_rm_native_external"),)
    occurrence_id: Mapped[int] = mapped_column(ForeignKey("rm_occurrences.id"), primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    store: Mapped[str] = mapped_column(String(200))
    external_code: Mapped[str | None] = mapped_column(String(40))
    revision: Mapped[int] = mapped_column(Integer, default=1)


class CatalogProduct(Base):
    __tablename__ = "rm_catalog_products"
    __table_args__ = (UniqueConstraint("organization", "code", name="uq_rm_catalog_product"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    code: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(String(500))
    category: Mapped[str | None] = mapped_column(String(200))
    package: Mapped[str | None] = mapped_column(String(80))
    reference: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(Boolean)


class CatalogAudit(Base):
    __tablename__ = "rm_catalog_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    actor: Mapped[str] = mapped_column(String(80))
    code: Mapped[str] = mapped_column(String(40))
    previous: Mapped[dict | None] = mapped_column(JSON)
    current: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupplierCheck(Base):
    __tablename__ = "rm_supplier_checks"
    __table_args__ = (
        UniqueConstraint("organization", "created_by", "request_key", name="uq_rm_supplier_check_request"),
        Index("ix_rm_supplier_checks_scope", "organization", "store", "checked_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    store: Mapped[str] = mapped_column(String(200))
    supplier_code: Mapped[str | None] = mapped_column(String(80))
    supplier_name: Mapped[str] = mapped_column(String(200))
    checker: Mapped[str] = mapped_column(String(200))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reference: Mapped[str | None] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(String(1000))
    active: Mapped[bool] = mapped_column(Boolean)
    revision: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(80))
    request_key: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SupplierCheckAudit(Base):
    __tablename__ = "rm_supplier_check_audit"
    __table_args__ = (Index("ix_rm_supplier_check_audit_check", "check_id", "id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("rm_supplier_checks.id"))
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(40))
    previous: Mapped[dict | None] = mapped_column(JSON)
    current: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OperationalPolicy(Base):
    __tablename__ = "rm_operational_policies"
    organization: Mapped[str] = mapped_column(String(80), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    days: Mapped[int] = mapped_column(Integer)
    start_field: Mapped[str] = mapped_column(String(30))
    timezone: Mapped[str] = mapped_column(String(80))
    holidays: Mapped[list[str]] = mapped_column(JSON)
    reference: Mapped[str] = mapped_column(String(500))
    revision: Mapped[int] = mapped_column(Integer)


class OperationalPolicyAudit(Base):
    __tablename__ = "rm_operational_policy_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    actor: Mapped[str] = mapped_column(String(80))
    previous: Mapped[dict | None] = mapped_column(JSON)
    current: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FinancialReview(Base):
    __tablename__ = "rm_financial_reviews"
    occurrence_id: Mapped[int] = mapped_column(ForeignKey("rm_occurrences.id"), primary_key=True)
    approved: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    recovered: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    pending: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    reference: Mapped[str] = mapped_column(String(500))
    revision: Mapped[int] = mapped_column(Integer)


class UnitReference(Base):
    __tablename__ = "rm_unit_references"
    __table_args__ = (UniqueConstraint("organization","code","package",name="uq_rm_unit_reference"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    code: Mapped[str] = mapped_column(String(40))
    package: Mapped[str] = mapped_column(String(80))
    base_unit: Mapped[str] = mapped_column(String(80))
    factor: Mapped[Decimal] = mapped_column(ExactDecimal())
    reference: Mapped[str] = mapped_column(String(500))
    active: Mapped[bool] = mapped_column(Boolean)
    revision: Mapped[int] = mapped_column(Integer)


class UnitReferenceAudit(Base):
    __tablename__ = "rm_unit_reference_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    actor: Mapped[str] = mapped_column(String(80))
    code: Mapped[str] = mapped_column(String(40))
    package: Mapped[str] = mapped_column(String(80))
    previous: Mapped[dict | None] = mapped_column(JSON)
    current: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())


class DailyReceipt(Base):
    __tablename__ = "rm_daily_receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    store: Mapped[str] = mapped_column(String(200))
    day: Mapped[str] = mapped_column(String(10))
    sequence: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON)
    creation_key: Mapped[str] = mapped_column(String(64))
    creation_hash: Mapped[str] = mapped_column(String(64))
    creator: Mapped[str] = mapped_column(String(200))
    __table_args__ = (UniqueConstraint("organization","creator","creation_key",name="uq_daily_key"),
                      Index("ix_daily_queue","organization","store","day","sequence","id"))


class DailyAudit(Base):
    __tablename__ = "rm_daily_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("rm_daily_receipts.id"))
    actor: Mapped[str] = mapped_column(String(200))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())
    previous: Mapped[dict | None] = mapped_column(JSON)
    current: Mapped[dict] = mapped_column(JSON)


class InstitutionalTemplate(Base):
    __tablename__ = "rm_institutional_templates"
    __table_args__ = (
        UniqueConstraint("organization","store","kind","version",name="uq_rm_template_version"),
        UniqueConstraint("organization","store","kind","sha256","policy_hash",name="uq_rm_template_content"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    organization: Mapped[str] = mapped_column(String(80))
    store: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30))
    version: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(120))
    sha256: Mapped[str] = mapped_column(String(64))
    policy_hash: Mapped[str] = mapped_column(String(64))
    ranges: Mapped[list[str]] = mapped_column(JSON)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    actor: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())


class InstitutionalDocument(Base):
    __tablename__ = "rm_institutional_documents"
    __table_args__ = (UniqueConstraint("template_id","fingerprint",name="uq_rm_document_fingerprint"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("rm_institutional_templates.id"))
    fingerprint: Mapped[str] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64))
    records: Mapped[list[dict]] = mapped_column(JSON)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    actor: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),server_default=func.now())
