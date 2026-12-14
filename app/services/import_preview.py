"""Read-only import comparison and optional lookup for a standalone detail copy."""
from collections import defaultdict
from datetime import datetime
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import store_key
from app.models import NativeTicket, Occurrence
from app.repositories.occurrences import scoped, serialize
from app.schemas import Record
from app.security import require_store
from app.spreadsheet import normalize


def detail_seed(engine, principal, code, store=None):
    if not code:
        return None
    if store:
        require_store(principal, store)
    with Session(engine) as session:
        query = scoped(principal).where(Occurrence.code == code)
        if store:
            query = query.where(Occurrence.store == store_key(store))
        rows = session.scalars(query.limit(2)).all()
        if len(rows) > 1:
            raise HTTPException(409, "Código presente em mais de uma loja. Selecione a loja explicitamente.")
        if not rows:
            return None
        row = rows[0]
        if row.source == "native":
            raise HTTPException(409, "Edite este chamado pelo formulário nativo.")
        # The stored metadata identifies the target; it is not evidence of new status or quantities.
        return dict(code=row.code, destination=row.destination, origin=row.origin, load=row.load,
                    reason=row.reason, status="DESCONHECIDO", items=[], invoices=[])


def fingerprint(record):
    if record is None:
        return "absent"
    return hashlib.sha256(json.dumps(record.model_dump(mode="json", exclude={"generation_invoice"} if record.generation_invoice is None else set()), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def older_approval(old, incoming):
    if not old or not old.approved_at or not incoming.approved_at:
        return False
    try:
        fmt = "%d/%m/%Y %H:%M:%S"
        return datetime.strptime(incoming.approved_at, fmt) < datetime.strptime(old.approved_at, fmt)
    except ValueError:
        return old.approved_at != incoming.approved_at



TERMINAL = {"FINALIZADO", "APROVADO", "REPROVADO", "CANCELADO"}
PENDING = {"AGU. ANALISE", "EM ANALISE", "PENDENTE", "AGU. CONFERENCIA LOJA",
           "AGU. RECONFERENCIA", "FORA DO PRAZO"}


def parse_event(value):
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value or "", fmt)
        except ValueError:
            pass
    return None


def reliable_newer(old, incoming):
    current = parse_event(old.approved_at)
    proposed = parse_event(incoming.approved_at)
    if proposed is None:
        return False
    if current is not None:
        return proposed > current
    # Historical spreadsheets do not contain the approval timestamp. A dated
    # terminal event from the official listing can resolve a known pending status.
    start = parse_event(old.included_at or old.received_at)
    return (old.source == "spreadsheet" and incoming.source == "clipboard"
            and normalize(old.status) in PENDING and normalize(incoming.status) in TERMINAL
            and start is not None and proposed >= start)


def stale_status(old, incoming):
    if old is None or normalize(incoming.status)=="DESCONHECIDO":
        return False
    official = old.official_status
    previous = normalize(official or old.status)
    proposed = normalize(incoming.status)
    if proposed==previous:
        return False
    if previous in TERMINAL:
        return proposed not in TERMINAL or not reliable_newer(old,incoming)
    # An undated historical spreadsheet cannot replace a confirmed official state.
    if old.official_status and incoming.source=="spreadsheet":
        return True
    return False


def package_unit(package):
    unit = normalize(package).split("-")[0].strip()
    return {"UND": "UN", "UNID": "UN", "UNIDADE": "UN", "CAIXA": "CX"}.get(unit, unit)


def reconcile_import(old, incoming):
    """Compare both sources without duplicating historically summarized packaging.

    A spreadsheet is a signed, institutional representation. Its volume labels,
    values and descriptions must not be overwritten by the D-Supply representation.
    The incoming evidence is separately retained in the audit event.
    """
    if old is None or old.source == incoming.source or not old.items:
        return incoming
    if old.source != "spreadsheet" or incoming.source != "clipboard":
        if incoming.items:
            raise ValueError("Um chamado tem itens de outra origem. Faça a conferência manual.")
        return incoming
    if old.reason and incoming.reason and normalize(old.reason) != normalize(incoming.reason):
        raise ValueError("Motivos de divergência incompatíveis entre as origens.")
    for field in ("bdv", "load", "generation_invoice", "received_at", "returned_at", "included_at"):
        before, after = getattr(old, field), getattr(incoming, field)
        if before and after and before != after:
            raise ValueError(f"Campo {field} diverge entre as origens.")
    matched = set()
    for item in incoming.items:
        candidates = [p for p in old.items if p.code == item.code and
                      (p.package == item.package or
                       ("-" not in p.package and package_unit(p.package) == package_unit(item.package)))]
        if len(candidates) != 1:
            raise ValueError("Produto ou embalagem sem associação inequívoca na base histórica.")
        known = candidates[0]
        key = (known.code, known.package)
        if key in matched or known.quantity != item.quantity:
            raise ValueError("Quantidade ou identidade do produto diverge entre as origens.")
        if known.total is not None and item.total is not None and abs(known.total) != abs(item.total):
            raise ValueError("Valor do produto diverge entre as origens.")
        matched.add(key)
    # Keep the institutional items and labels intact. Missing metadata is enriched,
    # while official status and approval date can advance through the normal rules.
    return incoming.model_copy(update={
        "items": [], "source": old.source, "origin": old.origin or incoming.origin,
        "destination": old.destination, "reason": old.reason or incoming.reason,
    })

def changes(old, record):
    current = old.model_dump()
    incoming = record.model_dump()
    for key, value in incoming.items():
        if key in {"code", "source", "items", "invoices"} or value is None:
            continue
        if key in {"origin", "load", "reason"} and not value:
            continue
        if key == "status" and value == "DESCONHECIDO":
            continue
        if current[key] != value:
            return True
    previous = {(item.code, item.package): item for item in old.items}
    for item in record.items:
        known = previous.get((item.code, item.package))
        if known is None:
            return True
        proposed = item.model_dump()
        if item.quantity == known.quantity:
            for field in ("total", "unit_value"):
                if proposed[field] is None:
                    proposed[field] = getattr(known, field)
        if proposed["category"] is None:
            proposed["category"] = known.category
        proposed["official_approval"] = known.official_approval if item.quantity == known.quantity else None
        if proposed != known.model_dump():
            return True
    return not {(item.number, item.series) for item in record.invoices} <= {
        (item.number, item.series) for item in old.invoices
    }


def compare_preview(engine, principal, result):
    if engine is None:
        raise HTTPException(503, "Banco indisponível.")
    records = result["records"]
    counts = dict(new=0, updated=0, unchanged=0, conflicts=0)
    classifications = []
    reviewed = []
    auto_safe = bool(records) and not result["warnings"] and not result.get("blocked")
    warnings = result["warnings"]
    grouped = defaultdict(set)
    for record in records:
        grouped[store_key(record.destination)].add(record.code)
    existing, external = {}, set()
    with Session(engine) as session:
        for store, codes in grouped.items():
            codes = sorted(codes)
            for start in range(0, len(codes), 200):
                part = codes[start:start+200]
                for row in session.scalars(scoped(principal).where(Occurrence.store == store, Occurrence.code.in_(part))):
                    existing[(store, row.code)] = serialize(row)
                external.update((store, code) for code in session.scalars(select(NativeTicket.external_code).where(
                    NativeTicket.organization == principal.organization, NativeTicket.store == store,
                    NativeTicket.external_code.in_(part),
                )))
    seen = set()
    for record in records:
        record.official_status = record.status if record.source=="clipboard" and record.status!="DESCONHECIDO" else None
        key = (store_key(record.destination), record.code)
        old = existing.get(key)
        item_keys = {(item.code, item.package) for item in record.items}
        try:
            effective = reconcile_import(old, record)
            source_conflict = False
        except ValueError:
            effective = record
            source_conflict = True
        conflict = (older_approval(old, record) or stale_status(old, record) or source_conflict
                    or key in seen or key in external or len(item_keys) != len(record.items)
                    or record.source == "native" or (old and old.source == "native"))
        seen.add(key)
        if (old and old.official_status and old.status != old.official_status
                and record.source=="clipboard" and record.status!="DESCONHECIDO"):
            effective=effective.model_copy(update={"status":old.status})
        if conflict:
            state = "conflicts"
            result["blocked"] = True
            if len(warnings) < 100:
                warnings.append(f"Chamado {record.code}: conflito com registro existente ou duplicidade no lote.")
        elif old is None:
            state = "new"
        elif changes(old, effective):
            state = "updated"
        else:
            state = "unchanged"
        # Data de inclusão não é data de mudança de status.
        # Uma cópia posterior pode acrescentar detalhes, mas não prova a ordem dos eventos.
        if state == "updated":
            auto_safe = auto_safe and reliable_newer(old, record)
        if state == "conflicts" or record.status == "DESCONHECIDO":
            auto_safe = False
        reviewed.append({**record.model_dump(mode="json"), "expected_snapshot": fingerprint(old)})
        counts[state] += 1
        classifications.append({"code": record.code, "destination": record.destination, "state": state})
    return {**result, "records": reviewed, "comparison": counts, "classifications": classifications, "auto_safe": auto_safe}
