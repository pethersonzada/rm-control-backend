"""Registro imutável de versões XLSX e emissão a partir de registros persistidos."""
from hashlib import sha256
from io import BytesIO
import json
import os
import re
from typing import Annotated, Literal
from zipfile import ZipFile, BadZipFile

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from openpyxl.utils.cell import get_column_letter, range_boundaries
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import store_key
from app.models import InstitutionalTemplate, InstitutionalDocument, NativeTicket, Occurrence
from app.repositories.occurrences import scoped, serialize, transaction
from app.routers.operations import Database, Principal, Writer
from app.security import require_store
from app.services import institutional as xlsx
from app.services.import_preview import fingerprint
from app.services.memberships import lock_organization, reject_retired_code

router = APIRouter(prefix="/templates")
Kind = Literal["consolidacao","divergencia"]
MAX_FILE = 5_000_000
def bounded_setting(name,default,ceiling):
    try:
        value=int(os.getenv(name,str(default)))
    except ValueError:
        raise RuntimeError(f"Configuração inválida: {name}") from None
    if not 1<=value<=ceiling:
        raise RuntimeError(f"Configuração fora dos limites: {name}")
    return value

MAX_STORAGE = bounded_setting("RM_TEMPLATE_STORAGE_BYTES",30_000_000,100_000_000)
MAX_CELLS = 50_000
MAX_VERSIONS = bounded_setting("RM_TEMPLATE_MAX_VERSIONS",20,50)
MAX_DOCUMENTS = bounded_setting("RM_TEMPLATE_MAX_DOCUMENTS",200,1000)
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORM_CELLS = {"E5","H5","E6","H6","E8","J8"} | {c+str(n) for n in range(11,23) for c in "CEHIJK"}


def digest(value):
    return sha256(value).hexdigest()


def json_digest(value):
    return digest(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())


def metadata(row):
    return {"id":row.id,"store":row.store,"kind":row.kind,"version":row.version,"label":row.label,
            "sha256":row.sha256,"policy_hash":row.policy_hash,"ranges":row.ranges,
            "actor":row.actor,"created_at":row.created_at.isoformat()}


def document_metadata(row):
    return {"id":row.id,"template_id":row.template_id,"fingerprint":row.fingerprint,
            "sha256":row.sha256,"records":row.records,"actor":row.actor,"created_at":row.created_at.isoformat()}


def expand(ranges,kind):
    if not isinstance(ranges,list) or not 1<=len(ranges)<=200 or any(
        not isinstance(r,str) or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,5}(?::[A-Z]{1,3}[1-9][0-9]{0,5})?",r) for r in ranges):
        raise ValueError("Informe de um a 200 intervalos XLSX explícitos.")
    allowed=set()
    for entry in ranges:
        left,top,right,bottom=range_boundaries(entry)
        if left>right or top>bottom or bottom>100000 or (right-left+1)*(bottom-top+1)>MAX_CELLS:
            raise ValueError("Intervalo inválido ou excessivo.")
        for col in range(left,right+1):
            name=get_column_letter(col)
            if kind=="consolidacao" and (name not in xlsx.COLUMNS or top<8):
                raise ValueError("Intervalo inclui cabeçalhos ou colunas calculadas.")
            for row in range(top,bottom+1):
                ref=name+str(row)
                if kind=="divergencia" and ref not in FORM_CELLS:
                    raise ValueError("Intervalo fora dos campos de divergência.")
                allowed.add(ref)
                if len(allowed)>MAX_CELLS:
                    raise ValueError("Mapa excede 50 mil células.")
    return allowed


def validate_model(content,kind,ranges):
    allowed=expand(ranges,kind)
    try:
        with ZipFile(BytesIO(content)) as z:
            tab=xlsx.Template(z,xlsx.SHEET if kind=="consolidacao" else xlsx.FORM).begin(allowed)
            xlsx.check_layout(tab,kind)
            for part in z.namelist():
                if part.startswith("xl/externalLinks/") or part.lower().endswith(".bin"):
                    raise ValueError("Modelo com vínculos externos ou conteúdo ativo não suportado.")
                if part.endswith(".rels") and any(e.get("TargetMode")=="External" for e in ET.fromstring(z.read(part))):
                    raise ValueError("Modelo com relacionamentos externos não suportado.")
            if any(not tab.editable(ref) for ref in allowed):
                raise ValueError("O mapa contém células inexistentes, calculadas ou mescladas fora da âncora.")
    except (BadZipFile,KeyError,ET.ParseError,DefusedXmlException,OSError) as error:
        raise ValueError("Modelo XLSX incompatível.") from error
    return allowed


def model_for(session,principal,template_id,store):
    require_store(principal,store)
    row=session.scalar(select(InstitutionalTemplate).filter_by(
        id=template_id,organization=principal.organization,store=store_key(store)))
    if row is None:
        raise HTTPException(404,"Modelo indisponível nesta loja.")
    return row


