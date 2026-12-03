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

SHEET = "Consolidação_Chamados"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def update_status(file, row, record, plu):
    products = {i.code for i in record.items}
    if (row is None) != (plu is None) or (row is not None and (not 8 <= row <= 100_000 or plu not in products)):
        raise ValueError("Confira a linha de destino e o PLU.")
    if not products or not record.status.strip() or normalize(record.status) == "DESCONHECIDO":
        raise ValueError("Chamado sem produtos ou situação confirmada.")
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
                return raw
            header,_ = cells(7)
            for col,label in (("B","LOJA"),("D","PLU"),("K","N° CHAMADO"),("L","SITUAÇÃO DO CHAMADO")):
                if normalize(value(header,col+"7"))!=normalize(label): raise ValueError("Cabeçalho incompatível.")
            index = next((i for i,s in enumerate(strings) if normalize(s)==normalize(record.status)),None)
            if index is None:
                # A nova situação é um valor de entrada. Acrescente apenas o texto
                # necessário, sem reserializar a planilha nem alterar índices existentes.
                status = record.status.strip()
                if len(status)>200 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", status):
                    raise ValueError("Situação inválida.")
                index = len(strings)
                closing = sst.rfind(b"</sst>")
                if closing < 0:
                    raise ValueError("Tabela de textos incompatível.")
                sst = sst[:closing]+b"<si><t>"+escape(status).encode("utf-8")+b"</t></si>"+sst[closing:]
                # O número total de referências não muda; só cresce o número de textos únicos.
                sst = re.sub(rb'(<sst\b[^>]*\buniqueCount=")\d+(")',
                             lambda m:m[1]+str(index+1).encode()+m[2], sst, count=1)

            def replacement(data, match, n):
                value(data,f"L{n}")
                pattern = rb'(<c\b(?=[^>]*\br="L'+str(n).encode()+rb'")(?=[^>]*\bt="s")[^>]*><v>)\d+(</v></c>)'
                updated,count = re.subn(pattern,lambda m:m[1]+str(index).encode()+m[2],match[1])
                if count!=1:
                    raise ValueError("A célula não admite atualização preservando a estrutura.")
                return (match.start(1),match.end(1),updated)

            changes = []
            if row is not None:
                data,match=cells(row)
                if (store_key(value(data,f"B{row}"))!=store_key(record.destination) or
                        value(data,f"D{row}")!=plu or value(data,f"K{row}")!=record.code):
                    raise ValueError("Loja, chamado ou PLU divergem da linha indicada.")
                changes.append(replacement(data,match,row))
            else:
                # Use a identidade da ocorrência, não sua posição ou ordem de produtos.
                # Faça a varredura uma vez e rejeite toda a exportação se houver conflito.
                for match in re.finditer(rb'<row\b[^>]*\br="(\d+)"[^>]*(?<!/)>(.*?)</row>',xml,re.S):
                    n=int(match[1])
                    if not 8<=n<=100_000:
                        continue
                    # Evite analisar linhas sem uma célula de chamado preenchida.
                    k = re.search(rb'<c\b[^>]*\br="K'+str(n).encode()+rb'"[^>]*(?<!/)>(.*?)</c>', match[2], re.S)
                    if k is None or b"<v>" not in k[1]:
                        continue
                    data=ET.fromstring(b"<row>"+match[2]+b"</row>")
                    cell = data.find(f"c[@r='K{n}']")
                    if cell is None or cell.find("f") is not None or value(data,f"K{n}")!=record.code:
                        continue
                    if store_key(value(data,f"B{n}"))!=store_key(record.destination):
                        continue
                    if value(data,f"D{n}") not in products:
                        raise ValueError("Produto da ocorrência não consta no banco. Revise antes de exportar.")
                    # replacement expects the captured body in group 1, as in cells().
                    _, body_match = cells(n)
                    changes.append(replacement(data,body_match,n))
                if not changes:
                    raise ValueError("Nenhuma linha correspondente ao chamado foi localizada.")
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
