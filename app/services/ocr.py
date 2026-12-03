"""Transcrição temporária para revisão humana. Nenhuma chamada de rede."""
import io
import re
import subprocess

from PIL import Image, UnidentifiedImageError
from fastapi import HTTPException


def transcribe(file):
    try:
        with Image.open(file, formats=("PNG", "JPEG", "WEBP")) as image:
            if image.width * image.height > 6_000_000 or getattr(image, "n_frames", 1) != 1:
                raise HTTPException(413, "Envie um único quadro com até seis megapixels.")
            clean = io.BytesIO()
            image.convert("RGB").save(clean, format="PNG")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        raise HTTPException(422, "Imagem inválida ou formato não aceito.") from None
    try:
        result = subprocess.run(["tesseract", "stdin", "stdout", "-l", "por+eng", "--psm", "6"],
                                input=clean.getvalue(), capture_output=True, timeout=18, check=True)
    except (OSError, subprocess.SubprocessError):
        raise HTTPException(503, "Leitura local indisponível. Cole o texto da listagem.") from None
    text = result.stdout.decode("utf-8", errors="replace").strip()
    return re.sub(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)", "[omitido]", text)
