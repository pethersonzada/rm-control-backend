from app.parser import parse

def test_synthetic_list():
    text = "90001\t001-CD EXEMPLO\t002-LOJA EXEMPLO\t100001\tManual\nFALTA\t01/01/2026 10:00:00\noperador\nEXEMPLO\tCARRETA\tEXEMPLO\tAGU. ANALISE\nCÓDIGO\nPRODUTO\n100\tPRODUTO FICTÍCIO\t2\tCX-12"
    result = parse(text)
    record = result["records"][0]
    assert record["code"] == "90001"
    assert record["reason"] == "FALTA"
    assert record["status"] == "AGU. ANALISE"
    assert record["items"][0]["quantity"] == "2"
    assert result["warnings"] == []

def test_collapsed_items():
    result = parse("90002\t001-CD EXEMPLO\t002-LOJA EXEMPLO\t100002\tManual\nSOBRA\t01/01/2026 10:00:00\nAGU. ANALISE")
    assert result["records"][0]["items"] == []
    assert result["warnings"]

def test_no_data():
    assert parse("menu")["records"] == []


def test_detail_preserves_reported_total():
    text = "90001\t001-CD EXEMPLO\t002-LOJA EXEMPLO\t100001\tManual\nFALTA\t01/01/2026 10:00:00\nAGU. ANÁLISE\nEditar\nLojas\n002-LOJA EXEMPLO\nCD Origem\n001-CD EXEMPLO\nNº Carga\n100001\nNº BDV\n123\nMotivo\nFALTA\nCOD. PRODUTO\tDES. PRODUTO\tEMBALAGEM\tQUANTIDADE\tVALOR UNITÁRIO\tVALOR TOTAL\n100\tPRODUTO FICTÍCIO\tCX-12\t1\tR$ 10,01\tR$ 120,10"
    result = parse(text)
    record = result["records"][0]
    assert not result.get("blocked")
    assert record["bdv"] == "123"
    assert record["status"] == "AGU. ANALISE"
    assert record["items"][0]["total"] == "120.10"
    assert record["items"][0]["unit_value"] == "10.01"

def test_detail_wrong_target_blocked():
    text = "90001\t001-CD EXEMPLO\t002-LOJA EXEMPLO\t100001\tManual\nFALTA\nEditar\nLojas\n002-LOJA EXEMPLO\nCD Origem\n001-CD EXEMPLO\nNº Carga\n100002\nMotivo\nFALTA"
    assert parse(text)["blocked"]


def test_official_statuses_and_generation_invoice():
    listing = "80001\t001-CD FICTÍCIO\t002-LOJA FICTÍCIA\t20001\tManual\nFALTA\t01/01/2026 10:00:00\nFINALIZADO"
    detail = "\nEditar\nLojas\n002-LOJA FICTÍCIA\nCD Origem\n001-CD FICTÍCIO\nNº Carga\n20001\nMotivo\nFALTA\nNF Geração\n00091\nCOD. PRODUTO\tDES. PRODUTO\n101\tProduto sintético\tCX-2\t2\tR$ 1,01\tR$ 3,99"
    parsed = parse(listing + detail)
    assert not parsed["blocked"]
    record = parsed["records"][0]
    assert (record["status"], record["generation_invoice"], record["items"][0]["total"]) == ("FINALIZADO", "00091", "3.99")
    assert parse(listing.replace("FINALIZADO", "AGU. CONFERÊNCIA LOJA"))["records"][0]["status"] == "AGU. CONFERENCIA LOJA"
