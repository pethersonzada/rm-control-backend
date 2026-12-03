from conftest import headers


def test_daily_revision_scope_and_retry(workspace):
    client,_=workspace
    data=dict(day="2026-01-12",store="002",sequence=1,supplier="Fornecedor sintético",status="AGUARDANDO")
    auth={**headers(),"Idempotency-Key":"recebimento-um"}
    row=client.post("/receipts",json=data,headers=auth).json()
    assert row["revision"]==1
    assert client.post("/receipts",json=data,headers=auth).json()["id"]==row["id"]
    path=f"/receipts/{row['id']}?revision=1"
    assert client.put(path,json={**data,"status":"RECEBIDO"},headers=auth).json()["revision"]==2
    assert client.put(path,json=data,headers=auth).status_code==409
    assert not client.get("/receipts?day=2026-01-12&store=2",headers=headers("other")).json()["records"]
    assert client.get("/receipts?day=2026-01-12&store=9",headers=auth).status_code==403
    xlsx=client.get("/receipts/gerencial.xlsx?day=2026-01-12&store=2",headers=auth)
    from io import BytesIO
    from openpyxl import load_workbook
    assert list(load_workbook(BytesIO(xlsx.content),read_only=True).active.values)[1][3]=="Fornecedor sintético"
