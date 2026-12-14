"""Preflight ZIP: reject unsafe names and resource abuse before reading XML."""
import re
from zipfile import ZIP_STORED, ZIP_DEFLATED
from defusedxml import ElementTree as ET


def validate_parts(archive, *, max_total, max_part, institutional=False):
    parts=archive.infolist()
    names=set()
    total=0
    if not parts or len(parts)>400:
        raise ValueError("Estrutura XLSX inválida ou excessiva.")
    for part in parts:
        name=part.filename
        lower=name.lower()
        normalized=name.rstrip("/")
        if (not normalized or name.startswith("/") or "\\" in name or ":" in name
                or any(segment in {"",".",".."} for segment in normalized.split("/"))
                or re.search(r"[\x00-\x1f\x7f]",name)
                or lower in names):
            raise ValueError("Caminho ou parte duplicada no XLSX.")
        names.add(lower)
        total+=part.file_size
        if (part.flag_bits & 1 or part.compress_type not in (ZIP_STORED,ZIP_DEFLATED)
                or "vbaproject" in lower or (part.external_attr >> 16) & 0o170000 == 0o120000):
            raise ValueError("Conteúdo ativo, criptografado ou tipo ZIP não suportado.")
        if (part.file_size>max_part or total>max_total
                or (part.file_size>1_000_000 and part.file_size>1000*max(1,part.compress_size))):
            raise ValueError("Planilha excede o limite descompactado ou de compressão.")
        if institutional and (lower.startswith(("_xmlsignatures/","xl/externallinks/","xl/activex/","xl/embeddings/","xl/querytables/","xl/connections.xml"))
                              or lower.endswith(".bin")):
            raise ValueError("Modelo assinado ou com conteúdo ativo/externo não suportado.")
    return parts


# Institutional copies preserve local formulas, but not executable or external
# data references. Reject the complete package rather than silently changing it.
ACTIVE_FORMULA=re.compile(r"(?i)(?:\b(?:WEBSERVICE|RTD|CALL|REGISTER\.ID|EXEC|DDE|HYPERLINK)\s*\(|\[[0-9]+\][^!]*!|\|[^!]*!)")

def validate_institutional_content(archive):
    for name in archive.namelist():
        lower=name.lower()
        if lower.endswith(".rels"):
            if any(rel.get("TargetMode","").lower()=="external" for rel in ET.fromstring(archive.read(name))):
                raise ValueError("Modelo com relacionamentos externos não suportado.")
        if lower=="xl/workbook.xml" or (lower.startswith("xl/worksheets/") and lower.endswith(".xml")):
            with archive.open(name) as source:
                for _,node in ET.iterparse(source,events=("end",)):
                    if node.tag.rsplit("}",1)[-1] in {"f","definedName"} and ACTIVE_FORMULA.search(node.text or ""):
                        raise ValueError("Modelo com fórmula ativa ou referência externa não suportado.")
                    node.clear()
