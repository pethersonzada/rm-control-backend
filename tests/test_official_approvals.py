from conftest import headers
from test_api import RECORD

def test_print_approval_is_independent_and_audited(workspace):
    client,_=workspace
    auth=headers()
    assert client.post("/imports/confirm",headers=auth,json=[RECORD]).status_code==200
    body={"store":"2","code":RECORD["code"],"candidates":[{"plu":"100","approval":"REPROVADO"}]}
    preview=client.post("/imports/approvals/preview",headers=auth,json=body).json()
    assert preview["official_status"]=="AGU. ANALISE"
    assert preview["items"][0]["previous"] is None
    assert client.post("/imports/approvals/confirm",headers=auth,json=body).status_code==422
    body["expected_snapshot"]=preview["snapshot"]
    assert client.post("/imports/approvals/confirm",headers=auth,json=body).json()["updated"]==1
    record=client.get("/occurrences",headers=auth).json()["records"][0]
    assert record["status"]=="AGU. ANALISE" and record["items"][0]["official_approval"]=="REPROVADO"
    assert client.post("/imports/confirm",headers=auth,json=[RECORD]).status_code==200
    assert client.get("/occurrences",headers=auth).json()["records"][0]["items"][0]["official_approval"]=="REPROVADO"
    history=client.get("/occurrences/"+RECORD["code"]+"/history?store=2",headers=auth).json()["events"]
    assert any(e["action"]=="item.approval" for e in history)
    assert client.post("/imports/approvals/confirm",headers=headers("viewer"),json=body).status_code==403
    assert client.post("/imports/approvals/preview",headers=auth,json={**body,"store":"9"}).status_code==403
    assert client.post("/imports/approvals/preview",headers=auth,json={**body,"candidates":[{"plu":"999","approval":"APROVADO"}]}).status_code==409
    body["candidates"][0]["approval"]="APROVADO"
    preview=client.post("/imports/approvals/preview",headers=auth,json=body).json()
    body["expected_snapshot"]=preview["snapshot"]
    assert client.post("/imports/approvals/confirm",headers=auth,json=body).status_code==409
    body["confirm_conflicts"]=True
    assert client.post("/imports/approvals/confirm",headers=auth,json=body).json()["updated"]==1
    assert client.post("/imports/approvals/confirm",headers=auth,json=body).status_code==409

def test_manual_status_does_not_change_official_status(workspace):
    client,_=workspace
    auth=headers()
    assert client.post("/imports/confirm",headers=auth,json=[RECORD]).status_code==200
    assert client.patch("/occurrences/"+RECORD["code"]+"/status?store=2",headers=auth,json={"status":"APROVADO","expected_status":"AGU. ANALISE"}).status_code==200
    record=client.get("/occurrences",headers=auth).json()["records"][0]
    assert record["status"]=="APROVADO"
    assert record["official_status"]=="AGU. ANALISE"


def test_internal_tracking_cannot_hide_regression_of_official_state(workspace):
    client,_=workspace
    auth=headers()
    official={**RECORD,"status":"FINALIZADO","approved_at":"10/01/2026 10:00:00"}
    assert client.post("/imports/confirm",headers=auth,json=[official]).status_code==200
    path="/occurrences/"+RECORD["code"]+"/status?store=2"
    assert client.patch(path,headers=auth,json={"status":"APROVADO","expected_status":"FINALIZADO"}).status_code==200
    assert client.post("/imports/confirm",headers=auth,json=[{**RECORD,"status":"APROVADO","approved_at":None}]).status_code==409
    assert client.post("/imports/confirm",headers=auth,json=[official]).status_code==200
    record=client.get("/occurrences",headers=auth).json()["records"][0]
    assert record["status"]=="APROVADO" and record["official_status"]=="FINALIZADO"
