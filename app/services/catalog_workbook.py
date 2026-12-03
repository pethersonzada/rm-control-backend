from contextlib import closing
from zipfile import BadZipFile
import re

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError
from app.spreadsheet import validate_archive, normalize, identifier, MAX_ROWS


def read_products(file):
    try:
        validate_archive(file)
        with closing(load_workbook(file, read_only=True, data_only=False, keep_links=False)) as book:
            if "BASE DADOS" not in book or book["BASE DADOS"].sheet_state != "visible":
                raise ValueError("Selecione um catálogo com a aba BASE DADOS visível.")
            rows = book["BASE DADOS"].iter_rows(max_col=3)
            if [normalize(cell.value) for cell in next(rows, ())] != ["CODIGO PRODUTO", "PRODUTO", "CATEGORIA"]:
                raise ValueError("Confira os cabeçalhos Código Produto, Produto e Categoria.")
            products = {}
            for i, cells in enumerate(rows, 2):
                if i > MAX_ROWS:
                    raise ValueError("Catálogo excede o limite de linhas.")
                if not any(c.value is not None for c in cells):
                    continue
                code, name, category = (identifier(c.value) for c in cells)
                if (not re.fullmatch(r"[0-9]{1,40}", code) or not name or len(name)>500 or len(category)>200
                        or any(c.data_type == "f" for c in cells)):
                    raise ValueError(f"Linha {i}: confira os campos do produto.")
                value = (name, category or None)
                if code in products and products[code] != value:
                    raise ValueError(f"Linha {i}: o PLU tem informações conflitantes.")
                products[code] = value
            if not products:
                raise ValueError("Catálogo vazio.")
            return products
    except (BadZipFile, InvalidFileException, DefusedXmlException, ParseError, KeyError, OSError):
        raise ValueError("Arquivo XLSX inválido.") from None
