"""Atualiza somente as células autorizadas de situação em uma cópia OOXML."""
import io
import posixpath
import re
from zipfile import ZipFile, BadZipFile
from xml.sax.saxutils import escape
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
from app.config import store_key
from app.spreadsheet import normalize
from app.services.xlsx_archive import validate_parts

SHEET = "Consolidação_Chamados"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def update_status(file, row, record, plu):
    return _update_statuses(file, [record], row, plu)


def update_statuses(file, records):
    """Update existing rows in one pass; never insert or change formulas."""
    return _update_statuses(file, records, None, None)


def _update_statuses(file, records, row, plu):
    lookup = {}
    for record in records:
        if not record.items or not record.status.strip() or normalize(record.status) == "DESCONHECIDO":
            continue
        key = (store_key(record.destination), record.code)
        if key in lookup:
            raise ValueError("Chamado duplicado na seleção.")
        lookup[key] = (record, {i.code for i in record.items})
    if not lookup:
        raise ValueError("Nenhum chamado com produtos e situação confirmada.")
    if (row is None) != (plu is None) or (row is not None and (len(lookup)!=1 or not 8<=row<=100_000)):
        raise ValueError("Confira a linha de destino e o PLU.")
    try:
        with ZipFile(file) as source:
            parts = validate_parts(source,max_total=48_000_000,max_part=16_000_000,institutional=True)
            for name in source.namelist():
                if name.lower().endswith(".rels") and any(
                        rel.get("TargetMode","").lower()=="external" for rel in ET.fromstring(source.read(name))):
                    raise ValueError("Modelo com relacionamentos externos não suportado.")
            book = ET.fromstring(source.read("xl/workbook.xml"))
            sheet = next((s for s in book.findall(".//"+NS+"sheet") if s.get("name")==SHEET and s.get("state","visible")=="visible"),None)
            if sheet is None:
                raise ValueError("Aba de consolidação visível não encontrada.")
            rels = ET.fromstring(source.read("xl/_rels/workbook.xml.rels"))
            target = next((r.get("Target","") for r in rels if r.get("Id")==sheet.get(REL) and r.get("TargetMode")!="External"),"")
            path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl",target))
            if not re.fullmatch(r"xl/worksheets/sheet[0-9]+\.xml",path):
                raise ValueError("Referência da aba inválida.")
            sst = source.read("xl/sharedStrings.xml")
            strings = ["".join(t.text or "" for t in si.iter(NS+"t")) for si in ET.fromstring(sst)]
            xml = source.read(path)
            def cells(n):
                match = re.search(rb'<row\b[^>]*\br="'+str(n).encode()+rb'"[^>]*>(.*?)</row>',xml,re.S)
                if not match:
                    raise ValueError("Linha ausente no arquivo.")
                return ET.fromstring(b"<row>"+match[1]+b"</row>"),match
            def value(cells,ref):
                c = cells.find(f"c[@r='{ref}']")
                if c is None or c.find("f") is not None: raise ValueError("Destino ausente ou calculado.")
                raw = c.findtext("v","")
                if c.get("t")=="s":
                    if not raw.isdigit() or int(raw)>=len(strings): raise ValueError("Texto inválido.")
                    return strings[int(raw)]
                if c.get("t")=="inlineStr":
                    return "".join(t.text or "" for t in c.iter("t"))
                return raw
            header,_ = cells(7)
            for col,label in (("B","LOJA"),("D","PLU"),("K","N° CHAMADO"),("L","SITUAÇÃO DO CHAMADO")):
                if normalize(value(header,col+"7"))!=normalize(label): raise ValueError("Cabeçalho incompatível.")
            # Add strings only when an actual cell must change; preserve existing indices.
            by_status = {}
            for i,s in enumerate(strings):
                by_status.setdefault(normalize(s),i)
            new_strings = []
            def index_for(status):
                status = status.strip()
                if len(status)>200 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", status):
                    raise ValueError("Situação inválida.")
                key = normalize(status)
                if key not in by_status:
                    by_status[key] = len(strings)+len(new_strings)
                    new_strings.append(status)
                return by_status[key]

            def replacement(data, body, start, end, n, record):
                previous = value(data,f"L{n}")
                status=getattr(record,"official_status",None) or record.status
                if normalize(previous)==normalize(status):
                    return (start,end,body)
                # Copies from the institutional generator use inline text.
                cell=data.find(f"c[@r='L{n}']")
                if cell is not None and cell.get("t")=="inlineStr":
                    pattern_inline=rb'(<c\b(?=[^>]*\br="L'+str(n).encode()+rb'")(?=[^>]*\bt="inlineStr")[^>]*>)<is>.*?</is>(</c>)'
                    updated,count=re.subn(pattern_inline,lambda m:m[1]+b'<is><t xml:space="preserve">'+escape(status).encode()+b'</t></is>'+m[2],body,flags=re.S)
                    if count!=1:
                        raise ValueError("A célula não admite atualização preservando a estrutura.")
                    return (start,end,updated)
                index = index_for(status)
                pattern = rb'(<c\b(?=[^>]*\br="L'+str(n).encode()+rb'")(?=[^>]*\bt="s")[^>]*><v>)\d+(</v></c>)'
                updated,count = re.subn(pattern,lambda m:m[1]+str(index).encode()+m[2],body)
                if count!=1:
                    raise ValueError("A célula não admite atualização preservando a estrutura.")
                return (start,end,updated)

            changes = []
            if row is not None:
                data,match=cells(row)
                record,products=next(iter(lookup.values()))
                if (plu not in products or store_key(value(data,f"B{row}"))!=store_key(record.destination) or
                        value(data,f"D{row}")!=plu or value(data,f"K{row}")!=record.code):
                    raise ValueError("Loja, chamado ou PLU divergem da linha indicada.")
                changes.append(replacement(data,match[1],match.start(1),match.end(1),row,record))
            else:
                codes={code for _,code in lookup}
                for match in re.finditer(rb'<row\b[^>]*\br="(\d+)"[^>]*(?<!/)>(.*?)</row>',xml,re.S):
                    n=int(match[1])
                    if not 8<=n<=100_000:
                        continue
                    k = re.search(rb'<c\b[^>]*\br="K'+str(n).encode()+rb'"[^>]*(?<!/)>(.*?)</c>', match[2], re.S)
                    if k is None or (b"<v>" not in k[1] and b"<is>" not in k[1]):
                        continue
                    data=ET.fromstring(b"<row>"+match[2]+b"</row>")
                    cell = data.find(f"c[@r='K{n}']")
                    if cell is None or cell.find("f") is not None:
                        continue
                    code=value(data,f"K{n}")
                    if code not in codes:
                        continue
                    selected=lookup.get((store_key(value(data,f"B{n}")),code))
                    if selected is None:
                        continue
                    record,products=selected
                    if value(data,f"D{n}") not in products:
                        raise ValueError(f"Linha {n}: produto da ocorrência não consta no banco. Revise antes de exportar.")
                    changes.append(replacement(data,match[2],match.start(2),match.end(2),n,record))
                if not changes:
                    raise ValueError("Nenhuma linha correspondente ao chamado foi localizada.")
            if new_strings:
                closing = sst.rfind(b"</sst>")
                if closing < 0 or b"<extLst" in sst:
                    raise ValueError("Tabela de textos incompatível.")
                entries=b"".join(b"<si><t>"+escape(s).encode("utf-8")+b"</t></si>" for s in new_strings)
                sst=sst[:closing]+entries+sst[closing:]
                sst=re.sub(rb'(<sst\b[^>]*\buniqueCount=")\d+(")',
                           lambda m:m[1]+str(len(strings)+len(new_strings)).encode()+m[2],sst,count=1)
            chunks=[]
            cursor=0
            for start,end,updated in changes:
                chunks.extend((xml[cursor:start],updated))
                cursor=end
            chunks.append(xml[cursor:])
            changed_xml=b"".join(chunks)
            out=io.BytesIO()
            with ZipFile(out,"w") as copy:
                copy.comment=source.comment
                for part in parts:
                    content = changed_xml if part.filename==path else sst if part.filename=="xl/sharedStrings.xml" else source.read(part)
                    copy.writestr(part,content)
            return out.getvalue()
    except (BadZipFile, KeyError, ET.ParseError, DefusedXmlException, OSError):
        raise ValueError("Modelo XLSX incompatível.") from None
