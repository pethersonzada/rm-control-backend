from datetime import date, time
from hashlib import sha256
from typing import Annotated, Literal
from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.config import store_key
from app.models import DailyReceipt, DailyAudit, Occurrence
from app.repositories.occurrences import transaction
from app.routers.operations import Database, Principal, Writer
from app.security import require_store
from app.services.memberships import lock_organization, reject_retired_code

router = APIRouter(prefix="/receipts")

class Receipt(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True,extra="forbid")
    store: str = Field(min_length=1,max_length=200)
    day: date
    sequence: int = Field(ge=1,le=100_000)
    supplier: str = Field(min_length=1,max_length=200)
    status: Literal["AGUARDANDO","RECEBIDO","NAO_RECEBIDO","CANCELADO"]
    scheduled_time: time | None = None
    conference_started: time | None = None
    delay_reason: str | None = Field(default=None,max_length=500)
    check_in: time | None = None
    finished: time | None = None
    checker: str | None = Field(default=None,max_length=200)
    category: str | None = Field(default=None,max_length=200)
    notes: str | None = Field(default=None,max_length=1000)
    reason: str | None = Field(default=None,max_length=500)
    ticket: str | None = Field(default=None,pattern=r"^[0-9]{1,40}$")

def public(row):
    return {**row.payload,"store":row.store,"id":row.id,"revision":row.revision}

def scoped_query(principal, store, day, from_day=None, supplier="", checker=""):
    require_store(principal, store)
    start = from_day or day
    if start > day or (day - start).days > 92:
        raise HTTPException(422, "Selecione um período de até 93 dias.")
    query = select(DailyReceipt).where(
        DailyReceipt.organization == principal.organization,
        DailyReceipt.store == store_key(store),
        DailyReceipt.day >= start.isoformat(), DailyReceipt.day <= day.isoformat(),
    )
    for field, value in (("supplier", supplier), ("checker", checker)):
        if value.strip():
            query = query.where(func.lower(DailyReceipt.payload[field].as_string()).contains(value.strip().lower(), autoescape=True))
    return query

@router.get("")
def queue(principal:Principal,engine:Database,day:date,store:str,offset:Annotated[int,Query(ge=0)]=0,
          from_day:date|None=None,supplier:Annotated[str,Query(max_length=200)]="",checker:Annotated[str,Query(max_length=200)]=""):
    query = scoped_query(principal,store,day,from_day,supplier,checker)
    with Session(engine) as session:
        rows=session.scalars(query.order_by(DailyReceipt.day,DailyReceipt.sequence,DailyReceipt.id).offset(offset).limit(101)).all()
        status=DailyReceipt.payload["status"].as_string()
        counts=dict(session.execute(query.with_only_columns(status,func.count()).group_by(status)).all())
        return {"records":[public(row) for row in rows[:100]],"next":offset+100 if len(rows)>100 else None,
                "counts":{key:counts.get(key,0) for key in ("AGUARDANDO","RECEBIDO","NAO_RECEBIDO","CANCELADO")}}

@router.get("/{receipt_id}/history")
def history(receipt_id:int,principal:Principal,engine:Database,store:str,offset:Annotated[int,Query(ge=0)]=0):
    require_store(principal,store)
    with Session(engine) as session:
        row=session.scalar(select(DailyReceipt.id).filter_by(id=receipt_id,organization=principal.organization,store=store_key(store)))
        if row is None:
            raise HTTPException(404,"Recebimento indisponível.")
        events=session.scalars(select(DailyAudit).filter_by(receipt_id=row).order_by(DailyAudit.id.desc()).offset(offset).limit(101)).all()
        return {"events":[{"actor":e.actor,"at":e.at.isoformat(),"previous":e.previous,"current":e.current} for e in events[:100]],
                "next":offset+100 if len(events)>100 else None}

