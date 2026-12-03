from typing import Annotated
import json

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile

from app import parser, spreadsheet
from app.config import Identity
from app.database import database
from app.schemas import ImportRecord, Paste, Spreadsheet
from app.security import writer
from app.services import imports, import_preview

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
    from app.services.ocr import transcribe
    if not file.size or file.size > 5_000_000:
        raise HTTPException(413, "Envie uma imagem de até 5 MB.")
    return {"text": transcribe(file.file)}


@router.post("/consolidation/status")
def consolidation_status(principal: Writer, file: Annotated[UploadFile, File()],
                         store: Annotated[str, Form(max_length=200)],
                         code: Annotated[str, Form(pattern=r"^[0-9]{1,40}$")],
                         row: Annotated[int | None, Form(ge=8, le=100_000)] = None,
                         plu: Annotated[str | None, Form(pattern=r"^[0-9]{1,40}$")] = None,
                         engine=Depends(database)):
    from sqlalchemy.orm import Session
    from fastapi.responses import Response
    from app.security import require_store
    from app.repositories.occurrences import scoped, serialize
    from app.models import Occurrence
    from app.config import store_key
    from app.services.consolidation import update_status
    require_store(principal, store)
    if not file.size or file.size > 25_000_000:
        raise HTTPException(413, "Envie uma planilha de até 25 MB.")
    with Session(engine) as session:
        match = session.scalar(scoped(principal).where(Occurrence.store==store_key(store),Occurrence.code==code))
        if match is None:
            raise HTTPException(404,"Chamado indisponível.")
        record = serialize(match)
    try:
        content=update_status(file.file,row,record,plu)
    except ValueError as error:
        raise HTTPException(422,str(error)) from None
    return Response(content,media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition":'attachment; filename="consolidacao-atualizada.xlsx"'})
