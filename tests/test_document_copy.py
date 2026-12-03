from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile
import pytest
from app.services.consolidation import update_status, update_statuses, NS, REL
from conftest import headers


def sample():
    blob = BytesIO()
    ns=NS[1:-1]
    with ZipFile(blob,'w') as z:
        z.writestr("xl/workbook.xml",f'<workbook xmlns="{ns}" xmlns:r="{REL[1:REL.index("}")]}"><sheets><sheet name="Consolidação_Chamados" r:id="r1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",'<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
        texts=["LOJA","PLU","N° CHAMADO","SITUAÇÃO DO CHAMADO","PENDENTE","FINALIZADO"]
        z.writestr("xl/sharedStrings.xml","<sst>"+''.join(f'<si xmlns="{ns}"><t>{s}</t></si>' for s in texts)+"</sst>")
        header=''.join(f'<c r="{col}7" t="s"><v>{i}</v></c>' for i,col in enumerate("BDKL"))
        z.writestr("xl/worksheets/sheet1.xml",f'<worksheet><sheetData><row r="7">{header}</row><row r="8"><c r="B8"><v>2</v></c><c r="D8"><v>91</v></c><c r="K8"><v>99</v></c><c r="L8" s="8" t="s"><v>4</v></c><c r="M8"><f>1+2</f></c></row></sheetData></worksheet>')
        z.writestr("xl/styles.xml","estilos sintéticos")
    return blob


def test_only_authorized_value_changes():
    original=sample()
    record=SimpleNamespace(code="99",destination="002",status="FINALIZADO",items=[SimpleNamespace(code="91")])
    changed=update_status(original,8,record,"91")
    with ZipFile(original) as a, ZipFile(BytesIO(changed)) as b:
        assert a.namelist()==b.namelist()
        for name in a.namelist():
            expected=a.read(name)
            if name.endswith("sheet1.xml"):
                expected=expected.replace(b's="8" t="s"><v>4',b's="8" t="s"><v>5')
            assert b.read(name)==expected
    record.destination="003"
    with pytest.raises(ValueError,match="divergem"):
        update_status(original,8,record,"91")


def multirow(status_missing=False, conflict=False):
    blob=BytesIO()
    with ZipFile(sample()) as original, ZipFile(blob,"w") as copy:
        for part in original.infolist():
            content=original.read(part)
            if part.filename=="xl/sharedStrings.xml" and status_missing:
                content=content.replace(b"FINALIZADO",b"EM ANALISE")
            if part.filename=="xl/worksheets/sheet1.xml":
                first=content[content.index(b'<row r="8">'):content.index(b'</row></sheetData>')+6]
                second=first.replace(b'r="8"',b'r="9"')
                for col in b"BDKLM":
                    second=second.replace(bytes([col])+b'8"',bytes([col])+b'9"')
                second=second.replace(b'<v>91</v>',b'<v>92</v>' if not conflict else b'<v>93</v>')
                third=second.replace(b'r="9"',b'r="10"')
                for col in b"BDKLM":
                    third=third.replace(bytes([col])+b'9"',bytes([col])+b'10"')
                third=third.replace(b'<v>2</v>',b'<v>3</v>')
                content=content.replace(b'</sheetData>',second+third+b'</sheetData>')
            copy.writestr(part,content)
    return blob


@pytest.mark.parametrize("missing",[False,True])
def test_automatic_all_matching_rows_preserve_other_parts(missing):
    original=multirow(status_missing=missing)
    record=SimpleNamespace(code="99",destination="002",status="FINALIZADO",
                           items=[SimpleNamespace(code="91"),SimpleNamespace(code="92")])
    changed=update_status(original,None,record,None)
    with ZipFile(original) as a, ZipFile(BytesIO(changed)) as b:
        assert a.namelist()==b.namelist()
        for name in a.namelist():
            before=a.read(name)
            if name.endswith("sheet1.xml"):
                for n in (8,9):
                    before=before.replace(f'r="L{n}" s="8" t="s"><v>4'.encode(),
                                          f'r="L{n}" s="8" t="s"><v>{6 if missing else 5}'.encode())
            elif name=="xl/sharedStrings.xml" and missing:
                before=before.replace(b'</sst>',b'<si><t>FINALIZADO</t></si></sst>')
            assert b.read(name)==before


def test_automatic_export_rejects_unrecognized_product():
    record=SimpleNamespace(code="99",destination="002",status="FINALIZADO",
                           items=[SimpleNamespace(code="91"),SimpleNamespace(code="92")])
    with pytest.raises(ValueError,match="não consta"):
        update_status(multirow(conflict=True),None,record,None)


def multi_occurrence():
    blob=BytesIO()
    with ZipFile(multirow(status_missing=True)) as original, ZipFile(blob,"w") as copy:
        for part in original.infolist():
            content=original.read(part)
            if part.filename=="xl/worksheets/sheet1.xml":
                content=content.replace(b'<c r="K9"><v>99</v>',b'<c r="K9"><v>100</v>')
            copy.writestr(part,content)
    return blob


def test_store_statuses_update_multiple_occurrences_in_one_copy():
    original=multi_occurrence()
    records=[
        SimpleNamespace(code="99",destination="002",status="FINALIZADO",items=[SimpleNamespace(code="91")]),
        SimpleNamespace(code="100",destination="002",status="REPROVADO",items=[SimpleNamespace(code="92")]),
        SimpleNamespace(code="999",destination="002",status="CANCELADO",items=[SimpleNamespace(code="91")]),
    ]
    changed=update_statuses(original,records)
    with ZipFile(original) as a, ZipFile(BytesIO(changed)) as b:
        for name in a.namelist():
            expected=a.read(name)
            if name.endswith("sheet1.xml"):
                expected=expected.replace(b'r="L8" s="8" t="s"><v>4',b'r="L8" s="8" t="s"><v>6')
                expected=expected.replace(b'r="L9" s="8" t="s"><v>4',b'r="L9" s="8" t="s"><v>7')
            elif name=="xl/sharedStrings.xml":
                expected=expected.replace(b'</sst>',b'<si><t>FINALIZADO</t></si><si><t>REPROVADO</t></si></sst>')
            assert b.read(name)==expected


def test_store_status_export_uses_authorized_persisted_records(workspace):
    client,_=workspace
    auth=headers()
    base={"origin":"001-EXEMPLO","destination":"002-EXEMPLO","load":"",
          "reason":"FALTA","items":[{"code":"91","description":"FICTICIO","quantity":"1","package":"CX","total":None}]}
    records=[
        {**base,"code":"99","status":"FINALIZADO"},
        {**base,"code":"100","status":"REPROVADO","items":[{**base["items"][0],"code":"92"}]},
        {**base,"code":"99","destination":"003-EXEMPLO","status":"CANCELADO","items":[{**base["items"][0],"code":"92"}]},
    ]
    assert client.post("/imports/confirm",headers=auth,json=records).status_code==200
    def request(store,identity):
        return client.post("/imports/consolidation/status",headers=identity,
            data={"store":store},files={"file":("modelo.xlsx",multi_occurrence().getvalue(),"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    response=request("2",auth)
    assert response.status_code==200
    with ZipFile(BytesIO(response.content)) as z:
        sheet=z.read("xl/worksheets/sheet1.xml")
        assert b'r="L8" s="8" t="s"><v>6' in sheet
        assert b'r="L9" s="8" t="s"><v>7' in sheet
        assert b'r="L10" s="8" t="s"><v>4' in sheet
    assert request("9",auth).status_code==403
    assert request("2",headers("viewer")).status_code==403
