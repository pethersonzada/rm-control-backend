"""Preenche exclusivamente células existentes e autorizadas em cópias OOXML."""
from collections import Counter
from datetime import datetime
from decimal import Decimal
import hashlib
import io
import json
import posixpath
import re
from xml.sax.saxutils import escape
from zipfile import ZipFile, BadZipFile

from pydantic import BaseModel, ConfigDict, Field
from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException
from app.config import store_key
from app.spreadsheet import normalize
from app.services.consolidation import NS, REL, SHEET
from app.services.xlsx_archive import validate_parts
from openpyxl.utils.cell import range_boundaries

FORM = "Doc_Divergências de Recebimento"
COLUMNS = dict(zip("ABCDGHIJKLP", (
    "DATA RECEBIMENTO", "LOJA", "N° BDV", "PLU", "TIPO DA DIVERGÊNCIA",
    "VOLUME", "QTD DIVERGENTE", "VALOR DA DIVERGÊNCIA", "N° CHAMADO",
    "SITUAÇÃO DO CHAMADO", "CD ORIGEM")))
BLOCKS = ("ABCD", "GHIJKL", "P")
ROW = re.compile(rb'<row\b[^>]*\br="(\d+)"[^>]*(?<!/)>(.*?)</row>', re.S)
CELL = re.compile(rb'<c\b[^>]*\br="([A-Z]+[0-9]+)"[^>]*(?:/>|(?<!/)>(.*?)</c>)', re.S)
FORM_ANCHORS = {"E2":"DIVERGÊNCIAS DE RECEBIMENTO", "B5":"Nº DA LOJA:",
                "B6":"GERENTE DA LOJA:", "B8":"NOME DO FORNECEDOR:",
                "C9":"COD. PRODUTO", "E9":"DESCRIÇÃO DO PRODUTO",
                "H10":"QTD. NOTA FISCAL", "I10":"QTD. CONFERIDA", "J10":"QTD.DIVERGENTE",
                "K9":"VALOR DIVERGENTE"}