def remaining_storage(session,organization):
    sources=session.scalar(select(func.coalesce(func.sum(func.length(InstitutionalTemplate.content)),0))
                           .where(InstitutionalTemplate.organization==organization))
    documents=session.scalar(select(func.coalesce(func.sum(func.length(InstitutionalDocument.content)),0))
        .join(InstitutionalTemplate,InstitutionalDocument.template_id==InstitutionalTemplate.id)
        .where(InstitutionalTemplate.organization==organization))
    return MAX_STORAGE-int(sources)-int(documents)


@router.get("")
def models(principal:Principal,engine:Database,store:Annotated[str,Query(max_length=200)]):
    require_store(principal,store)
    with Session(engine) as session:
        rows=session.scalars(select(InstitutionalTemplate).filter_by(organization=principal.organization,store=store_key(store))
                             .order_by(InstitutionalTemplate.kind,InstitutionalTemplate.version.desc())).all()
        return [metadata(row) for row in rows]


@router.post("")
def register(principal:Writer,engine:Database,request:Request,
             file:Annotated[UploadFile,File()],store:Annotated[str,Form(max_length=200)],
             kind:Annotated[Kind,Form()],label:Annotated[str,Form(min_length=1,max_length=120)],
             ranges:Annotated[str,Form(max_length=6000)]):
    if principal.role!="admin":
        raise HTTPException(403,"Somente administradores cadastram modelos.")
    require_store(principal,store)
    store=store_key(store)
    if not label.strip() or not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(422,"Informe nome e arquivo XLSX.")
    if not file.size or file.size>MAX_FILE:
        raise HTTPException(413,"Modelo deve ter até 5 MB.")
    with request.app.state.limiter.import_slot(workbook=True):
        content=file.file.read(MAX_FILE+1)
        if len(content)>MAX_FILE:
            raise HTTPException(413,"Modelo deve ter até 5 MB.")
        try:
            parsed=json.loads(ranges)
            allowed=validate_model(content,kind,parsed)
        except (ValueError,TypeError) as error:
            raise HTTPException(422,str(error) if not isinstance(error,json.JSONDecodeError) else "Mapa inválido.") from None
        sha=digest(content); policy=json_digest(sorted(allowed))
        with transaction(engine) as session:
            lock_organization(session,"tickets",principal.organization)
            reject_retired_code(session,principal.organization,store)
            query=select(InstitutionalTemplate).filter_by(organization=principal.organization,store=store,kind=kind)
            existing=session.scalar(query.where(InstitutionalTemplate.sha256==sha,InstitutionalTemplate.policy_hash==policy))
            if existing:
                return metadata(existing)
            version=session.scalar(select(func.coalesce(func.max(InstitutionalTemplate.version),0)).where(
                InstitutionalTemplate.organization==principal.organization,InstitutionalTemplate.store==store,InstitutionalTemplate.kind==kind))+1
            if version>MAX_VERSIONS or remaining_storage(session,principal.organization)<len(content):
                raise HTTPException(409,"Limite de versões ou armazenamento atingido; consulte o responsável.")
            row=InstitutionalTemplate(organization=principal.organization,store=store,kind=kind,version=version,
                label=label.strip(),sha256=sha,policy_hash=policy,ranges=sorted(set(parsed)),content=content,actor=principal.subject)
            session.add(row);session.flush()
            return metadata(row)


class Selection(BaseModel):
    model_config=ConfigDict(extra="forbid")
    store:str=Field(min_length=1,max_length=200)
    codes:list[Annotated[str,Field(pattern=r"^[0-9]{1,40}$")]]=Field(min_length=1,max_length=100)
    details:xlsx.DivergenceFields|None=None
    page:int=Field(default=1,ge=1,le=834)
    expected:str|None=Field(default=None,pattern=r"^[a-f0-9]{64}$")


