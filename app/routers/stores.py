from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Identity, store_key
from app.database import database
from app.models import AccessRequest, FirebaseMembership, NativeTicket, Occurrence, RetiredStoreCode, Store, StoreAudit, DailyReceipt, SupplierCheck, InstitutionalTemplate
from app.repositories.occurrences import transaction
from app.routers.admin import administrator
from app.security import current_identity
from app.services.memberships import audit, lock_organization, reject_retired_code, snapshot

router = APIRouter()
Principal = Annotated[Identity, Depends(current_identity)]
Admin = Annotated[Identity, Depends(administrator)]


def store_data(row):
    return {"code": row.code, "name": row.name, "active": row.active}


def owner(session, principal):
    lock_organization(session, principal.firebase_project, principal.organization)
    member = session.scalar(select(FirebaseMembership).filter_by(
        project_id=principal.firebase_project, uid=principal.firebase_uid,
        organization=principal.organization, active=True, role="admin", can_delegate_admin=True,
    ))
    if member is None:
        raise HTTPException(403, "Somente o administrador responsável pode gerenciar lojas e solicitações.")
    return member


@router.get("/stores")
def stores(principal: Principal, engine=Depends(database)):
    with Session(engine) as session:
        query = select(Store).where(Store.organization == principal.organization)
        if not principal.can_delegate_admin:
            query = query.where(Store.code.in_(principal.stores), Store.active.is_(True))
        rows = {row.code: store_data(row) for row in session.scalars(query)}
        for code in principal.stores:
            rows.setdefault(code, {"code": code, "name": f"Loja {code}", "active": True})
        return [rows[code] for code in sorted(rows)]


class StoreInput(BaseModel):
    code: str = Field(pattern=r"^[0-9]{1,12}$")
    previous_code: str | None = Field(default=None, min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    active: bool = True
    create_only: bool = False


@router.put("/admin/stores")
def save_store(data: StoreInput, principal: Admin, engine=Depends(database)):
    code, name = store_key(data.code), data.name.strip()
    if not name:
        raise HTTPException(422, "Nome obrigatório.")
    with transaction(engine) as session:
        actor = owner(session, principal)
        organization = principal.organization
        lock_organization(session, "tickets", organization)
        lock_organization(session, "supplier-checks", organization)
        original = store_key(data.previous_code) if data.previous_code is not None else code
        reject_retired_code(session, organization, original)
        if code != original:
            reject_retired_code(session, organization, code)
        row = session.scalar(select(Store).filter_by(organization=organization, code=original))
        if data.create_only and (row is not None or original in actor.stores):
            raise HTTPException(409, "Já existe uma loja com esse código. Use Editar na lista.")
        if data.previous_code is not None and row is None and original not in actor.stores:
            raise HTTPException(404, "Loja não encontrada. Atualize a lista.")
        previous = store_data(row) if row else (
            {"code": original, "name": f"Loja {original}", "active": True} if original in actor.stores else None
        )
        if code != original:
            members = list(session.scalars(select(FirebaseMembership).filter_by(organization=organization).with_for_update()))
            occupied = session.scalar(select(Store.id).filter_by(organization=organization, code=code))
            has_data = any(session.scalar(select(model.id if model is not NativeTicket else model.occurrence_id)
                .filter_by(organization=organization, store=code).limit(1)) is not None
                for model in (Occurrence, NativeTicket, SupplierCheck, DailyReceipt, InstitutionalTemplate))
            if occupied is not None or has_data or any(code in member.stores for member in members):
                raise HTTPException(409, "Este código já pertence a outra loja.")
            session.execute(update(Occurrence).filter_by(organization=organization, store=original)
                            .values(store=code, destination=code))
            for model in (NativeTicket, SupplierCheck, DailyReceipt, InstitutionalTemplate):
                session.execute(update(model).filter_by(organization=organization, store=original).values(store=code))
            for member in members:
                if original in member.stores:
                    before = snapshot(member)
                    member.stores = sorted((set(member.stores) - {original}) | {code})
                    audit(session, member, actor.subject, "store.code.changed", before)
            session.add(RetiredStoreCode(organization=organization, code=original))
        if row is None:
            row = Store(organization=organization, code=code, name=name, active=data.active)
            session.add(row)
        else:
            row.code, row.name, row.active = code, name, data.active
        if code not in actor.stores:
            before = snapshot(actor)
            actor.stores = sorted(set(actor.stores) | {code})
            audit(session, actor, actor.subject, "owner.store.add", before)
        current = store_data(row)
        if previous != current:
            session.add(StoreAudit(organization=principal.organization, actor=actor.subject,
                                   store_code=code, previous=previous, current=current))
        return current


@router.post("/access/request")
def request_access(principal: Principal, engine=Depends(database)):
    if not principal.firebase_uid or not principal.firebase_project:
        raise HTTPException(403, "Acesso Firebase necessário.")
    project, uid = principal.firebase_project, principal.firebase_uid
    with transaction(engine) as session:
        organizations = set(session.scalars(select(FirebaseMembership.organization).where(
            FirebaseMembership.project_id == project, FirebaseMembership.active.is_(True),
            FirebaseMembership.can_delegate_admin.is_(True), FirebaseMembership.role == "admin",
        )))
        if len(organizations) != 1:
            raise HTTPException(409, "Solicite acesso diretamente ao responsável da organização.")
        organization = next(iter(organizations))
        lock_organization(session, project, organization)
        known = session.scalar(select(FirebaseMembership).filter_by(project_id=project, uid=uid))
        if known:
            return {"status": "approved" if known.active else "rejected"}
        row = session.scalar(select(AccessRequest).filter_by(project_id=project, uid=uid))
        if row is None:
            row = AccessRequest(project_id=project, organization=organization, uid=uid, status="pending")
            session.add(row)
        if row.organization != organization:
            raise HTTPException(409, "Solicite acesso diretamente ao responsável da organização.")
        issued_at = principal.identity_issued_at
        if row.status == "pending" and issued_at is not None and (
            row.identity_issued_at is None or issued_at > row.identity_issued_at
            or (issued_at == row.identity_issued_at and principal.verified_email)
        ):
            row.verified_email = principal.verified_email
            row.identity_issued_at = issued_at
        return {"status": row.status}


@router.get("/admin/access-requests")
def requests(principal: Admin, engine=Depends(database)):
    with transaction(engine) as session:
        owner(session, principal)
        rows = session.scalars(select(AccessRequest).filter_by(
            project_id=principal.firebase_project, organization=principal.organization, status="pending",
        ).order_by(AccessRequest.id).limit(500))
        return [{"uid": row.uid, "email": row.verified_email, "status": row.status, "created_at": row.created_at.isoformat()} for row in rows]


@router.post("/admin/access-requests/{uid}/reject")
def reject(uid: str, principal: Admin, engine=Depends(database)):
    with transaction(engine) as session:
        actor = owner(session, principal)
        row = session.scalar(select(AccessRequest).filter_by(
            project_id=principal.firebase_project, organization=principal.organization, uid=uid,
        ))
        if not row or row.status != "pending":
            raise HTTPException(404, "Solicitação pendente não encontrada.")
        row.status, row.reviewer, row.reviewed_at = "rejected", actor.subject, datetime.now(timezone.utc)
        return {"status": row.status}
