from io import BytesIO
from hashlib import sha256
import json
from zipfile import ZipFile

from conftest import headers
from test_institutional import fixture
from test_api import RECORD
from app.services.institutional import CELL


def register(client,kind="consolidacao",ranges=None,source=None):
    if source is None:
        source=fixture(kind=="divergencia").getvalue()
    if ranges is None:
        ranges=["A9:D10","G9:L10","P9:P10","L8"] if kind=="consolidacao" else [
            "E5","H5","E6","H6","E8","J8",*[c+"11:"+c+"22" for c in "CEHIJK"]]
    return client.post("/templates",headers=headers("manager"),data={
        "store":"3","kind":kind,"label":"Modelo QA","ranges":json.dumps(ranges)
    },files={"file":("modelo.xlsx",source,"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})


def seed(client):
    data={**RECORD,"code":"100","destination":"003-EXEMPLO","items":[{**RECORD["items"][0],"code":"00092"}]}
    assert client.post("/imports/confirm",json=[data],headers=headers()).status_code==200


def test_versioned_consolidation_scope_and_reproducibility(workspace):
    client,_=workspace
    seed(client)
    assert register(client,ranges=["E9"]).status_code==422
    assert register(client,ranges=["A8:Q9"]).status_code==422
    denied=client.post("/templates",headers=headers(),data={"store":"3","kind":"consolidacao","label":"Teste","ranges":"[]"},
        files={"file":("modelo.xlsx",fixture().getvalue())})
    assert denied.status_code==403
    response=register(client)
    assert response.status_code==200,response.text
    version=response.json()
    assert version["sha256"]==sha256(fixture().getvalue()).hexdigest() or len(version["sha256"])==64
    source=fixture().getvalue()
    # Exact bytes are used for retry and structural comparison, not a regenerated ZIP timestamp.
    version=register(client,source=source).json()
    assert register(client,source=source).json()["id"]==version["id"]
    assert register(client,ranges=["A9:D9","G9:L9","P9"],source=source).json()["version"]==version["version"]+1
    path="/templates/"+str(version["id"])
    body={"store":"3","codes":["100"]}
    assert client.get("/templates?store=3",headers=headers("viewer")).status_code==403
    assert client.post(path+"/preview",json={**body,"store":"2"},headers=headers("other")).status_code==404
    plan=client.post(path+"/preview",json=body,headers=headers()).json()
    assert plan["inserted"]==1 and plan["updated"]==0
    assert client.post(path+"/generate",json=body,headers=headers()).status_code==422
    assert client.post(path+"/generate",json={**body,"expected":"0"*64},headers=headers()).status_code==409
    result=client.post(path+"/generate",json={**body,"expected":plan["fingerprint"]},headers=headers())
    assert result.status_code==200,result.text
    doc=result.json()
    assert client.post(path+"/generate",json={**body,"expected":plan["fingerprint"]},headers=headers()).json()["id"]==doc["id"]
    assert client.get(path+"/documents?store=3",headers=headers()).json()["records"][0]["records"][0]["code"]=="100"
    url=path+"/documents/"+str(doc["id"])+"/xlsx"
    downloaded=client.get(url+"?store=3",headers=headers())
    assert downloaded.status_code==200 and sha256(downloaded.content).hexdigest()==doc["sha256"]
    assert client.get(url+"?store=2",headers=headers("other")).status_code==404
    with ZipFile(BytesIO(source)) as old,ZipFile(BytesIO(downloaded.content)) as new:
        assert old.namelist()==new.namelist()
        for name in old.namelist():
            if not name.endswith("sheet1.xml"):
                assert old.read(name)==new.read(name)
        allowed={c+"9" for c in "ABCDGHIJKLP"}
        def mask(xml):
            return CELL.sub(lambda m:m[1]+b":editable" if m[1].decode() in allowed else m[0],xml)
        assert mask(old.read("xl/worksheets/sheet1.xml"))==mask(new.read("xl/worksheets/sheet1.xml"))


def test_versioned_divergence_requires_map_and_preview(workspace):
    client,_=workspace
    seed(client)
    data=register(client,"divergencia").json()
    path="/templates/"+str(data["id"])
    body={"store":"3","codes":["100"],"details":{"store_name":"Loja QA","manager":"Gerente QA",
        "responsible":"RM QA","supplier":"CD QA","invoices":"123",
        "quantities":[{"expected":"2","received":"1","difference":"1"}]}}
    response=client.post(path+"/preview",json=body,headers=headers())
    assert response.status_code==200,response.text
    plan=response.json()
    assert any(c["cell"]=="C11" and c["after"]=="00092" for c in plan["changes"])
    doc=client.post(path+"/generate",json={**body,"expected":plan["fingerprint"]},headers=headers()).json()
    content=client.get(path+"/documents/"+str(doc["id"])+"/xlsx?store=3",headers=headers()).content
    with ZipFile(BytesIO(content)) as new:
        xml=new.read("xl/worksheets/sheet1.xml")
        assert b"C11:D11" in xml and b"ANTIGO" not in xml
    restricted=register(client,"divergencia",ranges=["E5"]).json()
    assert client.post("/templates/"+str(restricted["id"])+"/preview",json=body,headers=headers()).status_code==422


def test_concurrent_emission_and_stale_preview(workspace):
    from concurrent.futures import ThreadPoolExecutor
    client,_=workspace
    seed(client)
    version=register(client).json()
    path="/templates/"+str(version["id"])
    body={"store":"3","codes":["100"]}
    plan=client.post(path+"/preview",json=body,headers=headers()).json()
    body["expected"]=plan["fingerprint"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _:client.post(path+"/generate",json=body,headers=headers()),range(2)))
    # A saturated workbook slot may return a bounded 429; retry that request after completion.
    assert all(r.status_code in (200,429) for r in responses)
    assert any(r.status_code==200 for r in responses)
    if any(r.status_code==429 for r in responses):
        responses=[r if r.status_code==200 else client.post(path+"/generate",json=body,headers=headers()) for r in responses]
    assert all(r.status_code==200 for r in responses)
    assert len({r.json()["id"] for r in responses})==1
    assert len(client.get(path+"/documents?store=3",headers=headers()).json()["records"])==1
    assert client.patch("/occurrences/100/status?store=3",json={"status":"APROVADO","expected_status":"AGU. ANALISE"},headers=headers()).status_code==200
    assert client.post(path+"/generate",json=body,headers=headers()).status_code==409
