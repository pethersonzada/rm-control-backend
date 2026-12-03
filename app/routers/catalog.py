"""Reference data owned and explicitly reviewed by the organization administrator."""
from typing import Annotated
from fastapi import File, Form, UploadFile, APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import database
from app.models import CatalogAudit, CatalogProduct
from app.repositories.occurrences import transaction
from app.routers.stores import Admin, Principal, owner

router = APIRouter()


class Product(BaseModel):
    code: str = Field(pattern=r"^[0-9]{1,40}$")
    description: str = Field(min_length=1, max_length=500)
    category: str | None = Field(default=None, max_length=200)
    package: str | None = Field(default=None, max_length=80)
    reference: str = Field(min_length=1, max_length=200)
    active: bool = True

    @field_validator("description", "reference")
    @classmethod
    def not_blank(cls, value):
        if not value.strip():
            raise ValueError("Informe o campo.")
        return value.strip()


class Batch(BaseModel):
    products: list[Product] = Field(min_length=1, max_length=1000)
    preview: bool = True


def snapshot(row):
    return {key: getattr(row, key) for key in Product.model_fields}


@router.get("/catalog")
def products(principal: Principal, engine=Depends(database),
             search: Annotated[str, Query(max_length=100)] = "",
             code: Annotated[str | None, Query(pattern=r"^[0-9]{1,40}$")] = None,
             cursor: Annotated[int, Query(ge=0)] = 0,
             limit: Annotated[int, Query(ge=1, le=100)] = 50):
    with Session(engine) as session:
        query = select(CatalogProduct).where(CatalogProduct.organization == principal.organization,
                                             CatalogProduct.id > cursor)
        if not principal.can_delegate_admin:
            query = query.where(CatalogProduct.active.is_(True))
        if code:
            query = query.where(CatalogProduct.code == code)
        if search.strip():
            value = search.strip().lower()
            query = query.where(or_(CatalogProduct.code.contains(value, autoescape=True),
                                     func.lower(CatalogProduct.description).contains(value, autoescape=True)))
        rows = session.scalars(query.order_by(CatalogProduct.id).limit(limit + 1)).all()
        return {"products": [snapshot(row) for row in rows[:limit]],
                "next_cursor": rows[limit-1].id if len(rows) > limit else None}


def save(session, principal, data, preview):
    row = session.scalar(select(CatalogProduct).filter_by(organization=principal.organization, code=data.code))
    previous = snapshot(row) if row else None
    current = data.model_dump()
    state = "new" if row is None else "unchanged" if previous == current else "updated"
    if not preview and state != "unchanged":
        if row is None:
            row = CatalogProduct(organization=principal.organization, **current)
            session.add(row)
        else:
            for key, value in current.items():
                setattr(row, key, value)
        session.add(CatalogAudit(organization=principal.organization, actor=principal.subject, code=data.code,
                                 previous=previous, current=current))
    return state


@router.put("/admin/catalog")
def save_product(data: Product, principal: Admin, engine=Depends(database)):
    with transaction(engine) as session:
        owner(session, principal)
        save(session, principal, data, False)
        return data


@router.post("/admin/catalog/batch")
def batch(data: Batch, principal: Admin, engine=Depends(database)):
    if len({product.code for product in data.products}) != len(data.products):
        raise HTTPException(422, "PLUs duplicados no lote.")
    counts = {"new": 0, "updated": 0, "unchanged": 0}
    with transaction(engine) as session:
        owner(session, principal)
        for product in data.products:
            counts[save(session, principal, product, data.preview)] += 1
    return {"preview": data.preview, "counts": counts}


@router.post("/admin/catalog/workbook")
def catalog_workbook(principal: Admin, file: Annotated[UploadFile, File()],
                     expected: Annotated[str | None, Form(pattern=r"^[0-9a-f]{64}$")] = None,
                     engine=Depends(database)):
    from app.services.catalog_workbook import read_products
    from app.services.memberships import lock_organization
    import hashlib
    import json
    owner_scope = principal.can_delegate_admin
    if not owner_scope:
        raise HTTPException(403, "Importação restrita ao administrador responsável.")
    try:
        products = read_products(file.file)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    with transaction(engine) as session:
        owner(session, principal)
        lock_organization(session, "catalog", principal.organization)
        rows = session.scalars(select(CatalogProduct).where(CatalogProduct.organization == principal.organization).with_for_update()).all()
        by_code = {row.code: row for row in rows}
        changes = []
        signature = hashlib.sha256()
        counts = dict(new=0, updated=0, unchanged=0)
        for code, (description, category) in sorted(products.items()):
            known = by_code.get(code)
            before = snapshot(known) if known else None
            data = Product(**{**(before or {}), "code":code, "description":description,
                              "category":category or (known.category if known else None),
                              "reference":known.reference if known else "Catálogo de produtos"})
            after = data.model_dump()
            signature.update(json.dumps([before, after], sort_keys=True).encode())
            state = "new" if not known else "unchanged" if before == after else "updated"
            counts[state] += 1
            if state != "unchanged":
                changes.append((known,before,after))
        digest = signature.hexdigest()
        if expected and expected != digest:
            raise HTTPException(409, "O catálogo mudou. Revise a prévia novamente.")
        if expected:
            for row,before,after in changes:
                if row is None:
                    session.add(CatalogProduct(organization=principal.organization, **after))
                else:
                    row.description, row.category = after["description"], after["category"]
                session.add(CatalogAudit(organization=principal.organization, actor=principal.subject,
                                         code=after["code"], previous=before, current=after))
        return {"counts":counts, "snapshot":digest, "saved":bool(expected)}
