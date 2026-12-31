import re
import csv
import io
import unicodedata
from decimal import Decimal, InvalidOperation
from datetime import datetime

from app.config import store_key
from app import spreadsheet

HEADER = re.compile(r"^(\d+)\t(\d+[-\s][^\t]+)\t(\d+[-\s][^\t]+)\t(\d+)\t(.*)$")
DATE = re.compile(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}")
STATUSES = ("AGU. CONFERENCIA LOJA", "FINALIZADO", "AGU. RECONFERENCIA", "AGU. ANALISE", "APROVADO", "REPROVADO", "CANCELADO", "PENDENTE", "EM ANALISE", "FORA DO PRAZO")
PACK = re.compile(r"^[A-ZÀ-Ú]+-\d+(?:[,.]\d+)?$", re.I)

def number(value):
    value = value.strip().removeprefix("R$").strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)(?:,[0-9]+)?", value):
        raise ValueError("número inválido")
    return Decimal(value.replace(".", "").replace(",", "."))

def parse_list(text: str):
    records, warnings = [], []
    blocked = False
    item_keys = set()
    seen_records = set()
    ignored = 0
    current = None
    in_products = False
    metadata = []
    def finish():
        if current is None:
            return
        combined = " ".join(metadata)
        normalized = "".join(c for c in unicodedata.normalize("NFKD", combined.upper()) if not unicodedata.combining(c))
        nonlocal blocked
        dates = []
        for candidate in DATE.findall(combined):
            try:
                datetime.strptime(candidate, "%d/%m/%Y %H:%M:%S")
                dates.append(candidate)
            except ValueError:
                warnings.append(f"Chamado {current['code']}: data inválida.")
                blocked = True
        current["included_at"] = dates[0] if dates else None
        current["approved_at"] = dates[1] if len(dates) > 1 else None
        current["is_test"] = True if re.search(r"\bTESTE\b.*\bNAO ENVIAR\b", normalized) else None
        current["status"] = next((s for s in STATUSES if re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", normalized)), "DESCONHECIDO")
        if current["status"] == "DESCONHECIDO":
            warnings.append(f"Chamado {current['code']}: status não reconhecido.")
        if not current["items"]:
            warnings.append(f"Chamado {current['code']}: nenhum item visível; itens anteriores serão preservados.")
        records.append(current)
    for raw in text.replace("\r", "").split("\n"):
        line = raw.strip()
        if line in {"Editar", "×"}:
            break
        match = HEADER.match(line)
        if match:
            finish()
            code, origin, destination, load, rest = match.groups()
            current = dict(code=code, origin=origin, destination=destination, load=load, reason="", included_at=None, status="DESCONHECIDO", items=[])
            key = (code, store_key(destination))
            if key in seen_records:
                warnings.append(f"Chamado {code}: duplicado na listagem.")
                blocked = True
            seen_records.add(key)
            item_keys = set()
            metadata = [rest]
            in_products = False
            continue
        if current is None or not line:
            continue
        cols = line.split("\t")
        if len(cols) >= 4 and cols[0].isdigit() and PACK.fullmatch(cols[3].strip()):
            try:
                qty = number(cols[2])
                if not qty.is_finite():
                    raise ValueError()
                item = dict(code=cols[0], description=cols[1], quantity=str(qty), package=cols[3], total=None)
                if (item["code"], item["package"]) in item_keys:
                    warnings.append(f"Chamado {current['code']}: item repetido; revise antes de salvar.")
                    blocked = True
                item_keys.add((item["code"], item["package"]))
                current["items"].append(item)
            except (InvalidOperation, ValueError):
                warnings.append(f"Chamado {current['code']}: quantidade inválida.")
                blocked = True
            in_products = True
        elif line in {"CÓDIGO", "PRODUTO", "DESCRIÇÃO", "QUANTIDDE", "INFORMADA", "EMBALAGEM", "OBSERVAÇÃO"}:
            in_products = True
        elif not in_products:
            metadata.append(line)
            if not current["reason"]:
                reason = line.split("\t")[0].strip()
                if reason and not DATE.search(reason) and reason.upper() != "MANUAL":
                    current["reason"] = reason
        elif cols[0].isdigit() or len(cols) >= 3:
            ignored += 1
            blocked = True
    finish()
    if ignored:
        warnings.append(f"{ignored} linhas de produtos fora do formato esperado.")
    if not records:
        warnings.append("Nenhum chamado reconhecido. Confira o formato copiado.")
    return {"records": records, "warnings": warnings[:100], "blocked": blocked}


def parse(text: str, target_code: str | None = None, seed=None):
    """Parse one D-Supply copy or a batch of separately copied occurrence screens."""
    screens = re.split(r"(?m)^\\s*MAX\\s*$", text)
    if len(screens) > 2 and not target_code and seed is None:
        parsed = [parse(screen) for screen in screens if re.search(HEADER.pattern, screen, re.MULTILINE) or re.search(r"(?m)^\\s*Editar\\s*$", screen)]
        if len(parsed) > 1:
            records, warnings, seen = [], [], set()
            blocked = False
            for batch in parsed:
                blocked = blocked or batch.get("blocked", False)
                warnings.extend(batch["warnings"])
                for record in batch["records"]:
                    key = (record["code"], store_key(record["destination"]))
                    if key in seen:
                        blocked = True
                        warnings.append(f"Chamado {record['code']}: duplicado no lote.")
                    seen.add(key)
                    records.append(record)
            return {"records": records, "warnings": warnings[:100], "blocked": blocked}
    return parse_single(text, target_code, seed)


def parse_single(text: str, target_code: str | None = None, seed=None):
    try:
        tabular = parse_tabular(text)
    except csv.Error:
        return {"records": [], "warnings": ["Tabela copiada inválida ou campo excessivo."], "blocked": True}
    if tabular is not None:
        return tabular
    result = parse_list(text)
    records, warnings = result["records"], result["warnings"]
    split = re.split(r"(?m)^\s*Editar\s*$", text, maxsplit=1)
    if len(split) == 1:
        return result
    detail = split[1].replace("\r", "")
    lines = [line.strip() for line in detail.splitlines()]
    def normalized(label):
        return "".join(c for c in unicodedata.normalize("NFKD", label.upper()) if not unicodedata.combining(c))

    def field(label):
        for i, line in enumerate(lines[:-1]):
            if normalized(line) == normalized(label):
                return lines[i + 1]
        return None
    load, bdv = field("Nº Carga"), field("Nº BDV")
    origin, destination, reason = field("CD Origem"), field("Lojas"), field("Motivo")
    if not records and seed and target_code == seed["code"]:
        records.append(seed)
        warnings[:] = [w for w in warnings if not w.startswith("Nenhum chamado reconhecido.")]
    def same(a, b):
        return bool(a and b) and " ".join(normalized(a).split()) == " ".join(normalized(b).split())
    candidates = [r for r in records if same(r["load"], load) and same(r["origin"], origin) and same(r["destination"], destination) and same(r["reason"], reason)]
    if target_code:
        candidates = [r for r in candidates if r["code"] == target_code]
    if len(candidates) != 1:
        warnings.append("Detalhes não vinculados: selecione o código correto e confira carga, loja, CD e motivo.")
        result["blocked"] = True
        return result
    record = candidates[0]
    if bdv and not bdv.isdigit():
        warnings.append("BDV inválido nos detalhes.")
        result["blocked"] = True
    record["bdv"] = bdv if bdv and bdv.isdigit() else None
    generation_invoice = field("NF Geração")
    if generation_invoice:
        if re.fullmatch(r"[0-9]{1,40}", generation_invoice):
            record["generation_invoice"] = generation_invoice
        else:
            warnings.append("Revise a NF de geração antes de confirmar.")
            result["blocked"] = True
    mode = None
    detailed = set()
    observed = {(item["code"], item["package"]): item for item in record["items"]}
    malformed = 0
    for line in lines:
        if normalized(line).startswith("COD. PRODUTO\t"):
            mode = "products"
            record["detail_imported"] = True
            continue
        if normalized(line).startswith("NUMERO NF\t"):
            mode = "invoices"
            continue
        cols = line.split("\t")
        if not cols[0].isdigit():
            if mode and len(cols) >= 2:
                malformed += 1
            continue
        if mode == "products" and len(cols) >= 6 and PACK.fullmatch(cols[2]):
            try:
                quantity, unit, total = map(number, (cols[3], cols[4], cols[5]))
                if any(not n.is_finite() for n in (quantity, unit, total)):
                    raise ValueError()
            except (InvalidOperation, ValueError):
                warnings.append(f"Chamado {record['code']}: valor ou quantidade inválido no item {cols[0]}.")
                result["blocked"] = True
                continue
            item = dict(code=cols[0], description=cols[1], package=cols[2], quantity=str(quantity), unit_value=str(unit), total=str(total))
            key = (item["code"], item["package"])
            if key in detailed:
                warnings.append(f"Chamado {record['code']}: item detalhado duplicado.")
                result["blocked"] = True
                continue
            detailed.add(key)
            if key in observed:
                observed[key].update(item)
            else:
                record["items"].append(item)
        elif mode == "invoices" and len(cols) >= 2 and cols[1].isdigit():
            invoice = {"number": cols[0], "series": cols[1]}
            invoices = record.setdefault("invoices", [])
            if invoice not in invoices:
                invoices.append(invoice)
        elif mode:
            malformed += 1
    if malformed:
        warnings.append(f"{malformed} linhas de detalhes fora do formato esperado.")
        result["blocked"] = True
    if not mode:
        warnings.append("Nenhuma tabela de detalhes reconhecida.")
        result["blocked"] = True
    if record.get("detail_imported") and not detailed:
        warnings.append("Nenhum preço detalhado reconhecido.")
        result["blocked"] = True
    return result


def parse_tabular(text):
    """Accept explicit Excel/web TSV headers; never guess column positions."""
    if "\t" not in text or len(text) > 2_000_000:
        return None
    rows = csv.reader(io.StringIO(text), delimiter="\t")
    headers = None
    header_row = 0
    for row_number, row in enumerate(rows, 1):
        labels = [spreadsheet.normalize(x) for x in row]
        known = set(labels) & spreadsheet.SUPPORTED
        if spreadsheet.REQUIRED <= known:
            headers = {label: i for i, label in enumerate(labels) if label in spreadsheet.SUPPORTED}
            if len(headers) != sum(label in spreadsheet.SUPPORTED for label in labels):
                return {"records": [], "warnings": ["Cabeçalhos duplicados."], "blocked": True}
            header_row = row_number
            break
        if row_number >= 30:
            break
    if headers is None:
        return None
    records, item_keys, warnings = {}, {}, []
    counts = {"rows": 0, "invalid_rows": 0, "rows_without_value": 0, "omitted_rows": 0}
    def warn(row, message):
        counts["invalid_rows"] += 1
        if len(warnings) < 99:
            warnings.append(f"Linha {row}: {message}.")
    for row_number, row in enumerate(rows, header_row + 1):
        if not any(value.strip() for value in row):
            continue
        counts["rows"] += 1
        if counts["rows"] > 20000:
            return {"records": [], "warnings": ["Limite de 20 mil linhas excedido."], "blocked": True, "counts": counts}
        def field(label):
            col = headers.get(label)
            return row[col].strip() if col is not None and col < len(row) else ""
        code, plu = field("N° CHAMADO"), field("PLU")
        destination, reason = field("LOJA"), spreadsheet.normalize(field("TIPO DA DIVERGENCIA"))
        if not re.fullmatch(r"[0-9]{1,40}", code) or not re.fullmatch(r"[0-9]{1,40}", plu) or not destination or not reason:
            warn(row_number, "chamado, PLU, loja ou motivo inválido")
            continue
        try:
            quantity = spreadsheet.amount(field("QTD DIVERGENTE"))
            total = spreadsheet.amount(field("VALOR DA DIVERGENCIA")) if field("VALOR DA DIVERGENCIA") else None
            received = spreadsheet.day(field("DATA RECEBIMENTO"), None)
            returned = spreadsheet.day(field("DATA RETORNO CD"), None)
        except (ValueError, InvalidOperation, TypeError, OverflowError):
            warn(row_number, "data, quantidade ou valor inválido")
            continue
        package = field("VOLUME") or "NÃO INFORMADO"
        key = (store_key(destination), code)
        data = dict(code=code, destination=destination, origin=field("CD ORIGEM"), load="",
                    bdv=field("N° BDV") or None, reason=reason, received_at=received, returned_at=returned,
                    status=spreadsheet.normalize(field("SITUACAO DO CHAMADO")) or "DESCONHECIDO",
                    source="clipboard")
        if key in records and any(records[key][k] != v for k, v in data.items()):
            warn(row_number, "metadados conflitantes para o mesmo chamado")
            continue
        if key not in records:
            records[key], item_keys[key] = {**data, "items": []}, set()
        if (plu, package) in item_keys[key]:
            warn(row_number, "PLU e embalagem duplicados")
            continue
        item_keys[key].add((plu, package))
        if total is None:
            counts["rows_without_value"] += 1
        records[key]["items"].append(dict(code=plu, description=field("DESCRICAO PRODUTO"),
                                          category=field("CATEGORIA") or None, quantity=quantity, package=package, total=total))
    if counts["invalid_rows"] > 99:
        warnings.append(f"{counts['invalid_rows'] - 99} rejeições adicionais.")
    if not records:
        warnings.append("Nenhum registro tabulado reconhecido.")
    return {"records": list(records.values()), "warnings": warnings,
            "blocked": bool(counts["invalid_rows"] or not records), "counts": counts}