class Quantities(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected: str = Field(max_length=80)
    received: str = Field(max_length=80)
    difference: str = Field(max_length=80)


class DivergenceFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    store_name: str = Field(min_length=1,max_length=120)
    manager: str = Field(max_length=120)
    responsible: str = Field(max_length=120)
    supplier: str = Field(max_length=200)
    invoices: str = Field(max_length=200)
    quantities: list[Quantities] = Field(max_length=12)


class Template:
    def __init__(self, source, sheet):
        self.source = source
        self.parts = validate_parts(source,max_total=48_000_000,max_part=16_000_000,institutional=True)
        for name in source.namelist():
            if name.lower().endswith(".rels") and any(
                    rel.get("TargetMode","").lower()=="external" for rel in ET.fromstring(source.read(name))):
                raise ValueError("Modelo com relacionamentos externos não suportado.")
        self.book = ET.fromstring(source.read("xl/workbook.xml"))
        tab = next((s for s in self.book.findall(".//"+NS+"sheet")
                    if s.get("name")==sheet and s.get("state","visible")=="visible"), None)
        if tab is None:
            raise ValueError("Aba institucional não encontrada.")
        rels = ET.fromstring(source.read("xl/_rels/workbook.xml.rels"))
        target = next((x.get("Target","") for x in rels if x.get("Id")==tab.get(REL)
                       and x.get("TargetMode")!="External"), "")
        self.path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl",target))
        if not re.fullmatch(r"xl/worksheets/sheet[0-9]+\.xml",self.path):
            raise ValueError("Referência da aba inválida.")
        self.xml = source.read(self.path)
        self.strings = []
        if "xl/sharedStrings.xml" in source.namelist():
            self.strings = ["".join(t.text or "" for t in si.iter(NS+"t"))
                            for si in ET.fromstring(source.read("xl/sharedStrings.xml"))]
        self.root = ET.fromstring(self.xml)
        cells=list(self.root.iter(NS+"c"))
        if len(cells)>250_000 or any(not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}",c.get("r","")) for c in cells):
            raise ValueError("Estrutura de células inválida ou excessiva.")
        self.cells = {c.get("r"):c for c in cells}
        if len(self.cells)!=len(cells):
            raise ValueError("Células duplicadas no modelo.")
        self.raw = {m[1].decode():m for m in CELL.finditer(self.xml)}
        self.edits = {}
        self.merged = []
        for m in self.root.iter(NS+"mergeCell"):
            ref=m.get("ref","")
            if not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}:[A-Z]{1,3}[1-9][0-9]{0,6}",ref):
                raise ValueError("Mesclagem inválida no modelo.")
            left,top,right,bottom=range_boundaries(ref)
            if left>right or top>bottom or right>16384 or bottom>1048576:
                raise ValueError("Mesclagem inválida no modelo.")
            a,b=ref.split(":")
            self.merged.append((a,b))
            if len(self.merged)>1000:
                raise ValueError("Modelo com excesso de mesclagens.")
        props = self.book.find(NS+"workbookPr")
        self.epoch = datetime(1904,1,1) if props is not None and props.get("date1904") in {"1","true"} else datetime(1899,12,30)

    def value(self, ref):
        c = self.cells.get(ref)
        if c is None:
            return ""
        raw = c.findtext(NS+"v","")
        if c.get("t")=="s":
            if not raw.isdigit() or int(raw)>=len(self.strings):
                raise ValueError("Índice de texto inválido.")
            return self.strings[int(raw)]
        if c.get("t")=="inlineStr":
            return "".join(t.text or "" for t in c.iter(NS+"t"))
        return raw

    def editable(self, ref):
        c = self.cells.get(ref)
        if c is None or ref not in self.raw or c.find(NS+"f") is not None:
            return False
        if any(ch.tag not in {NS+"v",NS+"is"} for ch in c):
            return False
        if any(k not in {"r","s","t"} for k in c.attrib):
            return False
        # A merged range only permits writing its top-left anchor.
        def coords(s):
            col,n = re.fullmatch(r"([A-Z]+)(\d+)",s).groups()
            x=0
            for letter in col:
                x=x*26+ord(letter)-64
            return x,int(n)
        x,y=coords(ref)
        for a,b in self.merged:
            ax,ay=coords(a); bx,by=coords(b)
            if ax<=x<=bx and ay<=y<=by and ref!=a:
                return False
        return True

    def set(self, ref, value):
        if self.allowed is not None and ref not in self.allowed:
            raise ValueError(f"Célula {ref} fora do mapa autorizado da versão.")
        if not self.editable(ref):
            raise ValueError(f"Célula {ref} ausente, mesclada ou calculada.")
        if value is None:
            value=""
        value=str(value)
        if len(value)>32767 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]",value):
            raise ValueError(f"Conteúdo inválido na célula {ref}.")
        self.edits[ref]=value

    def output(self):
        replacements=[]
        for ref,value in self.edits.items():
            match=self.raw[ref]
            old=match[0]
            opening=old.split(b">",1)[0].removesuffix(b"/")
            opening=re.sub(rb'\s+t="[^"]*"',b"",opening)
            if value=="":
                new=opening+b"/>"
            else:
                # Text is explicitly typed, never interpreted as an Excel formula.
                new=opening+b' t="inlineStr"><is><t xml:space="preserve">'+escape(value).encode()+b"</t></is></c>"
                if isinstance(self.edits.get(ref), str) and ref in self.numeric:
                    new=opening+b"><v>"+value.encode()+b"</v></c>"
            replacements.append((match.start(),match.end(),new))
        chunks=[]; cursor=0
        for start,end,new in sorted(replacements):
            chunks.extend((self.xml[cursor:start],new));cursor=end
        chunks.append(self.xml[cursor:])
        changed=b"".join(chunks)
        # Shared-string references removed by these edits must be reflected in
        # the optional count attribute. Unique strings and indices remain intact.
        sst_path="xl/sharedStrings.xml"
        sst=None
        removed=sum(self.cells[ref].get("t")=="s" for ref in self.edits)
        if removed and sst_path in self.source.namelist():
            sst=self.source.read(sst_path)
            sst=re.sub(rb'(<sst\b[^>]*\bcount=")(\d+)(")',
                       lambda m:m[1]+str(max(0,int(m[2])-removed)).encode()+m[3],sst,count=1)
        out=io.BytesIO()
        with ZipFile(out,"w") as copy:
            copy.comment=self.source.comment
            for part in self.parts:
                copy.writestr(part,changed if part.filename==self.path else sst if part.filename==sst_path and sst is not None else self.source.read(part))
        return out.getvalue()

    def number(self,ref,value):
        if value not in (None,""):
            value=Decimal(str(value))
            if not value.is_finite() or len(value.normalize().as_tuple().digits)>15:
                raise ValueError(f"Número fora da precisão do Excel em {ref}.")
            self.numeric.add(ref)
            self.set(ref,format(value,"f"))
        else:
            self.set(ref,"")

    def date(self, ref, value):
        if not value:
            self.set(ref,"")
            return
        try:
            date=datetime.strptime(value,"%d/%m/%Y")
        except ValueError:
            raise ValueError("Data de recebimento inválida.") from None
        self.number(ref,(date-self.epoch).days)

    def identifier(self, ref, value):
        if value and value.isdigit() and len(value)<=15 and not (len(value)>1 and value.startswith("0")):
            self.number(ref,value)
        else:
            self.set(ref,value)

    def begin(self, allowed=None):
        self.allowed=allowed
        self.numeric=set()
        return self