def validate(session,user,data,store):
    reject_retired_code(session,user.organization,store)
    if data.finished and data.status in {"AGUARDANDO","NAO_RECEBIDO"}:
        raise HTTPException(422,"Conclusão registrada é incompatível com esta situação.")
    if data.status == "CANCELADO" and not data.reason:
        raise HTTPException(422,"Informe o motivo do cancelamento.")
    if data.ticket and not session.scalar(select(Occurrence.id).filter_by(organization=user.organization,store=store,code=data.ticket)):
        raise HTTPException(422,"Chamado indisponível nesta loja.")

@router.post("")
def create(data:Receipt,principal:Writer,engine:Database,idempotency_key:Annotated[str,Header(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]):
    require_store(principal,data.store)
    store=store_key(data.store)
    digest=sha256(data.model_dump_json().encode()).hexdigest()
    with transaction(engine) as session:
        lock_organization(session,"tickets",principal.organization)
        existing=session.scalar(select(DailyReceipt).filter_by(organization=principal.organization,creator=principal.subject,creation_key=idempotency_key))
        if existing:
            if existing.store!=store or existing.creation_hash!=digest: raise HTTPException(409,"Chave usada com dados diferentes.")
            return public(existing)
        validate(session,principal,data,store)
        row=DailyReceipt(organization=principal.organization,store=store,day=data.day.isoformat(),sequence=data.sequence,revision=1,
                         payload=data.model_dump(mode="json"),creator=principal.subject,creation_key=idempotency_key,creation_hash=digest)
        session.add(row); session.flush()
        session.add(DailyAudit(receipt_id=row.id,actor=principal.subject,current=public(row)))
        return public(row)

@router.put("/{receipt_id}")
def edit(receipt_id:int,data:Receipt,revision:Annotated[int,Query(ge=1)],principal:Writer,engine:Database):
    require_store(principal,data.store)
    store=store_key(data.store)
    with transaction(engine) as session:
        lock_organization(session,"tickets",principal.organization)
        row=session.scalar(select(DailyReceipt).filter_by(id=receipt_id,organization=principal.organization,store=store).with_for_update())
        if not row: raise HTTPException(404,"Recebimento indisponível.")
        if row.revision!=revision: raise HTTPException(409,"Recebimento alterado. Atualize a fila.")
        validate(session,principal,data,store)
        before=public(row)
        if before["status"] in {"RECEBIDO","NAO_RECEBIDO","CANCELADO"} and data.status=="AGUARDANDO" and not data.reason:
            raise HTTPException(422,"Informe o motivo da reabertura.")
        row.day=data.day.isoformat(); row.sequence=data.sequence; row.payload=data.model_dump(mode="json"); row.revision+=1
        session.add(DailyAudit(receipt_id=row.id,actor=principal.subject,previous=before,current=public(row)))
        return public(row)


@router.get("/gerencial.xlsx")
def management_workbook(principal:Principal,engine:Database,day:date,store:str,from_day:date|None=None,
                        supplier:Annotated[str,Query(max_length=200)]="",checker:Annotated[str,Query(max_length=200)]=""):
    from io import BytesIO
    from fastapi.responses import Response
    from openpyxl import Workbook
    from app.routers.tickets import cell
    query=scoped_query(principal,store,day,from_day,supplier,checker)
    with Session(engine) as session:
        rows=session.scalars(query.order_by(DailyReceipt.day,DailyReceipt.sequence,DailyReceipt.id).limit(10001)).all()
        if len(rows)>10000: raise HTTPException(422,"Limite de dez mil recebimentos por exportação.")
        book=Workbook(write_only=True)
        sheet=book.create_sheet("Recebimento gerencial")
        sheet.append(["Data","Loja","Ordem","Fornecedor","Check-in","Conclusão","Conferente","Categoria","Situação","Observação","Motivo","Chamado","Horário programado","Início da conferência","Motivo do atraso"])
        for row in rows:
            r=public(row)
            sheet.append([cell(sheet,r.get(k)) for k in ("day","store","sequence","supplier","check_in","finished","checker","category","status","notes","reason","ticket","scheduled_time","conference_started","delay_reason")])
        out=BytesIO();book.save(out)
        return Response(out.getvalue(),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
