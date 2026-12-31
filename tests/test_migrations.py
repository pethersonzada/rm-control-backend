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


def test_upgrade_0012_to_0013_is_additive_and_preserves_legacy_contract(workspace):
    from sqlalchemy import inspect, text
    from sqlalchemy.exc import IntegrityError
    import pytest
    client,engine=workspace
    migration=Config("alembic.ini")
    command.downgrade(migration,"0012")
    with engine.begin() as c:
        c.execute(text("INSERT INTO rm_occurrences (id,organization,store,code,origin,destination,load,reason,status,source) VALUES (1,'alpha','2','00001','QA','2','1','FALTA','AGU. ANALISE','clipboard')"))
        c.execute(text("INSERT INTO rm_occurrence_items (id,occurrence_id,code,description,quantity,package,total) VALUES (1,1,'00004','QA',1.25,'CX',NULL)"))
        before=c.execute(text("SELECT id,code,status,official_status FROM rm_occurrences")).all()
    command.upgrade(migration,"0013")
    command.check(migration)
    # Reopen pooled connections after DDL on Alembic\'s separate connection.
    engine.dispose()
    inspector=inspect(engine)
    if engine.dialect.name=="postgresql":
        assert {x["name"] for x in inspector.get_unique_constraints("rm_institutional_templates")}=={"uq_rm_template_version","uq_rm_template_content"}
    else:
        # SQLite reflection may omit named constraints; inspect the actual unique indexes.
        with engine.connect() as c:
            indexes=c.execute(text("PRAGMA index_list('rm_institutional_templates')")).all()
            columns={tuple(i[2] for i in c.execute(text("PRAGMA index_info('"+index[1]+"')"))) for index in indexes if index[2]}
        assert {("organization","store","kind","version"),("organization","store","kind","sha256","policy_hash")} <= columns
    assert inspector.get_foreign_keys("rm_institutional_documents")[0]["referred_table"]=="rm_institutional_templates"
    with engine.begin() as c:
        assert c.execute(text("SELECT id,code,status,official_status FROM rm_occurrences")).all()==before
        item=c.execute(text("SELECT code,quantity,total,official_approval FROM rm_occurrence_items")).one()
        assert item[0]=="00004" and Decimal(str(item[1]))==Decimal("1.25") and item[2:] == (None,None)
        # Exercise the previous schema's write contract on the additive schema.
        c.execute(text("UPDATE rm_occurrences SET status='PENDENTE' WHERE id=1"))
    from conftest import headers
    assert client.get("/occurrences?store=2",headers=headers()).json()["records"][0]["status"]=="PENDENTE"
    if engine.dialect.name=="postgresql":
        with pytest.raises(IntegrityError):
            with engine.begin() as c:
                c.execute(text("INSERT INTO rm_institutional_documents (template_id,fingerprint,sha256,records,content,actor) VALUES (999,'a','b','[]',decode('00','hex'),'QA')"))
        # Failed write rolls back without affecting the previous records.
        with engine.connect() as c:
            assert c.execute(text("SELECT count(*) FROM rm_occurrences")).scalar()==1



def test_postgres_failed_migration_rolls_back_schema(workspace):
    from sqlalchemy import inspect, text
    from sqlalchemy.exc import ProgrammingError
    import pytest
    _,engine=workspace
    if engine.dialect.name!="postgresql":
        pytest.skip("Transactional DDL guarantee is specific to PostgreSQL.")
    migration=Config("alembic.ini")
    command.downgrade(migration,"0012")
    with engine.begin() as c:
        c.execute(text("CREATE TABLE rm_institutional_documents (collision integer)"))
    try:
        with pytest.raises(ProgrammingError):
            command.upgrade(migration,"0013")
        engine.dispose()
        assert not inspect(engine).has_table("rm_institutional_templates")
        with engine.connect() as c:
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar()=="0012"
    finally:
        with engine.begin() as c:
            c.execute(text("DROP TABLE rm_institutional_documents"))
        command.upgrade(migration,"0013")
        command.check(migration)
