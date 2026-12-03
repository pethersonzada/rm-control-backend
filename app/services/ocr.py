"""OCR local com evidências de cor por linha; não decide status do chamado."""
import csv
import io
import re
import subprocess

from PIL import Image, UnidentifiedImageError
from fastapi import HTTPException
from app.spreadsheet import normalize

def approval_candidates(image, tsv):
    width,height=image.size
    words=[]
    for row in csv.DictReader(io.StringIO(tsv),delimiter="\t"):
        try:
            if row["text"].strip() and float(row["conf"])>=60:
                words.append((row["text"],int(row["left"]),int(row["top"]),int(row["width"]),int(row["height"])))
        except (KeyError,ValueError,TypeError):
            continue
    # Only the product-detail header has value and packaging columns.
    header=[w for w in words if normalize(w[0]).startswith("EMBALAG")]
    values=[w for w in words if normalize(w[0])=="VALOR"]
    if not header or not values:
        return []
    tops=[w[2]+w[4] for w in header if any(abs(v[2]-w[2])<max(12,w[4]*2) for v in values)]
    if not tops:
        return []
    top=max(tops)
    pixels=image.convert("RGB").load()
    def marker(y,span):
        counts=[]
        for a,b in ((0,max(1,int(width*.035))),(int(width*.965),width)):
            red=green=0
            for x in range(a,b):
                for yy in range(max(0,y-span),min(height,y+span+1)):
                    r,g,bv=pixels[x,yy]
                    red+= r>115 and r-g>48 and r-bv>35
                    green+=g>80 and g-r>32 and g-bv>24
            counts.append((red,green))
        if all(red>=5 and red>green*3 for red,green in counts):
            return "REPROVADO"
        if all(green>=5 and green>red*3 for red,green in counts):
            return "APROVADO"
        return None
    found={}
    for word,x,y,w,h in words:
        if not re.fullmatch(r"\d{3,12}",word) or not width*.015<x<width*.19 or y<=top:
            continue
        cy=y+h//2
        # The same row must have a packaging token, not just a number.
        if not any((re.fullmatch(r"[A-Z]{2,5}-\d+(?:[,.]\d+)?",normalize(t)) and tx>width*.2
                    or re.fullmatch(r"\d+[,.]\d{2}",t) and tx>width*.55)
                   and abs(ty+th//2-cy)<=max(8,h)
                   for t,tx,ty,tw,th in words):
            continue
        state=marker(cy,max(3,h//2))
        if state:
            found.setdefault(word,[]).append(state)
    return [{"plu":plu,"approval":states[0]} for plu,states in found.items() if len(states)==1]

def read_image(file):
    try:
        with Image.open(file, formats=("PNG","JPEG","WEBP")) as image:
            if image.width*image.height>6_000_000 or getattr(image,"n_frames",1)!=1:
                raise HTTPException(413,"Envie um único quadro com até seis megapixels.")
            rgb=image.convert("RGB")
            # Small D-Supply screenshots have tiny labels. Upscale for OCR;
            # use the same coordinates on the resampled image for color evidence.
            scale=3 if rgb.width*rgb.height<=1_000_000 else 2 if rgb.width*rgb.height<=2_000_000 else 1
            if scale>1:
                rgb=rgb.resize((rgb.width*scale,rgb.height*scale),Image.Resampling.LANCZOS)
            clean=io.BytesIO();rgb.save(clean,format="PNG")
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError,ValueError):
        raise HTTPException(422,"Imagem inválida ou formato não aceito.") from None
    def run(mode,psm="6"):
        try:
            result=subprocess.run(["tesseract","stdin","stdout","-l","por+eng","--psm",psm,*mode],
                                  input=clean.getvalue(),capture_output=True,timeout=18,check=True)
        except (OSError,subprocess.SubprocessError):
            raise HTTPException(503,"Leitura local indisponível. Cole o texto da listagem.") from None
        return result.stdout.decode("utf-8",errors="replace")
    text=re.sub(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)","[omitido]",run([]).strip())
    return {"text":text,"approvals":approval_candidates(rgb,run(["tsv"],"11"))}

def transcribe(file):
    return read_image(file)["text"]
