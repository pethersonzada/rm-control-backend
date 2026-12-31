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


def test_multiple_dsupply_screens_in_one_paste():
    def screen(code, reason, load, plu):
        return (
            f"MAX\\nHome\\n{code}\\t998-CD FLV P\\t019-BEZERROS\\t{load}\\tManual\\n"
            f"{reason}\\t31/12/2026 13:36:17\\nAGU. CONFERENCIA LOJA\\nEditar\\n"
            f"Lojas\\n019-BEZERROS\\nCD Origem\\n998-CD FLV P\\n"
            f"Nº Carga\\n{load}\\nNº BDV\\n119449\\nMotivo\\n{reason}\\n"
            "COD. PRODUTO\\tDES. PRODUTO\\tEMBALAGEM\\tQUANTIDADE\\tVALOR UNITÁRIO\\tVALOR TOTAL\\n"
            f"{plu}\\tPRODUTO FICTÍCIO\\tKG-1\\t18\\tR$ 18,39\\tR$ 331,00\\n"
        )
    result = parse(screen("65741", "SOBRA", "2051924", "17284") +
                   screen("65744", "FALTA", "2051924", "15982"))
    assert not result["blocked"], result["warnings"]
    assert [record["code"] for record in result["records"]] == ["65741", "65744"]
    assert [record["items"][0]["code"] for record in result["records"]] == ["17284", "15982"]
    assert all(record["items"][0]["total"] == "331.00" for record in result["records"])


def test_duplicate_dsupply_screen_blocks_batch():
    screen = ("MAX\\n65741\\t998-CD FLV P\\t019-BEZERROS\\t2051924\\tManual\\n"
              "SOBRA\\t31/12/2026 13:36:17\\nAGU. CONFERENCIA LOJA\\n")
    result = parse(screen + screen)
    assert result["blocked"]
    assert any("duplicado no lote" in warning for warning in result["warnings"])
