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


def test_daily_filters_cancellation_history_and_isolation(workspace):
    client,_=workspace
    data=dict(day="2026-01-12",store="2",sequence=1,supplier="Fornecedor Alfa",status="AGUARDANDO",
              scheduled_time="08:00",check_in="08:15",conference_started="08:30",checker="Pessoa QA",
              delay_reason="Atraso sintético")
    auth={**headers(),"Idempotency-Key":"fila-fase2-a"}
    row=client.post("/receipts",json=data,headers=auth)
    assert row.status_code==200
    first=row.json()
    second=client.post("/receipts",json={**data,"day":"2026-01-13"},headers={**headers(),"Idempotency-Key":"fila-fase2-b"})
    assert second.status_code==200 and second.json()["id"]!=first["id"]
    path=f"/receipts/{first['id']}?revision=1"
    assert client.put(path,json={**data,"status":"CANCELADO"},headers=auth).status_code==422
    assert client.put(path,json={**data,"status":"CANCELADO","reason":"Cancelamento QA"},headers=auth).status_code==200
    query="/receipts?store=2&day=2026-01-13&from_day=2026-01-12&supplier=Alfa&checker=Pessoa"
    result=client.get(query,headers=auth).json()
    assert len(result["records"])==2
    assert result["counts"]=={"AGUARDANDO":1,"RECEBIDO":0,"NAO_RECEBIDO":0,"CANCELADO":1}
    assert client.get(query+"&offset=100",headers=auth).json()["counts"]==result["counts"]
    assert client.get(query.replace("supplier=Alfa","supplier=Beta"),headers=auth).json()["records"]==[]
    history=f"/receipts/{first['id']}/history?store=2"
    events=client.get(history,headers=auth).json()["events"]
    assert len(events)==2 and events[0]["previous"]["status"]=="AGUARDANDO"
    assert events[0]["current"]["reason"]=="Cancelamento QA"
    assert client.get(history,headers=headers("other")).status_code==404
    assert client.get(history.replace("store=2","store=3"),headers=headers("viewer")).status_code==403
    assert client.get(query.replace("store=2","store=3"),headers=headers("viewer")).status_code==403
    assert client.put(path,json=data,headers=headers("viewer")).status_code==403
    from io import BytesIO
    from openpyxl import load_workbook
    xlsx=client.get(query.replace("/receipts?","/receipts/gerencial.xlsx?"),headers=auth)
    rows=list(load_workbook(BytesIO(xlsx.content),read_only=True).active.values)
    assert len(rows)==3 and rows[0][-3:]==("Horário programado","Início da conferência","Motivo do atraso")
    assert rows[1][-1]=="Atraso sintético"


def test_daily_concurrent_revision_and_invalid_completion(workspace):
    from concurrent.futures import ThreadPoolExecutor
    client,_=workspace
    data=dict(day="2026-01-12",store="2",sequence=1,supplier="QA",status="AGUARDANDO")
    auth={**headers(),"Idempotency-Key":"rc1-receipt"}
    assert client.post("/receipts",json={**data,"finished":"09:00"},headers=auth).status_code==422
    row=client.post("/receipts",json=data,headers=auth).json()
    path=f"/receipts/{row['id']}?revision=1"
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes=list(pool.map(lambda note:client.put(path,json={**data,"status":"RECEBIDO","notes":note},headers=auth).status_code,["A","B"]))
    assert sorted(codes)==[200,409]
    path=f"/receipts/{row['id']}?revision=2"
    assert client.put(path,json=data,headers=auth).status_code==422
    assert client.put(path,json={**data,"reason":"Correção QA"},headers=auth).status_code==200