def build(session,principal,row,body,generate=False):
    if len(set(body.codes))!=len(body.codes):
        raise HTTPException(422,"Seleção contém chamados repetidos.")
    if digest(row.content)!=row.sha256:
        raise HTTPException(409,"Integridade do modelo não confirmada.")
    allowed=expand(row.ranges,row.kind)
    if json_digest(sorted(allowed))!=row.policy_hash:
        raise HTTPException(409,"Integridade do mapa não confirmada.")
    records=[]; snapshots=[]
    query=scoped(principal).where(Occurrence.store==row.store,Occurrence.code.in_(body.codes),Occurrence.is_test.is_not(True)).order_by(Occurrence.code)
    if generate:
        query=query.with_for_update()
    selected=session.scalars(query).all()
    if len(selected)!=len(body.codes):
        raise HTTPException(404,"Um ou mais chamados não estão disponíveis nesta loja.")
    for original in selected:
        record=serialize(original)
        snapshots.append({"code":record.code,"snapshot":fingerprint(record)})
        if row.kind=="consolidacao" and original.source=="native":
            external=session.scalar(select(NativeTicket.external_code).where(NativeTicket.occurrence_id==original.id,
                NativeTicket.organization==principal.organization,NativeTicket.store==row.store))
            if not external:
                raise HTTPException(422,"Chamado local sem número oficial: conclua o vínculo antes da consolidação.")
            record=record.model_copy(update={"code":external})
        records.append(record)
    if row.kind=="consolidacao":
        if body.details is not None or body.page!=1:
            raise HTTPException(422,"Seleção inválida para consolidação.")
        plan=xlsx.consolidation(BytesIO(row.content),records,only_preview=True,allowed=allowed)
        if generate and (plan["updated"] or not plan["inserted"]):
            raise HTTPException(409,"Use a triagem oficial para mudanças de situação; selecione novos registros para emissão.")
        result=xlsx.consolidation(BytesIO(row.content),records,expected=plan["fingerprint"],allowed=allowed) if generate else None
        preview={"inserted":plan["inserted"],"updated":plan["updated"],"blocks":plan["blocks"],"warnings":plan["warnings"]}
    else:
        if len(records)!=1 or body.details is None:
            raise HTTPException(422,"Selecione um chamado e informe os campos da divergência.")
        result=xlsx.divergence(BytesIO(row.content),records[0],body.details.model_dump(),body.page,allowed=allowed)
        with ZipFile(BytesIO(row.content)) as before,ZipFile(BytesIO(result)) as after:
            a=xlsx.Template(before,xlsx.FORM); b=xlsx.Template(after,xlsx.FORM)
            changes=[{"cell":ref,"before":a.value(ref),"after":b.value(ref)} for ref in sorted(allowed) if a.value(ref)!=b.value(ref)]
        preview={"changes":changes,"warnings":[]}
    expected=json_digest({"template_id":row.id,"sha256":row.sha256,"policy":row.policy_hash,
        "records":snapshots,"selection":body.model_dump(mode="json",exclude={"expected"}),"preview":preview})
    return preview,expected,result,snapshots


@router.post("/{template_id}/preview")
def preview(template_id:int,body:Selection,principal:Writer,engine:Database,request:Request):
    with request.app.state.limiter.import_slot(workbook=True),Session(engine) as session:
        row=model_for(session,principal,template_id,body.store)
        try:
            plan,expected,_,records=build(session,principal,row,body)
        except ValueError as error:
            raise HTTPException(422,str(error)) from None
        return {**plan,"fingerprint":expected,"records":records}


@router.post("/{template_id}/generate")
def generate(template_id:int,body:Selection,principal:Writer,engine:Database,request:Request):
    if not body.expected:
        raise HTTPException(422,"Revise a prévia antes de emitir.")
    with request.app.state.limiter.import_slot(workbook=True),transaction(engine) as session:
        lock_organization(session,"tickets",principal.organization)
        reject_retired_code(session,principal.organization,store_key(body.store))
        row=model_for(session,principal,template_id,body.store)
        try:
            _,expected,content,snapshots=build(session,principal,row,body,generate=True)
        except ValueError as error:
            raise HTTPException(422,str(error)) from None
        if body.expected!=expected:
            raise HTTPException(409,"Modelo ou registros mudaram; gere nova prévia.")
        known=session.scalar(select(InstitutionalDocument).filter_by(template_id=row.id,fingerprint=expected))
        if known:
            return document_metadata(known)
        count=session.scalar(select(func.count()).select_from(InstitutionalDocument)
            .join(InstitutionalTemplate,InstitutionalDocument.template_id==InstitutionalTemplate.id)
            .where(InstitutionalTemplate.organization==principal.organization))
        if len(content)>MAX_FILE or count>=MAX_DOCUMENTS or remaining_storage(session,principal.organization)<len(content):
            raise HTTPException(409,"Limite de documentos ou armazenamento atingido.")
        document=InstitutionalDocument(template_id=row.id,fingerprint=expected,sha256=digest(content),records=snapshots,
                                       content=content,actor=principal.subject)
        session.add(document);session.flush()
        return document_metadata(document)


@router.get("/{template_id}/documents")
def documents(template_id:int,principal:Principal,engine:Database,store:Annotated[str,Query(max_length=200)],
              offset:Annotated[int,Query(ge=0)]=0):
    with Session(engine) as session:
        row=model_for(session,principal,template_id,store)
        items=session.scalars(select(InstitutionalDocument).filter_by(template_id=row.id)
                              .order_by(InstitutionalDocument.id.desc()).offset(offset).limit(101)).all()
        return {"records":[document_metadata(d) for d in items[:100]],"next":offset+100 if len(items)>100 else None}


@router.get("/{template_id}/documents/{document_id}/xlsx")
def download(template_id:int,document_id:int,principal:Principal,engine:Database,store:Annotated[str,Query(max_length=200)]):
    with Session(engine) as session:
        row=model_for(session,principal,template_id,store)
        document=session.scalar(select(InstitutionalDocument).filter_by(id=document_id,template_id=row.id))
        if document is None:
            raise HTTPException(404,"Documento indisponível.")
        if digest(document.content)!=document.sha256:
            raise HTTPException(409,"Integridade do documento não confirmada.")
        return Response(document.content,media_type=MIME,headers={"Content-Disposition":f'attachment; filename="documento-{document.id}.xlsx"'})
