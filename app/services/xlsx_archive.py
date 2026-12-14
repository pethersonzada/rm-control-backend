"""Preflight ZIP: reject unsafe names and resource abuse before reading XML."""
import re
from zipfile import ZIP_STORED, ZIP_DEFLATED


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
        if institutional and (lower.startswith(("_xmlsignatures/","xl/externallinks/","xl/activex/","xl/embeddings/"))
                              or lower.endswith(".bin")):
            raise ValueError("Modelo assinado ou com conteúdo ativo/externo não suportado.")
    return parts
