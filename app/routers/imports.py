from typing import Annotated
import json

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile

from app import parser, spreadsheet
from app.config import Identity
from app.database import database
from app.schemas import ImportRecord, Paste, Spreadsheet
from app.security import writer
from app.services import imports, import_preview, official_approvals

router = APIRouter(prefix="/imports")
Writer = Annotated[Identity, Depends(writer)]


@router.post("/preview")
def preview(body: Paste, principal: Writer, request: Request, engine=Depends(database)):
    with request.app.state.limiter.import_slot():
        result = parser.parse(body.text, body.target_code)
        if not result["records"] and body.target_code:
            seed = import_preview.detail_seed(engine, principal, body.target_code, body.target_store)
            if seed:
                result = parser.parse(body.text, body.target_code, seed)
        return import_preview.compare_preview(engine, principal, imports.check_preview(principal, result))


@router.post("/spreadsheet")
def spreadsheet_legacy(body: Spreadsheet, principal: Writer, request: Request, engine=Depends(database)):
    with request.app.state.limiter.import_slot():
        try:
            result = spreadsheet.parse_workbook(body.content_base64, body.sheet, body.skip_invalid, body.mapping)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
    return import_preview.compare_preview(engine, principal, imports.check_preview(principal, result))


@router.post("/workbook")
def workbook(
    principal: Writer, request: Request, file: Annotated[UploadFile, File()],
    sheet: Annotated[str | None, Form(max_length=31)] = None,
    skip_invalid: Annotated[bool, Form()] = False,
    engine=Depends(database),
    mapping: Annotated[str | None, Form(max_length=8000)] = None,
):
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(422, "Selecione um arquivo XLSX.")
    if not file.size or file.size > spreadsheet.MAX_FILE:
        raise HTTPException(413, "O arquivo deve ter até 21 MB.")
    with request.app.state.limiter.import_slot():
        try:
            result = spreadsheet.parse_file(file.file, sheet or None, skip_invalid, json.loads(mapping) if mapping else None)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
    return import_preview.compare_preview(engine, principal, imports.check_preview(principal, result))


@router.post("/confirm")
def confirm(
    records: list[ImportRecord], principal: Writer, request: Request, engine=Depends(database),
    idempotency_key: Annotated[str | None, Header(pattern=r"^[a-zA-Z0-9_-]{1,64}$")] = None,
):
    with request.app.state.limiter.import_slot():
        return imports.confirm(engine, principal, records, idempotency_key)


@router.post("/image")
def image_preview(principal: Writer, file: Annotated[UploadFile, File()]):
    from app.services.ocr import read_image
    if not file.size or file.size > 5_000_000:
        raise HTTPException(413, "Envie uma imagem de até 5 MB.")
    return read_image(file.file)


