from sqlalchemy import func, select
from app.models import AuditEvent
from app.parser import parse
from conftest import headers
from test_api import RECORD

TABLE = ("DATA RECEBIMENTO\tLOJA\tPLU\tN° CHAMADO\tTIPO DA DIVERGÊNCIA\tQTD DIVERGENTE\t"
         "VOLUME\tDESCRIÇÃO PRODUTO\tVALOR DA DIVERGÊNCIA\n"
         "08/01/2026\t002-EXEMPLO\t000100\t090001\tFALTA\t1,5\tCX-12\tFICTÍCIO\t-12,34\n"
         "08/01/2026\t003-EXEMPLO\t000100\t090001\tSOBRA\t2\tCX-12\tFICTÍCIO\t")

DETAIL = ("Editar\nLojas\n002-EXEMPLO\nCD Origem\n001-EXEMPLO\nNº Carga\n123\nNº BDV\n001\nMotivo\nFALTA\n"
          "COD. PRODUTO\tDES. PRODUTO\tEMBALAGEM\tQUANTIDADE\tVALOR UNITÁRIO\tVALOR TOTAL\n"
          "100\tFICTÍCIO\tCX-12\t1\tR$ 120,10\tR$ 120,10")


def test_tabular_clipboard():
    result = parse(TABLE)
    assert not result["blocked"]
    assert len(result["records"]) == 2
    assert result["records"][0]["code"] == "090001"
    assert result["records"][0]["items"][0]["code"] == "000100"
    assert result["records"][0]["items"][0]["quantity"] == "1.5"
    assert result["records"][0]["items"][0]["total"] == "-12.34"
    assert result["records"][1]["items"][0]["total"] is None
    bad = parse(TABLE + "\ninvalid\tbad")
    assert bad["blocked"] and bad["counts"]["invalid_rows"] == 1


def test_tabular_clipboard_rejects_duplicate_headers_and_conflicting_rows():
    lines = TABLE.splitlines()
    duplicated_header = lines[0] + "\tPLU"
    duplicate = parse("\n".join([duplicated_header, lines[1] + "\t000100"]))
    assert duplicate["blocked"]
    assert duplicate["records"] == []
    assert "Cabeçalhos duplicados." in duplicate["warnings"]

    # Same ticket/store with incompatible metadata must not silently overwrite.
    conflicting = lines[1].replace("FALTA", "SOBRA")
    result = parse("\n".join([lines[0], lines[1], conflicting]))
    assert result["blocked"]
    assert result["counts"]["invalid_rows"] == 1
    assert len(result["records"]) == 1
    assert result["records"][0]["reason"] == "FALTA"
    assert any("Linha 3:" in warning for warning in result["warnings"])


def test_preview_classification_and_details(workspace):
    client, _ = workspace
    auth = headers()
    def preview(text, **extra):
        return client.post("/imports/preview", json={"text": text, **extra}, headers=auth)
    first = preview(TABLE)
    assert first.status_code == 200
    result = first.json()
    assert result["comparison"]["new"] == 2
    assert client.get("/occurrences", headers=auth).json()["records"] == []
    assert client.post("/imports/confirm", headers=auth, json=result["records"]).status_code == 200
    assert preview(TABLE).json()["comparison"]["unchanged"] == 2
    changed = preview(TABLE.replace("-12,34", "-13,34")).json()
    assert changed["comparison"]["updated"] == 1
    assert client.patch("/occurrences/090001/status?store=2", headers=auth, json={"status":"APROVADO","expected_status":"DESCONHECIDO"}).status_code == 200
    assert client.post("/imports/confirm", headers=auth, json=changed["records"]).status_code == 409
    assert client.post("/imports/confirm", headers=auth, json=[RECORD]).status_code == 200
    detail = preview(DETAIL, target_code="90001", target_store="2")
    assert detail.status_code == 200
    assert not detail.json()["blocked"]
    assert detail.json()["records"][0]["bdv"] == "001"
    assert detail.json()["comparison"]["updated"] == 1
    assert client.post("/imports/preview", headers=headers("viewer"), json={"text": TABLE}).status_code == 403
    assert client.post("/imports/confirm", headers=auth, json=[{**RECORD,"destination":"003-EXEMPLO"}]).status_code == 200
    assert preview(DETAIL,target_code="90001").status_code == 409
    assert preview(DETAIL,target_code="90001",target_store="9").status_code == 403
    assert preview(DETAIL.replace("123\nNº BDV","999\nNº BDV"),target_code="90001",target_store="2").json()["blocked"]


def test_preview_snapshot_rejects_concurrent_change_without_overwriting(workspace):
    client, engine = workspace
    auth = headers()
    preview = client.post("/imports/preview", json={"text": TABLE}, headers=auth)
    assert preview.status_code == 200
    records = preview.json()["records"]
    assert all(record["expected_snapshot"] == "absent" for record in records)
    # Another operator creates one of the records after this preview.
    concurrent = {**records[0], "status": "APROVADO"}
    concurrent.pop("expected_snapshot")
    assert client.post("/imports/confirm", json=[concurrent], headers=auth).status_code == 200
    stale = client.post("/imports/confirm", json=records, headers=auth)
    assert stale.status_code == 409
    saved = client.get("/occurrences", headers=auth).json()["records"]
    assert len(saved) == 1
    assert saved[0]["status"] == "APROVADO"
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(AuditEvent)) == 1