def tsv_cell(value, number=False, identifier=False):
    text=str(value if value is not None else "").replace("\t"," ").replace("\r"," ").replace("\n"," ")
    if number:
        return text.replace(".",",")
    if identifier and text.isdigit() and (len(text)>15 or (len(text)>1 and text.startswith("0"))):
        return "'"+text
    return "'"+text if re.match(r"^[\s\uFEFF]*[=+@-]",text) else text

def get_blocks(rows):
    blocks=[]
    runs=[]
    for n,values in rows:
        if not runs or runs[-1][-1][0]+1!=n:
            runs.append([])
        runs[-1].append((n,values))
    for run in runs:
        first,last=run[0][0],run[-1][0]
        for cols in BLOCKS:
            key=f"{cols[0]}{first}:{cols[-1]}{last}" if len(cols)>1 or first!=last else f"{cols}{first}"
            data="\r\n".join("\t".join(tsv_cell(values.get(c,""),c in "IJ",c in "CDK") for c in cols) for _,values in run)
            blocks.append({"range":key,"text":data})
    return blocks

def check_layout(tab,kind):
    if kind=="consolidacao":
        if any(normalize(tab.value(c+"7"))!=normalize(label) for c,label in COLUMNS.items()):
            raise ValueError("Cabeçalho institucional incompatível.")
        for c,label in {"E":"DESCRIÇÃO PRODUTO","F":"CATEGORIA","M":"DATA RETORNO CD","N":"PRAZO X STATUS","O":"DIAS EM ABERTO"}.items():
            if normalize(tab.value(c+"7"))!=normalize(label):
                raise ValueError("Colunas calculadas incompatíveis.")
    elif kind=="divergencia":
        if any(normalize(tab.value(ref))!=normalize(label) for ref,label in FORM_ANCHORS.items()):
            raise ValueError("Formulário institucional incompatível.")
        if "FOR-" not in tab.value("J2") or "001" not in tab.value("J2"):
            raise ValueError("Código do formulário incompatível.")
    else:
        raise ValueError("Tipo de modelo não suportado.")