@router.post("/consolidation/status")
def consolidation_status(principal: Writer, file: Annotated[UploadFile, File()],
                         store: Annotated[str, Form(max_length=200)],
                         code: Annotated[str | None, Form(pattern=r"^[0-9]{1,40}$")] = None,
                         row: Annotated[int | None, Form(ge=8, le=100_000)] = None,
                         plu: Annotated[str | None, Form(pattern=r"^[0-9]{1,40}$")] = None,
                         engine=Depends(database)):
    from sqlalchemy.orm import Session
    from fastapi.responses import Response
    from app.security import require_store
    from app.repositories.occurrences import scoped, serialize
    from app.models import Occurrence
    from app.config import store_key
    from app.services.consolidation import update_status, update_statuses
    require_store(principal, store)
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(422, "Selecione um arquivo XLSX.")
    if not file.size or file.size > 21_000_000:
        raise HTTPException(413, "Envie uma planilha de até 21 MB.")
    if code is None and (row is not None or plu is not None):
        raise HTTPException(422, "A seleção manual exige um código de chamado.")
    with Session(engine) as session:
        query = scoped(principal).where(Occurrence.store==store_key(store))
        if code is not None:
            match = session.scalar(query.where(Occurrence.code==code))
            if match is None:
                raise HTTPException(404,"Chamado indisponível.")
            records = [serialize(match)]
        else:
            # The uploaded workbook determines which existing rows are actually
            # touched. Only official, non-test occurrences of the chosen store
            # can contribute; no statuses are accepted from the browser.
            matches = session.scalars(query.where(Occurrence.source!="native",
                                      Occurrence.is_test.is_not(True)).limit(10001)).all()
            if len(matches)>10000:
                raise HTTPException(422, "A loja possui mais de 10 mil chamados. Use a exportação individual.")
            records = [serialize(match) for match in matches]
    try:
        content = update_status(file.file,row,records[0],plu) if code is not None else update_statuses(file.file,records)
    except ValueError as error:
        raise HTTPException(422,str(error)) from None
    return Response(content,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition":'attachment; filename="consolidacao-atualizada.xlsx"'})


@router.post("/consolidation/plan")
@router.post("/consolidation/fill")
def institutional_consolidation(principal: Writer, request: Request, file: Annotated[UploadFile, File()],
                               store: Annotated[str, Form(max_length=200)],
                               fingerprint: Annotated[str | None, Form(pattern=r"^[a-f0-9]{64}$")] = None,
                               engine=Depends(database)):
    from sqlalchemy.orm import Session
    from fastapi.responses import Response
    from app.security import require_store
    from app.repositories.occurrences import scoped, serialize
    from app.models import Occurrence
    from app.config import store_key
    from app.services.institutional import consolidation
    from app.models import NativeTicket
    from sqlalchemy import select
    require_store(principal,store)
    validate_institutional_file(file)
    with Session(engine) as session:
        rows=session.scalars(scoped(principal).where(Occurrence.store==store_key(store),
            Occurrence.is_test.is_not(True)).order_by(Occurrence.code).limit(10001)).all()
        if len(rows)>10000:
            raise HTTPException(422,"Limite de 10 mil chamados por loja.")
        links={meta.occurrence_id:meta.external_code for meta in session.scalars(select(NativeTicket).where(
            NativeTicket.organization==principal.organization,NativeTicket.store==store_key(store)))}
        records=[]
        for row in rows:
            record=serialize(row)
            if row.source=="native":
                external=links.get(row.id)
                if not external:
                    continue
                record=record.model_copy(update={"code":external})
            records.append(record)
    try:
        if request.url.path.endswith("/plan"):
            return consolidation(file.file,records,only_preview=True)
        content=consolidation(file.file,records,expected=fingerprint)
    except ValueError as error:
        raise HTTPException(422,str(error)) from None
    return Response(content,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition":'attachment; filename="consolidacao-atualizada.xlsx"'})


def validate_institutional_file(file):
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(422,"Selecione o modelo XLSX institucional.")
    if not file.size or file.size>21_000_000:
        raise HTTPException(413,"Envie uma planilha de até 21 MB.")


@router.post("/divergence/document")
def divergence_document(principal: Writer, file: Annotated[UploadFile, File()],
                        store: Annotated[str, Form(max_length=200)],
                        code: Annotated[str, Form(pattern=r"^[0-9]{1,40}$")],
                        payload: Annotated[str, Form(max_length=24000)],
                        page: Annotated[int, Form(ge=1,le=834)] = 1,
                        engine=Depends(database)):
    from sqlalchemy.orm import Session
    from fastapi.responses import Response
    from pydantic import BaseModel, Field, ValidationError
    from app.security import require_store
    from app.repositories.occurrences import scoped, serialize
    from app.models import Occurrence
    from app.config import store_key
    from app.services.institutional import divergence
    class Quantities(BaseModel):
        expected: str = Field(max_length=80)
        received: str = Field(max_length=80)
        difference: str = Field(max_length=80)
    class Fields(BaseModel):
        store_name: str = Field(min_length=1,max_length=120)
        manager: str = Field(max_length=120)
        responsible: str = Field(max_length=120)
        supplier: str = Field(max_length=200)
        invoices: str = Field(max_length=200)
        quantities: list[Quantities] = Field(max_length=12)
    require_store(principal,store)
    validate_institutional_file(file)
    try:
        details=Fields.model_validate_json(payload).model_dump()
    except ValidationError:
        raise HTTPException(422,"Campos do formulário inválidos.") from None
    with Session(engine) as session:
        row=session.scalar(scoped(principal).where(Occurrence.store==store_key(store),Occurrence.code==code))
        if row is None:
            raise HTTPException(404,"Chamado indisponível.")
        record=serialize(row)
    try:
        content=divergence(file.file,record,details,page)
    except ValueError as error:
        raise HTTPException(422,str(error)) from None
    return Response(content,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition":'attachment; filename="divergencia.xlsx"'})

@router.post("/approvals/preview")
def approval_preview(body: official_approvals.ApprovalBatch, principal: Writer, engine=Depends(database)):
    return official_approvals.preview(engine,principal,body)


@router.post("/approvals/confirm")
def approval_confirm(body: official_approvals.ApprovalBatch, principal: Writer, engine=Depends(database)):
    return official_approvals.confirm(engine,principal,body)
