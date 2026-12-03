from io import BytesIO
from types import SimpleNamespace as S
from decimal import Decimal
from zipfile import ZipFile
import pytest
from PIL import Image, ImageDraw
from app.services.institutional import consolidation, divergence, COLUMNS, FORM_ANCHORS, FORM, NS, REL
from app.services.ocr import approval_candidates

def fixture(form=False):
    ns=NS[1:-1]
    name=FORM if form else "Consolidação_Chamados"
    def cell(ref,value="",formula=False):
        if formula:
            return f'<c r="{ref}" s="9"><f>1+2</f><v>3</v></c>'
        if not value:
            return f'<c r="{ref}" s="9"/>'
        return f'<c r="{ref}" s="9" t="inlineStr"><is><t>{value}</t></is></c>'
    if form:
        values={**FORM_ANCHORS,"J2":"FOR- OPE.REC- 001","H5":"LOJA ANTIGA","E5":"2","E6":"ANTIGO","H6":"ANTIGO","E8":"ANTIGO","J8":"ANTIGO"}
        for n in range(11,23):
            for c in "CEHIJK":
                values[c+str(n)]="ANTIGO" if n==12 else ""
        rows={}
        for ref,v in values.items():
            n=int(ref.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
            rows.setdefault(n,[]).append(cell(ref,v))
        merged='<mergeCells count="1"><mergeCell ref="C11:D11"/></mergeCells>'
    else:
        headers={**COLUMNS,"E":"DESCRIÇÃO PRODUTO","F":"CATEGORIA","M":"DATA RETORNO CD","N":"PRAZO X STATUS","O":"DIAS EM ABERTO"}
        rows={7:[cell(c+"7",v) for c,v in headers.items()]}
        for n in (8,9,10):
            values={"B":"002-EXEMPLO","D":"91","K":"99","L":"PENDENTE"} if n==8 else {}
            rows[n]=[cell(c+str(n),values.get(c,"")) for c in COLUMNS]+[cell(c+str(n),formula=True) for c in "EFMNO"]
        merged=""
    xml=f'<worksheet xmlns="{ns}"><sheetData>'+''.join(f'<row r="{n}">'+''.join(v)+'</row>' for n,v in sorted(rows.items()))+'</sheetData>'+merged+'</worksheet>'
    b=BytesIO()
    with ZipFile(b,"w") as z:
        z.writestr("xl/workbook.xml",f'<workbook xmlns="{ns}" xmlns:r="{REL[1:REL.index("}")]}"><sheets><sheet name="{name}" r:id="r1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",'<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml",xml)
        z.writestr("xl/styles.xml",b"synthetic")
    return b

def record(code,plu):
    return S(code=code,destination="002-EXEMPLO",origin="CD EXEMPLO",bdv="123",reason="FALTA",
             received_at="01/01/2026",status="FINALIZADO",items=[S(code=plu,description="FICTICIO",
             quantity=Decimal("2"),total=Decimal("4.25"),package="CX-2")])

def test_plan_and_fill_are_repeatable_and_keep_formulas():
    original=fixture()
    records=[record("99","91"),record("100","92")]
    plan=consolidation(original,records,only_preview=True)
    assert plan["inserted"]==1 and plan["updated"]==1
    assert [b["range"] for b in plan["blocks"]]==["L8","A9:D9","G9:L9","P9"]
    assert "-4,25" in plan["blocks"][2]["text"]
    changed=consolidation(original,records,expected=plan["fingerprint"])
    with ZipFile(original) as a,ZipFile(BytesIO(changed)) as b:
        assert all(a.read(n)==b.read(n) for n in a.namelist() if not n.endswith("sheet1.xml"))
        xml=b.read("xl/worksheets/sheet1.xml")
        assert xml.count(b"<f>1+2</f>")==15
        assert b'<c r="D9" s="9"><v>92</v></c>' in xml
    assert consolidation(BytesIO(changed),records,only_preview=True)["inserted"]==0
    with pytest.raises(ValueError,match="mudaram"):
        consolidation(original,records,expected="wrong")

def test_form_keeps_structure_and_clears_previous_items():
    original=fixture(True)
    data={"store_name":"EXEMPLO","manager":"GERENTE","responsible":"RM","supplier":"CD",
          "invoices":"123","quantities":[{"expected":"5 CX","received":"3 CX","difference":"-2 CX"}]}
    result=divergence(original,record("99","91"),data)
    with ZipFile(original) as a,ZipFile(BytesIO(result)) as b:
        assert a.read("xl/styles.xml")==b.read("xl/styles.xml")
        xml=b.read("xl/worksheets/sheet1.xml")
        assert b"ANTIGO" not in xml and b"5 CX" in xml and b"C11:D11" in xml
        assert b'<c r="K11" s="9"><v>4.25</v></c>' in xml

def test_colors_require_two_edges_and_product_row():
    image=Image.new("RGB",(1000,300),"white")
    d=ImageDraw.Draw(image)
    for y,color in [(100,"red"),(140,"green")]:
        d.rectangle((5,y-10,12,y+10),fill=color)
        d.rectangle((987,y-10,994,y+10),fill=color)
    head="level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    def word(x,y,text):
        return f"5\t1\t1\t1\t1\t1\t{x}\t{y}\t30\t10\t95\t{text}\n"
    data=head+word(350,50,"EMBALAGEM")+word(650,50,"VALOR")+word(60,95,"12345")+word(400,95,"CX-2")+word(60,135,"23456")+word(400,135,"KG-1")
    assert approval_candidates(image,data)==[{"plu":"12345","approval":"REPROVADO"},{"plu":"23456","approval":"APROVADO"}]
    d.rectangle((980,90,999,110),fill="white")
    assert approval_candidates(image,data)==[{"plu":"23456","approval":"APROVADO"}]

def test_contiguous_rows_are_copied_in_blocks():
    original=fixture()
    plan=consolidation(original,[record("100","92"),record("101","93")],only_preview=True)
    assert plan["inserted"]==2 and plan["updated"]==0
    assert [b["range"] for b in plan["blocks"]]==["A9:D10","G9:L10","P9:P10"]
    assert "\r\n" in plan["blocks"][0]["text"]

def test_status_ranges_are_grouped_without_touching_intermediate_columns():
    original=fixture()
    first=consolidation(original,[record("100","92"),record("101","93")],only_preview=True)
    updated=consolidation(original,[record("100","92"),record("101","93")],expected=first["fingerprint"])
    a=record("100","92");a.status="REPROVADO"
    b=record("101","93");b.status="REPROVADO"
    plan=consolidation(BytesIO(updated),[a,b],only_preview=True)
    assert plan["updated"]==2 and plan["blocks"]==[{"range":"L9:L10","text":"REPROVADO\r\nREPROVADO"}]
