"""Upgrade from a populated previous revision, using only disposable test databases."""
from decimal import Decimal

from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, Table, select
from sqlalchemy.orm import Session

from app.models import Occurrence, OccurrenceItem


def test_upgrade_0011_preserves_records_and_unknown_evidence(workspace):
    _, engine = workspace
    migration = Config("alembic.ini")
    # The fixture starts from an empty, isolated head. No hosted database is touched.
    command.downgrade(migration, "0011")
    metadata = MetaData()
    occurrences = Table("rm_occurrences", metadata, autoload_with=engine)
    items = Table("rm_occurrence_items", metadata, autoload_with=engine)
    assert "official_status" not in occurrences.c
    assert "official_approval" not in items.c
    with engine.begin() as connection:
        connection.execute(occurrences.insert().values(
            id=1, organization="qa", store="2", code="00001", origin="CD TESTE",
            destination="2", load="1", reason="FALTA", status="AGU. ANALISE", source="clipboard",
            generation_invoice="000123",
        ))
        connection.execute(items.insert().values(
            id=1, occurrence_id=1, code="000045", description="PRODUTO SINTÉTICO",
            quantity="1.25" if engine.dialect.name == "sqlite" else Decimal("1.25"),
            package="CX", total=None, unit_value=None,
        ))
    command.upgrade(migration, "head")
    command.check(migration)
    with Session(engine) as session:
        occurrence = session.scalar(select(Occurrence).where(Occurrence.id == 1))
        item = session.scalar(select(OccurrenceItem).where(OccurrenceItem.id == 1))
        assert occurrence.code == "00001"
        assert occurrence.generation_invoice == "000123"
        assert occurrence.status == "AGU. ANALISE"
        assert occurrence.official_status is None
        assert item.occurrence_id == occurrence.id
        assert item.code == "000045"
        assert item.quantity == Decimal("1.25")
        assert item.total is None
        assert item.official_approval is None
