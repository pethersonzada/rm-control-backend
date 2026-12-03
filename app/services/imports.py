import hashlib
import json

from fastapi import HTTPException
from pydantic import ValidationError

from app.config import store_key
from app.models import NativeTicket
from app.services.memberships import lock_organization, reject_retired_code
from app.services.import_preview import fingerprint, older_approval, stale_status, reconcile_import
from sqlalchemy import select
from app.repositories import occurrences
from app.schemas import Record
from app.security import require_store


def check_preview(principal, result):
    records = []
    warnings = result["warnings"]
    blocked = result.get("blocked", False)
    if len(result["records"]) > 10000:
        raise HTTPException(422, "Prévia limitada a 10 mil chamados. Divida a origem em lotes menores.")
    for index, data in enumerate(result["records"], 1):
        try:
            record = Record.model_validate(data)
        except ValidationError:
            warnings.append(f"Registro {index}: campos fora do formato aceito.")
            blocked = True
            continue
        require_store(principal, record.destination)
        records.append(record)
    return {**result, "records": records, "warnings": warnings, "blocked": blocked}


def confirm(engine, principal, records, key=None):
    pairs = {(store_key(record.destination), record.code) for record in records}
    if not records or len(records) > 10000 or len(pairs) != len(records):
        raise HTTPException(422, "Lote vazio, excessivo ou com chamados duplicados na mesma loja.")
    for record in records:
        require_store(principal, record.destination)
        if record.source == "native":
            raise HTTPException(422, "Use a abertura nativa de chamados.")
        item_keys = {(item.code, item.package) for item in record.items}
        if len(item_keys) != len(record.items) or len({(invoice.number, invoice.series) for invoice in record.invoices}) != len(record.invoices):
            raise HTTPException(422, "Itens ou notas fiscais duplicados no mesmo chamado.")
    ordered = sorted(records, key=lambda record: (store_key(record.destination), record.code))
    def digest_record(record):
        data=record.model_dump(mode="json",exclude={field for field in ("expected_snapshot","generation_invoice") if getattr(record,field,None) is None})
        # Keep old idempotency keys compatible. Official evidence is established
        # by this service or by the explicit approval endpoint, not request fields.
        data.pop("official_status",None)
        for item in data["items"]:
            item.pop("official_approval",None)
        return data
    payload = json.dumps([digest_record(record) for record in ordered], separators=(",", ":"), sort_keys=True)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    with occurrences.transaction(engine) as session:
        lock_organization(session, "tickets", principal.organization)
        # Keys identify retries. Without one, repeat imports remain upserts and can restore an older snapshot.
        if key:
            existing = occurrences.register_batch(session, principal, key, digest, len(records))
            if existing:
                if existing.digest != digest:
                    raise HTTPException(409, "Chave de idempotência já usada em outro lote.")
                return {"saved": existing.count, "replayed": True}
        for code in {store for store, _ in pairs}:
            reject_retired_code(session, principal.organization, code)
        for incoming in ordered:
            expected = getattr(incoming, "expected_snapshot", None)
            record = Record.model_validate(incoming.model_dump(exclude={"expected_snapshot"}))
            record.official_status = record.status if record.source=="clipboard" and record.status!="DESCONHECIDO" else None
            for item in record.items:
                item.official_approval=None
            if expected is not None:
                known = occurrences.locked(session, principal, store_key(record.destination), record.code)
                if fingerprint(occurrences.serialize(known) if known else None) != expected:
                    raise HTTPException(409, "Chamado mudou depois da prévia. Analise os dados novamente.")
            if session.scalar(select(NativeTicket.occurrence_id).where(
                NativeTicket.organization == principal.organization,
                NativeTicket.store == store_key(record.destination),
                NativeTicket.external_code == record.code,
            ).limit(1)) is not None:
                raise HTTPException(409, "Chamado externo já registrado pelo fluxo nativo.")
            row, created = occurrences.get_or_create(session, principal, record)
            previous = None if created else occurrences.serialize(row)
            if previous and previous.source == "native":
                raise HTTPException(409, "Edite o chamado pela tela de chamados nativos.")
            if older_approval(previous, record) or stale_status(previous, record):
                raise HTTPException(409, "Situação ou aprovação incompatível com o registro mais recente. Faça a conferência manual.")
            try:
                effective = reconcile_import(previous, record)
            except ValueError as error:
                raise HTTPException(409, str(error)) from None
            if (previous and previous.official_status and previous.status != previous.official_status
                    and record.source=="clipboard" and record.status!="DESCONHECIDO"):
                effective=effective.model_copy(update={"status":previous.status})
            occurrences.merge(row, effective)
            current = occurrences.serialize(row)
            if previous != current:
                before = previous.model_dump(mode="json") if previous else {}
                after = current.model_dump(mode="json")
                delta = {field: {"anterior": before.get(field), "atual": value}
                         for field, value in after.items() if before.get(field) != value}
                details = {"origem":record.source,"alteracoes":delta}
                if previous and previous.source == "spreadsheet" and record.source == "clipboard" and previous.items:
                    # Preserve the official source evidence without replacing signed institutional values.
                    details["evidencia_recebida"] = record.model_dump(mode="json")
                occurrences.audit(session, principal, row, "import", previous.status if previous else None, details)
    return {"saved": len(records), "replayed": False}
