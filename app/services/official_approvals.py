"""A confirmação explícita de cores é independente do status de acompanhamento."""
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.config import store_key
from app.models import NativeTicket, Occurrence
from app.repositories import occurrences
from app.schemas import Identifier
from app.security import require_store
from app.services.import_preview import fingerprint
from app.services.memberships import lock_organization, reject_retired_code

class Candidate(BaseModel):
    plu: Identifier
    approval: Literal["APROVADO","REPROVADO"]

class ApprovalBatch(BaseModel):
    store: str = Field(min_length=1,max_length=200)
    code: Identifier
    candidates: list[Candidate] = Field(min_length=1,max_length=500)
    expected_snapshot: str | None = Field(default=None,pattern=r"^[a-f0-9]{64}$")
    confirm_conflicts: bool = False

def resolve(session, principal, body):
    store=store_key(body.store)
    require_store(principal,store)
    query=occurrences.scoped(principal).where(Occurrence.store==store)
    row=session.scalar(query.where(Occurrence.code==body.code).with_for_update())
    if row is None:
        linked=session.scalar(select(NativeTicket.occurrence_id).where(NativeTicket.organization==principal.organization,
             NativeTicket.store==store,NativeTicket.external_code==body.code))
        if linked is not None:
            row=session.scalar(query.where(Occurrence.id==linked).with_for_update())
    if row is None:
        raise HTTPException(404,"Chamado não encontrado na loja selecionada.")
    if len({c.plu for c in body.candidates})!=len(body.candidates):
        raise HTTPException(422,"PLUs repetidos na seleção.")
    matched=[]
    for candidate in body.candidates:
        items=[item for item in row.items if item.code==candidate.plu]
        if len(items)!=1:
            raise HTTPException(409,f"PLU {candidate.plu} não tem associação única neste chamado.")
        matched.append((items[0],candidate.approval))
    return row,matched

def preview(engine,principal,body):
    with Session(engine) as session:
        row,matched=resolve(session,principal,body)
        return {"code":body.code,"store":row.destination,"load":row.load,"status":row.status,
                "official_status":row.official_status,"snapshot":fingerprint(occurrences.serialize(row)),
                "items":[{"plu":item.code,"description":item.description,"package":item.package,
                           "previous":item.official_approval,"approval":approval} for item,approval in matched]}

def confirm(engine,principal,body):
    if body.expected_snapshot is None:
        raise HTTPException(422,"Revise a prévia antes de confirmar.")
    with occurrences.transaction(engine) as session:
        lock_organization(session,"tickets",principal.organization)
        reject_retired_code(session,principal.organization,store_key(body.store))
        row,matched=resolve(session,principal,body)
        if fingerprint(occurrences.serialize(row))!=body.expected_snapshot:
            raise HTTPException(409,"Chamado mudou depois da prévia. Analise novamente.")
        if any(i.official_approval is not None and i.official_approval!=v for i,v in matched) and not body.confirm_conflicts:
            raise HTTPException(409,"Há decisões anteriores diferentes. Confirme a substituição conscientemente.")
        changes=[]
        for item,value in matched:
            if item.official_approval!=value:
                changes.append({"plu":item.code,"embalagem":item.package,"anterior":item.official_approval,"atual":value})
                item.official_approval=value
        if changes:
            occurrences.audit(session,principal,row,"item.approval",row.status,
                              {"origem":"print_revisado","alteracoes":changes})
        return {"updated":len(changes)}