def consolidation(file, records, *, only_preview=False, expected=None, allowed=None):
    try:
        with ZipFile(file) as z:
            tab=Template(z,SHEET).begin(allowed)
            check_layout(tab,"consolidacao")
            lookup={}
            for record in records:
                if record.items and normalize(record.status)!="DESCONHECIDO":
                    key=(store_key(record.destination),record.code)
                    if key in lookup:
                        raise ValueError("Chamado duplicado na seleção.")
                    lookup[key]=record
            if not lookup:
                raise ValueError("Nenhum chamado com produtos disponível para exportação.")
            existing={}; blank=[]; labels={}; last=7
            for match in ROW.finditer(tab.xml):
                n=int(match[1])
                if n<8 or n>100000:
                    continue
                values={c:tab.value(c+str(n)) for c in COLUMNS}
                code=values["K"]; store=values["B"]
                if values["D"] or code:
                    last=max(last,n)
                if store:
                    labels.setdefault(store_key(store),set()).add(store)
                if code and store:
                    existing.setdefault((store_key(store),code),[]).append((n,values))
                elif (not any(values.values()) and all(tab.editable(c+str(n)) for c in COLUMNS)
                      and all(tab.cells.get(c+str(n)) is not None and tab.cells[c+str(n)].find(NS+"f") is not None for c in "EFMNO")):
                    blank.append(n)
            blank=[n for n in blank if n>last]
            known_origins={v["P"] for rows in existing.values() for _,v in rows}
            planned=[]; status_rows=[]; blocks=[]; warnings=[]; updated=0
            for key,record in lookup.items():
                status=record.official_status if getattr(record,"official_status",None) else record.status
                old=existing.get(key,[])
                counts=Counter(i.code for i in record.items)
                if old:
                    old_counts=Counter(v["D"] for _,v in old)
                    if old_counts!=counts:
                        warnings.append(f"Chamado {record.code}: itens divergentes; nenhuma linha modificada.")
                        continue
                    for n,values in old:
                        if normalize(values["L"])!=normalize(status):
                            tab.set("L"+str(n),status)
                            status_rows.append((n,status))
                            updated+=1
                    continue
                if not record.received_at:
                    warnings.append(f"Chamado {record.code}: data de recebimento ausente; será deixada em branco.")
                if record.origin and record.origin not in known_origins:
                    warnings.append(f"Chamado {record.code}: CD de origem não corresponde aos rótulos já usados; confira a lista institucional.")
                if len(blank)<len(record.items):
                    raise ValueError("Capacidade de linhas pré-formatadas insuficiente. O modelo não foi alterado.")
                variants=labels.get(key[0],set())
                if len(variants)>1:
                    raise ValueError("Rótulos de loja conflitantes; confira o modelo.")
                store_label=next(iter(variants),record.destination)
                for item in record.items:
                    n=blank.pop(0)
                    total=item.total
                    if total is not None:
                        if normalize(record.reason) in {"FALTA","AVARIA"}:
                            total=-abs(total)
                        elif normalize(record.reason)=="SOBRA":
                            total=abs(total)
                    values={"A":record.received_at or "", "B":store_label, "C":record.bdv or "",
                            "D":item.code, "G":record.reason, "H":item.package, "I":str(item.quantity),
                            "J":str(total) if total is not None else "", "K":record.code,
                            "L":status, "P":record.origin}
                    for c,value in values.items():
                        ref=c+str(n)
                        if c=="A": tab.date(ref,value)
                        elif c in "CDK": tab.identifier(ref,value)
                        elif c in "IJ": tab.number(ref,value)
                        else: tab.set(ref,value)
                    planned.append((n,values))
            runs=[]
            for n,status in sorted(status_rows):
                if not runs or runs[-1][-1][0]+1!=n:
                    runs.append([])
                runs[-1].append((n,status))
            for run in runs:
                first,last=run[0][0],run[-1][0]
                blocks.append({"range":f"L{first}:L{last}" if first!=last else f"L{first}",
                               "text":"\r\n".join(tsv_cell(status) for _,status in run)})
            blocks.extend(get_blocks(planned))
            if not tab.edits:
                warnings.append("Nenhuma alteração segura identificada.")
            plan={"inserted":len(planned),"updated":updated,
                  "blocks":blocks,"warnings":warnings}
            # Include the exact workbook bytes in the plan fingerprint, not just row numbers.
            file.seek(0)
            digest=hashlib.sha256(file.read()).hexdigest()
            plan["fingerprint"]=hashlib.sha256((digest+json.dumps(plan,sort_keys=True,ensure_ascii=False)).encode()).hexdigest()
            if only_preview:
                return plan
            if expected!=plan["fingerprint"]:
                raise ValueError("Planilha ou dados mudaram. Gere uma nova prévia.")
            return tab.output()
    except (BadZipFile, KeyError, ET.ParseError, DefusedXmlException, OSError):
        raise ValueError("Modelo XLSX incompatível.") from None

def divergence(file, record, details, page=1, *, allowed=None):
    try:
        with ZipFile(file) as z:
            tab=Template(z,FORM).begin(allowed)
            check_layout(tab,"divergencia")
            start=(page-1)*12
            items=record.items[start:start+12]
            if page<1 or not items:
                raise ValueError("Página de produtos inexistente.")
            if len(details["quantities"])!=len(items):
                raise ValueError("Confira as quantidades da página.")
            tab.identifier("E5",store_key(record.destination))
            tab.set("H5",details["store_name"])
            tab.set("E6",details["manager"])
            tab.set("H6",details["responsible"])
            tab.set("E8",details["supplier"])
            tab.set("J8",details["invoices"])
            for n in range(11,23):
                offset=n-11
                if offset<len(items):
                    item=items[offset]; quantities=details["quantities"][offset]
                    tab.identifier(f"C{n}",item.code);tab.set(f"E{n}",item.description)
                    for c,key in (("H","expected"),("I","received"),("J","difference")):
                        tab.set(f"{c}{n}",quantities[key])
                    tab.number(f"K{n}",abs(item.total) if item.total is not None else None)
                else:
                    for c in "CEHIJK":
                        tab.set(f"{c}{n}","")
            return tab.output()
    except (BadZipFile, KeyError, ET.ParseError, DefusedXmlException, OSError):
        raise ValueError("Modelo XLSX incompatível.") from None