def test_preview_snapshot_rejects_update_after_concurrent_status_change(workspace):
    client, engine = workspace
    auth = headers()
    assert client.post("/imports/confirm", json=[RECORD], headers=auth).status_code == 200
    text = TABLE.replace("090001", "90001").splitlines()
    # Preview an update of the existing ticket, with a different amount.
    preview = client.post("/imports/preview", json={"text": "\n".join(text[:2])}, headers=auth)
    assert preview.status_code == 200
    record = preview.json()["records"][0]
    assert record["expected_snapshot"] not in (None, "absent")
    assert client.patch("/occurrences/90001/status?store=2",
                        json={"status": "APROVADO", "expected_status": "AGU. ANALISE"},
                        headers=auth).status_code == 200
    stale = client.post("/imports/confirm", json=[record], headers=auth)
    assert stale.status_code == 409
    saved = client.get("/occurrences", headers=auth).json()["records"]
    assert len(saved) == 1 and saved[0]["status"] == "APROVADO"
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(AuditEvent)) == 2


def test_historical_status_reconciliation_preserves_signed_values(workspace):
    client, _ = workspace
    auth = headers()
    historical = {**RECORD, "source": "spreadsheet", "origin": "CD HISTORICO",
                  "destination": "2 - EXEMPLO", "load": "", "included_at": None,
                  "status": "AGU. ANÁLISE", "items": [
                      {**RECORD["items"][0], "package": "CX", "total": "-120.10"}
                  ]}
    assert client.post("/imports/confirm", headers=auth, json=[historical]).status_code == 200
    listing = ("90001\t001-CD EXEMPLO\t002-EXEMPLO\t123\tManual\n"
               "FALTA\t09/01/2026 10:00:00\noperador\t10/01/2026 10:00:00\n"
               "aprovador\tEXEMPLO\tTOCO\tEXEMPLO\tFINALIZADO\n"
               "CÓDIGO\nPRODUTO\n100\tPRODUTO FICTÍCIO\t1\tCX-12")
    preview = client.post("/imports/preview", headers=auth, json={"text":listing}).json()
    assert not preview["blocked"] and preview["auto_safe"]
    assert preview["comparison"]["updated"] == 1
    assert client.post("/imports/confirm", headers=auth, json=preview["records"]).status_code == 200
    record = client.get("/occurrences", headers=auth).json()["records"][0]
    assert record["status"] == "FINALIZADO"
    assert record["approved_at"] == "10/01/2026 10:00:00"
    assert len(record["items"]) == 1 and record["items"][0]["package"] == "CX"
    assert record["items"][0]["total"].rstrip("0") == "-120.1"
    assert record["origin"] == "CD HISTORICO"
    assert client.post("/imports/preview", headers=auth, json={"text":listing}).json()["comparison"]["unchanged"] == 1
    stale = listing.replace("FINALIZADO", "AGU. ANALISE")
    assert client.post("/imports/preview", headers=auth, json={"text":stale}).json()["blocked"]
    assert client.post("/imports/confirm", headers=auth, json=[{**RECORD, "status":"PENDENTE", "items":[]}]).status_code == 409


def test_historical_status_reconciliation_rejects_different_quantity(workspace):
    client, _ = workspace
    auth = headers()
    historical = {**RECORD, "source": "spreadsheet",
                  "items": [{**RECORD["items"][0], "package":"CX", "total":"-120.10"}]}
    assert client.post("/imports/confirm", headers=auth, json=[historical]).status_code == 200
    incoming = {**RECORD, "status":"FINALIZADO", "approved_at":"10/01/2026 10:00:00",
                "items":[{**RECORD["items"][0], "quantity":"2"}]}
    assert client.post("/imports/confirm", headers=auth, json=[incoming]).status_code == 409
    record = client.get("/occurrences", headers=auth).json()["records"][0]
    assert record["status"] == "AGU. ANALISE"


def test_confirm_replay_preserves_original_snapshot_after_success(workspace):
    """A retry of a completed batch must not fail because its snapshot is now stale."""
    client, engine = workspace
    auth = {**headers(), "Idempotency-Key": "snapshot-replay-regression"}
    preview = client.post("/imports/preview", json={"text": TABLE}, headers=auth)
    assert preview.status_code == 200
    records = preview.json()["records"]
    assert all(record["expected_snapshot"] == "absent" for record in records)

    first = client.post("/imports/confirm", json=records, headers=auth)
    assert first.status_code == 200
    assert first.json() == {"saved": len(records), "replayed": False}
    with engine.connect() as connection:
        audits_after_first = connection.scalar(select(func.count()).select_from(AuditEvent))

    retry = client.post("/imports/confirm", json=records, headers=auth)
    assert retry.status_code == 200
    assert retry.json() == {"saved": len(records), "replayed": True}
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(AuditEvent)) == audits_after_first

    changed = [{**records[0], "reason": "OUTRO MOTIVO"}, *records[1:]]
    conflict = client.post("/imports/confirm", json=changed, headers=auth)
    assert conflict.status_code == 409
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(AuditEvent)) == audits_after_first
