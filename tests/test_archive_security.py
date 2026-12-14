from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
import pytest
from app.spreadsheet import validate_archive
from app.services.institutional import Template, FORM
from test_institutional import fixture
from conftest import headers


def extend(source,name,data):
    out=BytesIO()
    with ZipFile(source) as old,ZipFile(out,"w",compression=ZIP_DEFLATED) as new:
        for part in old.infolist():
            new.writestr(part,old.read(part))
        new.writestr(name,data)
    out.seek(0)
    return out


@pytest.mark.parametrize("name",["../escape.xml","/absolute.xml","xl/../evil.xml","xl\\evil.xml","XL/WORKBOOK.XML"])
def test_reject_unsafe_paths_and_aliases(name):
    with ZipFile(extend(fixture(True),name,b"bad")) as archive:
        with pytest.raises(ValueError):
            Template(archive,FORM)


def test_reject_compression_bomb_and_active_parts():
    for name,content in [("xl/worksheets/extra.xml",b"A"*2_000_000),
                         ("xl/activeX/control.xml",b"active"),
                         ("_xmlsignatures/sig.xml",b"signature"),
                         ("xl/custom.rels",b'<Relationships><Relationship TargetMode="External"/></Relationships>')]:
        with ZipFile(extend(fixture(True),name,content)) as archive:
            with pytest.raises(ValueError):
                Template(archive,FORM)


def test_import_rejects_bad_archive_before_xml_parse():
    from test_workbook import workbook_bytes, ROW
    file=extend(BytesIO(workbook_bytes(ROW)),"../unsafe.xml",b"unsafe")
    with pytest.raises(ValueError):
        validate_archive(file)


def test_corrupt_registered_model_is_rejected(workspace):
    from test_template_versions import register
    client,_=workspace
    assert register(client,source=b"broken").status_code==422
    source=extend(fixture(True),"xl/worksheets/extra.xml",b"A"*2_000_000)
    assert register(client,"divergencia",source=source.getvalue()).status_code==422


def test_active_formula_rejected_and_local_formula_preserved():
    from app.services.institutional import SHEET
    source=fixture()
    with ZipFile(source) as old,ZipFile(out:=BytesIO(),"w") as new:
        for part in old.infolist():
            data=old.read(part)
            if part.filename.endswith("sheet1.xml"):
                data=data.replace(b"<f>1+2</f>",b"<f>WEBSERVICE(&quot;https://example.invalid&quot;)</f>",1)
            new.writestr(part,data)
    with ZipFile(out) as archive:
        with pytest.raises(ValueError,match="fórmula ativa"):
            Template(archive,SHEET)
    with ZipFile(fixture()) as archive:
        assert Template(archive,SHEET).value("E8")=="3"
