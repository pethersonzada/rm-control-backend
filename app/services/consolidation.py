"""Atualiza somente o índice de texto da célula de situação em uma cópia OOXML."""
import io
import posixpath
import re
from zipfile import ZipFile, BadZipFile
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
from app.config import store_key
from app.spreadsheet import normalize

SHEET = "Consolidação_Chamados"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def update_status(file, row, record, plu):
    if not 8 <= row <= 100_000 or not any(i.code == plu for i in record.items):
        raise ValueError("Confira a linha de destino e o PLU.")
    try:
        with ZipFile(file) as source:
            parts = source.infolist()
            if (len(parts)>400 or len(set(source.namelist()))!=len(parts) or sum(p.file_size for p in parts)>210_000_000 or
                    any(p.flag_bits & 1 or p.file_size>50_000_000 or "vbaproject" in p.filename.lower() or
                        p.filename.startswith("_xmlsignatures/") for p in parts)):
                raise ValueError("Arquivo excessivo, assinado ou não suportado.")
            book = ET.fromstring(source.read("xl/workbook.xml"))
            sheet = next((s for s in book.findall(".//"+NS+"sheet") if s.get("name")==SHEET and s.get("state","visible")=="visible"),None)
            if sheet is None:
                raise ValueError("Aba de consolidação visível não encontrada.")
            rels = ET.fromstring(source.read("xl/_rels/workbook.xml.rels"))
            target = next((r.get("Target","") for r in rels if r.get("Id")==sheet.get(REL) and r.get("TargetMode")!="External"),"")
            path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl",target))
            if not re.fullmatch(r"xl/worksheets/sheet[0-9]+\.xml",path):
                raise ValueError("Referência da aba inválida.")
            strings = ["".join(t.text or "" for t in si.iter(NS+"t")) for si in ET.fromstring(source.read("xl/sharedStrings.xml"))]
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
                return raw
            header,_ = cells(7)
            for col,label in (("B","LOJA"),("D","PLU"),("K","N° CHAMADO"),("L","SITUAÇÃO DO CHAMADO")):
                if normalize(value(header,col+"7"))!=normalize(label): raise ValueError("Cabeçalho incompatível.")
            data,match=cells(row)
            if (store_key(value(data,f"B{row}"))!=store_key(record.destination) or
                    value(data,f"D{row}")!=plu or value(data,f"K{row}")!=record.code):
                raise ValueError("Loja, chamado ou PLU divergem da linha indicada.")
            value(data,f"L{row}")
            index = next((i for i,s in enumerate(strings) if normalize(s)==normalize(record.status)),None)
            if index is None: raise ValueError("Situação ausente nos textos do modelo. Use o bloco TSV.")
            pattern = rb'(<c\b(?=[^>]*\br="L'+str(row).encode()+rb'")(?=[^>]*\bt="s")[^>]*><v>)\d+(</v></c>)'
            updated,count = re.subn(pattern,lambda m:m[1]+str(index).encode()+m[2],match[1])
            if count!=1: raise ValueError("A célula não admite atualização preservando a estrutura.")
            out=io.BytesIO()
            with ZipFile(out,"w") as copy:
                copy.comment=source.comment
                for part in parts:
                    content=xml[:match.start(1)]+updated+xml[match.end(1):] if part.filename==path else source.read(part)
                    copy.writestr(part,content)
            return out.getvalue()
    except (BadZipFile, KeyError, ET.ParseError, DefusedXmlException, OSError):
        raise ValueError("Modelo XLSX incompatível.") from None
