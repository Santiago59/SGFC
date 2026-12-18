from datetime import date, datetime
from pathlib import Path
import re
import sys
import unicodedata
import pypdfium2 as pdfium
import pytesseract
from PIL import Image, ImageOps

TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

_RUIDO_TOKENS_NOMBRE = {
    "BL", "QU", "SL", "ALI", "EL", "LA", "DE", "DEL", "COL", "CC", "TI", "CE", "PPT",
    "NUIP", "NUMERO", "APELLIDOS", "NOMBRES", "FIRMA", "SEXO", "GS", "RH", "DNI",
}

_RUIDO_FRASES_OCR = {
    "NANA PR",
    "NE AD",
    "PP CR",
    "NO PFO",
    "LO CAEN",
}

_PALABRAS_PROHIBIDAS_NOMBRE = (
    "REPUBLICA",
    "COLOMBIA",
    "IDENTIFICACION",
    "CEDULA",
    "TARJETA",
    "IDENTIDAD",
    "CIUDADANIA",
    "EXTRANJERIA",
    "RESIDENTE",
    "MIGRACION",
    "PROTECCION",
    "TEMPORAL",
    "PERMISO",
    "REGISTRADOR",
    "POPAYAN",
    "CAUCA",
    "INDICE",
    "DERECHO",
    "FECHA",
    "EXPEDICION",
    "NACIMIENTO",
    "VENCIMIENTO",
    "VENCE",
    "NACIONALIDAD",
    "LUGAR",
    "SEXO",
    "FIRMA",
    "NUMERO",
    "DNI",
)

_MESES_DOC = {
    "ENE": 1, "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "ABR": 4, "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AGO": 8, "AUG": 8,
    "SEP": 9, "SET": 9,
    "OCT": 10,
    "NOV": 11,
    "DIC": 12, "DEC": 12,
}

_RE_CODIGO_DOC = re.compile(r"\b[AP]-\d+-\d+-[MF]-(\d{6,11})-\d+\b")
_RE_FECHA_DOC = re.compile(r"\b(\d{1,2})[-/\s]([A-Z]{3})[-/\s](\d{4})\b")
_RE_VENCE_ISO = re.compile(r"\b(\d{4})[/-](\d{2})[/-](\d{2})\b")
_RE_VENCE_DMY = re.compile(r"\b(\d{2})[-/](\d{2})[-/](\d{4})\b")
_RE_RESIDENTE_NUM = re.compile(r"\bRESIDENTE\b.*?\b(?:NO\.?|N[°O]?|#)?\s*(\d{5,12})\b")
_RE_PPT_NUM = re.compile(r"\bNO\.?\s*(\d{5,12})\b")
_RE_FECHA_ESPACIADA = re.compile(r"\b(\d{1,2})\s*[-/]\s*(?:0\s*[-/]\s*)?(\d{1,2})\s*[-/]\s*(\d{4})\b")
_RE_MRZ_PPT_LINEA2 = re.compile(r"\d{6}[0-9][MF](\d{2})(\d{2})(\d{2})[0-9]?[A-Z]{3}")


def _fuente_ocr_por_tipo(tipo_doc: str | None, es_amarilla: bool) -> str:
    if tipo_doc == "TI":
        return "OCR_TI"
    if tipo_doc == "CE":
        return "OCR_CE"
    if tipo_doc == "PPT":
        return "OCR_PPT"
    if es_amarilla:
        return "OCR_AMARILLA"
    return "OCR_CAMPOS"


def _fuente_mrz_por_tipo(tipo_doc: str | None) -> str:
    if tipo_doc in ("TI", "CE", "CC", "PPT"):
        return f"MRZ_{tipo_doc}"
    return "MRZ"


def _normalizar_lineas(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto)
    sin_tildes = "".join(ch for ch in sin_tildes if not unicodedata.combining(ch))
    lineas = [
        re.sub(r"[ \t]+", " ", ln).strip().upper()
        for ln in sin_tildes.splitlines()
    ]
    return "\n".join(ln for ln in lineas if ln)


def _normalizar_plano(texto: str) -> str:
    return re.sub(r"\s+", " ", _normalizar_lineas(texto)).strip()


def _preprocesar_imagen(img: Image.Image, umbral: int | None = None) -> Image.Image:
    gris = img.convert("L")
    gris = ImageOps.autocontrast(gris)
    if umbral is not None:
        return gris.point(lambda p: 255 if p > umbral else 0)
    return gris


def pdf_a_imagenes(pdf_path: Path, scale: float = 2.5, umbral: int | None = None) -> list[Image.Image]:
    doc = pdfium.PdfDocument(str(pdf_path))
    imagenes = []
    try:
        for i in range(len(doc)):
            page = doc[i]
            bitmap = page.render(scale=scale)
            imagenes.append(_preprocesar_imagen(bitmap.to_pil(), umbral=umbral))
    finally:
        doc.close()
    return imagenes


def extraer_texto_imagenes(imagenes: list[Image.Image], psm: int = 6) -> str:
    config = f"--oem 3 --psm {psm}"
    partes = [
        f"--- PAGINA {i} ---\n{pytesseract.image_to_string(img, lang='spa', config=config)}"
        for i, img in enumerate(imagenes, start=1)
    ]
    return "\n".join(partes)


def extraer_texto_pdf(
    pdf_path: Path,
    scale: float = 2.5,
    psm: int = 6,
    umbral: int | None = None,
) -> str:
    imgs = pdf_a_imagenes(pdf_path, scale=scale, umbral=umbral)
    return extraer_texto_imagenes(imgs, psm=psm)


def _sanear_candidata_nombre(linea: str, max_palabras: int = 4) -> str:
    limpia = re.sub(r"[^A-Z ]+", " ", linea.upper())
    limpia = re.sub(r"\s+", " ", limpia).strip()
    if not limpia:
        return ""
    tokens = limpia.split()
    while len(tokens) > 2 and (
        len(tokens[-1]) <= 3
        or tokens[-1] in _RUIDO_TOKENS_NOMBRE
        or not re.search(r"[AEIOU]", tokens[-1])
    ):
        tokens.pop()
    if len(tokens) > max_palabras:
        tokens = tokens[:max_palabras]
    return " ".join(tokens)


def _limpiar_campo_nombre(valor: str) -> tuple[str, bool]:
    limpio = re.sub(r"[^A-Z ]+", " ", valor.upper())
    tokens = [t for t in limpio.split() if t]
    original = list(tokens)

    while len(tokens) > 2 and (len(tokens[-1]) <= 2 or tokens[-1] in _RUIDO_TOKENS_NOMBRE):
        tokens.pop()
    while len(tokens) > 2 and (len(tokens[0]) <= 1 or tokens[0] in _RUIDO_TOKENS_NOMBRE):
        tokens.pop(0)

    if len(tokens) == 1 and len(tokens[0]) <= 2:
        tokens = []

    saneado = _sanear_candidata_nombre(" ".join(tokens), max_palabras=4)
    final_tokens = saneado.split() if saneado else []
    return saneado, (final_tokens != original)


def _es_ruido_ocr_nombre(valor: str) -> bool:
    limpio = re.sub(r"\s+", " ", re.sub(r"[^A-Z ]+", " ", valor.upper())).strip()
    if not limpio or limpio in _RUIDO_FRASES_OCR:
        return True
    if re.search(r"([A-Z])\1{2,}", limpio.replace(" ", "")):
        return True
    tokens = limpio.split()
    if len(tokens) == 1 and len(tokens[0]) <= 4 and not re.search(r"[AEIOU]", tokens[0]):
        return True
    cortos = sum(1 for t in tokens if len(t) <= 2)
    if len(tokens) >= 2 and cortos / len(tokens) >= 0.5:
        return True
    if len(tokens) == 2 and all(len(t) <= 4 for t in tokens):
        return True
    return False


def _detectar_tipo_doc(plano: str, por_lineas: str) -> str | None:
    sin_espacios = por_lineas.replace(" ", "")
    if (
        "PERMISO POR PROTECCION TEMPORAL" in plano
        or "PROTECCION TEMPORAL" in plano
        or re.search(r"\bPERM\w*\b.*\bTEMP\w*\b", plano)
        or re.search(r"\bPPT\b", plano)
        or re.search(r"\bDNI\s*NRO\b", plano)
        or re.search(r"(?:I[P1L]COL|1PCOL|IP<COL)", sin_espacios)
    ):
        return "PPT"
    if (
        "CEDULA DE EXTRANJERIA" in plano
        or "EXTRANJERIA" in plano
        or "RESIDENTE" in plano
        or "MIGRACION COLOMBIA" in plano
        or re.search(r"\bI<COL\b", sin_espacios)
        or re.search(r"\bCE\b", plano)
    ):
        return "CE"
    if (
        "TARJETA DE IDENTIDAD" in plano
        or re.search(r"\bTARJ\w*\s+DE\s+IDENT\w*\b", plano)
        or re.search(r"\bA-\d+-\d+-[MF]-\d+-\d+\b", sin_espacios)
        or ("VENCIMIENTO" in plano and "CEDULA" not in plano)
    ):
        return "TI"
    if "NUIP" in plano or "CEDULA DE CIUDADANIA" in plano or re.search(r"\bCC\b", plano):
        return "CC"
    return None


def _limpiar_nombre_mrz(tramo: str) -> str:
    limpio = re.sub(r"[<K]+", " ", tramo)
    limpio = re.sub(r"[^A-Z ]+", " ", limpio)
    return re.sub(r"\s+", " ", limpio).strip()


def parsear_mrz(texto_lineas: str, tipo_doc_hint: str | None = None) -> dict | None:
    lineas = [
        re.sub(r"\s+", "", ln)
        for ln in texto_lineas.splitlines()
        if ("<" in ln or "COL" in ln)
    ]
    if len(lineas) < 2:
        return None

    es_mrz_ppt = any(re.search(r"(?:I[P1L]COL|1PCOL|IP<COL)", ln) for ln in lineas)
    es_mrz_ce = any("I<COL" in ln for ln in lineas)
    numero = None
    for ln in lineas:
        if "ICCOL" in ln:
            continue
        m = re.search(r"(?:I?P?COL|COL)(\d{6,11})(?:<\d|[^0-9]|$)", ln)
        if m:
            numero = m.group(1)
            break

    if not numero:
        for ln in lineas:
            if "ICCOL" in ln:
                continue
            m = re.search(r"(?:COL|C0L)(\d{6,11})", ln)
            if m:
                numero = m.group(1)
                break

    candidata_nombre = next((ln for ln in reversed(lineas) if "<<" in ln or "<" in ln), "")
    apellidos = ""
    nombres = ""
    if candidata_nombre:
        if "<<" in candidata_nombre:
            partes = candidata_nombre.split("<<", 1)
            apellidos = _limpiar_nombre_mrz(partes[0])
            nombres = _limpiar_nombre_mrz(partes[1])
        else:
            tokens = [t for t in re.split(r"<+", candidata_nombre) if re.fullmatch(r"[A-Z]{2,}", t)]
            if len(tokens) >= 2:
                apellidos = " ".join(tokens[:2])
                nombres = " ".join(tokens[2:])

    if not (numero or apellidos or nombres):
        return None

    if tipo_doc_hint:
        tipo_final = tipo_doc_hint
    elif es_mrz_ppt:
        tipo_final = "PPT"
    elif es_mrz_ce:
        tipo_final = "CE"
    else:
        tipo_final = "CC"

    return {
        "tipo_doc": tipo_final,
        "numero_doc": numero,
        "apellidos": apellidos,
        "nombres": nombres,
        "nombre_completo": " ".join(x for x in (nombres, apellidos) if x).strip(),
        "fuente": _fuente_mrz_por_tipo(tipo_final),
    }


def _es_etiqueta_aprox(linea: str, objetivo: str) -> bool:
    limpia = re.sub(r"[^A-Z]", "", linea)
    if not limpia:
        return False
    if objetivo == "APELLIDOS":
        return limpia.startswith(("APELLID", "APELL", "PELLID"))
    if objetivo == "NOMBRES":
        return limpia.startswith(("NOMBR", "OMBR"))
    if objetivo == "FIRMA":
        return limpia.startswith(("FIRM", "IRMA"))
    if objetivo == "NUMERO":
        return limpia.startswith(("NUMER", "NUM", "NUIP"))
    return False


def _es_linea_nombre_valida(linea: str) -> bool:
    limpia = re.sub(r"\s+", " ", re.sub(r"[^A-Z ]", " ", linea)).strip()
    if not limpia or len(limpia) < 4:
        return False
    palabras = limpia.split()
    if len(palabras) == 1 and len(palabras[0]) <= 3:
        return False
    if any(
        _es_etiqueta_aprox(p, "APELLIDOS")
        or _es_etiqueta_aprox(p, "NOMBRES")
        or _es_etiqueta_aprox(p, "FIRMA")
        or _es_etiqueta_aprox(p, "NUMERO")
        for p in palabras
    ):
        return False
    return not any(k in limpia for k in _PALABRAS_PROHIBIDAS_NOMBRE)


def _parece_apellido_valido(linea: str) -> bool:
    if not _es_linea_nombre_valida(linea):
        return False
    limpia = re.sub(r"\s+", " ", re.sub(r"[^A-Z ]", " ", linea)).strip()
    if _es_ruido_ocr_nombre(limpia):
        return False
    tokens = limpia.split()
    return any(len(t) >= 4 for t in tokens) and len(limpia) >= 7


def _es_ruido_etiqueta(linea: str) -> bool:
    return bool(
        re.match(
            r"^(NUMERO|APELLIDOS|NOMBRES|FIRMA|FECHA|LUGAR|ESTATURA|G\.?\s*S\.?|SEXO|INDICE|REGISTRADOR|REPUBLICA|IDENTIFICACION|CEDULA|TARJETA|RESIDENTE|NACIONALIDAD|VENCE|MIGRACION|PROTECCION|TEMPORAL|PERMISO|DNI)\b",
            linea,
        )
    )


def _rescatar_apellidos_ti(lineas: list[str], nombres: str) -> str:
    idx_ape = next(
        (i for i, ln in enumerate(lineas) if _es_etiqueta_aprox(ln, "APELLIDOS")),
        -1,
    )
    if idx_ape != -1:
        ventana = lineas[max(0, idx_ape - 5):idx_ape]
        for ln in reversed(ventana):
            if re.search(r"\d", ln) or _es_ruido_etiqueta(ln):
                continue
            saneada = _sanear_candidata_nombre(ln, max_palabras=3)
            if not saneada or saneada == nombres:
                continue
            tokens = saneada.split()
            if len(tokens) >= 2 and any(len(t) >= 5 for t in tokens) and not _es_ruido_ocr_nombre(saneada):
                return saneada

    idx_nom = next(
        (i for i, ln in enumerate(lineas) if _es_etiqueta_aprox(ln, "NOMBRES")),
        -1,
    )
    if idx_nom != -1:
        ventana = lineas[max(0, idx_nom - 4):idx_nom]
        for ln in reversed(ventana):
            if re.search(r"\d", ln) or _es_ruido_etiqueta(ln):
                continue
            saneada = _sanear_candidata_nombre(ln, max_palabras=3)
            if not saneada or saneada == nombres:
                continue
            tokens = saneada.split()
            if len(tokens) >= 2 and any(len(t) >= 5 for t in tokens) and not _es_ruido_ocr_nombre(saneada):
                return saneada

    return ""


def _extraer_nombres_amarilla(lineas: list[str], numero_doc: str | None) -> tuple[str, str]:
    apellidos = ""
    nombres = ""

    for i, ln in enumerate(lineas):
        if not apellidos and _es_etiqueta_aprox(ln, "APELLIDOS"):
            for delta in (-1, -2):
                j = i + delta
                if 0 <= j < len(lineas):
                    saneada = _sanear_candidata_nombre(lineas[j], max_palabras=3)
                    if saneada and _parece_apellido_valido(saneada):
                        apellidos = saneada
                        break
        if not nombres and _es_etiqueta_aprox(ln, "NOMBRES"):
            for delta in (-1, -2):
                j = i + delta
                if 0 <= j < len(lineas):
                    saneada = _sanear_candidata_nombre(lineas[j], max_palabras=3)
                    if saneada and _es_linea_nombre_valida(saneada) and not _es_ruido_ocr_nombre(saneada):
                        nombres = saneada
                        break

    if not apellidos:
        idx_ti = next(
            (i for i, ln in enumerate(lineas) if "TARJETA DE IDENTIDAD" in ln or "IDENTIDAD" in ln),
            -1,
        )
        idx_ape = next(
            (i for i, ln in enumerate(lineas) if _es_etiqueta_aprox(ln, "APELLIDOS")),
            -1,
        )
        if idx_ti != -1 and idx_ape != -1 and idx_ti < idx_ape:
            for j in range(idx_ti + 1, idx_ape):
                saneada = _sanear_candidata_nombre(lineas[j], max_palabras=3)
                if saneada and _parece_apellido_valido(saneada) and saneada != nombres:
                    apellidos = saneada
                    break

    if (not apellidos or not nombres) and numero_doc:
        num_limpio = re.sub(r"\D", "", numero_doc)
        for i, ln in enumerate(lineas):
            if num_limpio and num_limpio in re.sub(r"\D", "", ln):
                candidatas = []
                for j in range(i + 1, min(i + 7, len(lineas))):
                    cand = lineas[j].strip()
                    if _es_etiqueta_aprox(cand, "FIRMA"):
                        break
                    if _es_etiqueta_aprox(cand, "APELLIDOS") or _es_etiqueta_aprox(cand, "NOMBRES"):
                        continue
                    saneada = _sanear_candidata_nombre(cand, max_palabras=3)
                    if saneada and _es_linea_nombre_valida(saneada) and saneada not in candidatas:
                        candidatas.append(saneada)
                if not apellidos and len(candidatas) >= 1 and _parece_apellido_valido(candidatas[0]):
                    apellidos = candidatas[0]
                if not nombres and len(candidatas) >= 2 and not _es_ruido_ocr_nombre(candidatas[1]):
                    nombres = candidatas[1]
                break

    if not apellidos and numero_doc:
        num_limpio = re.sub(r"\D", "", numero_doc)
        for i, ln in enumerate(lineas):
            if num_limpio and num_limpio in re.sub(r"\D", "", ln):
                for j in range(i - 1, max(-1, i - 5), -1):
                    cand = lineas[j].strip()
                    if re.search(r"\d", cand):
                        continue
                    saneada = _sanear_candidata_nombre(cand, max_palabras=3)
                    if saneada and _parece_apellido_valido(saneada) and saneada != nombres:
                        apellidos = saneada
                        break
                break

    return apellidos, nombres


def _extraer_valor_por_etiqueta(lineas: list[str], etiqueta: str, preferir_arriba: bool = False) -> str:
    patron = re.compile(rf"^{etiqueta}\b[:\-]?\s*(.*)$")
    for idx, ln in enumerate(lineas):
        m = patron.match(ln)
        if not m:
            continue

        mismo = m.group(1).strip()
        if mismo and not _es_ruido_etiqueta(mismo):
            return mismo

        orden = (-1, 1) if preferir_arriba else (1, -1)
        for delta in orden:
            j = idx + delta
            if 0 <= j < len(lineas):
                cand = lineas[j].strip()
                if cand and not _es_ruido_etiqueta(cand) and not re.search(r"\d", cand):
                    return cand
    return ""


def _parsear_fecha_doc(texto_fecha: str) -> date | None:
    m = _RE_FECHA_DOC.search(texto_fecha.upper())
    if not m:
        return None
    mes = _MESES_DOC.get(m.group(2))
    if not mes:
        return None
    try:
        return datetime(int(m.group(3)), mes, int(m.group(1))).date()
    except ValueError:
        return None


def extraer_vencimiento_ti(texto_lineas: str) -> tuple[date | None, str | None]:
    lineas = texto_lineas.splitlines()
    for i, ln in enumerate(lineas):
        if "VENCIMIENTO" in ln or "VENCE" in ln:
            for cand in (
                ln,
                lineas[i - 1] if i - 1 >= 0 else "",
                lineas[i + 1] if i + 1 < len(lineas) else "",
            ):
                if not cand:
                    continue
                fecha = _parsear_fecha_doc(cand)
                if fecha:
                    return fecha, fecha.isoformat()

    fechas = [
        f for m in _RE_FECHA_DOC.finditer(texto_lineas.upper())
        if (f := _parsear_fecha_doc(m.group(0))) is not None
    ]
    if fechas:
        f_max = max(fechas)
        return f_max, f_max.isoformat()
    return None, None


def extraer_vencimiento_ce(texto_lineas: str) -> tuple[date | None, str | None]:
    lineas = texto_lineas.splitlines()
    for i, ln in enumerate(lineas):
        if "VENCE" in ln or "VENCIMIENTO" in ln:
            ventana = (
                ln,
                lineas[i + 1] if i + 1 < len(lineas) else "",
                lineas[i - 1] if i - 1 >= 0 else "",
            )
            for cand in ventana:
                m = _RE_VENCE_ISO.search(cand)
                if m:
                    try:
                        f = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                        return f, f.isoformat()
                    except ValueError:
                        continue
    return None, None


def extraer_vencimiento_ppt(texto_lineas: str) -> tuple[date | None, str | None]:
    lineas = texto_lineas.splitlines()
    for i, ln in enumerate(lineas):
        if "VENCIMIENTO" in ln or "VENCE" in ln:
            ventana = (
                ln,
                lineas[i - 1] if i - 1 >= 0 else "",
                lineas[i + 1] if i + 1 < len(lineas) else "",
            )
            for cand in ventana:
                m_esp = _RE_FECHA_ESPACIADA.search(cand)
                if m_esp:
                    try:
                        f = date(int(m_esp.group(3)), int(m_esp.group(2)), int(m_esp.group(1)))
                        return f, f.isoformat()
                    except ValueError:
                        pass
                m_dmy = _RE_VENCE_DMY.search(cand)
                if m_dmy:
                    try:
                        f = date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
                        return f, f.isoformat()
                    except ValueError:
                        pass
                m_iso = _RE_VENCE_ISO.search(cand)
                if m_iso:
                    try:
                        f = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
                        return f, f.isoformat()
                    except ValueError:
                        pass

    fechas = []
    for m_esp in _RE_FECHA_ESPACIADA.finditer(texto_lineas):
        try:
            f = date(int(m_esp.group(3)), int(m_esp.group(2)), int(m_esp.group(1)))
            if f.year >= 2000:
                fechas.append(f)
        except ValueError:
            pass
    if fechas:
        f_max = max(fechas)
        return f_max, f_max.isoformat()

    for ln in lineas:
        limpia = re.sub(r"\s+", "", ln)
        m_mrz = _RE_MRZ_PPT_LINEA2.search(limpia)
        if m_mrz:
            yy, mm, dd = int(m_mrz.group(1)), int(m_mrz.group(2)), int(m_mrz.group(3))
            anio = 2000 + yy if yy < 80 else 1900 + yy
            try:
                f = date(anio, mm, dd)
                return f, f.isoformat()
            except ValueError:
                pass
    return None, None


def _extraer_nombres_ppt_frente(lineas: list[str], numero_doc: str | None) -> tuple[str, str]:
    apellidos = ""
    nombres = ""
    idx_num = -1
    if numero_doc:
        num_limpio = re.sub(r"\D", "", numero_doc)
        for i, ln in enumerate(lineas):
            if num_limpio and num_limpio in re.sub(r"\D", "", ln):
                idx_num = i
                break

    candidatas = []
    inicio = idx_num + 1 if idx_num != -1 else 0
    fin = min(len(lineas), inicio + 8)
    for j in range(inicio, fin):
        ln = lineas[j].strip()
        if not ln or re.search(r"\d", ln) or _es_ruido_etiqueta(ln):
            continue
        if any(k in ln for k in ("NACIONALIDAD", "SEXO", "NACIMIENTO", "EXPEDICION", "VENCIMIENTO", "MIGRACION", "COLOMBIA")):
            break
        saneada = _sanear_candidata_nombre(ln, max_palabras=4)
        if not saneada:
            continue
        tokens = saneada.split()
        if tokens and tokens[0] in ("COL", "C0L", "VEN") and len(tokens) > 1:
            tokens = tokens[1:]
            saneada = " ".join(tokens)
        if saneada and not _es_ruido_ocr_nombre(saneada) and saneada not in candidatas:
            candidatas.append(saneada)

    if len(candidatas) >= 1:
        apellidos = candidatas[0]
    if len(candidatas) >= 2:
        nombres = candidatas[1]
    return apellidos, nombres


def _preferir_nombre_frente_ppt(nombre_frente: str, nombre_mrz: str) -> tuple[str, bool]:
    f_limpio = re.sub(r"\s+", " ", (nombre_frente or "").strip())
    m_limpio = re.sub(r"\s+", " ", (nombre_mrz or "").strip())
    if not f_limpio:
        return m_limpio, False
    if not m_limpio:
        return f_limpio, False

    f_tokens = f_limpio.split()
    m_tokens = m_limpio.split()
    if len(f_tokens) == len(m_tokens) and len(f_limpio) >= len(m_limpio):
        pref_m = re.sub(r"[VY]", "I", m_tokens[-1])
        pref_f = re.sub(r"[VY]", "I", f_tokens[-1])
        if pref_f.startswith(pref_m) or f_limpio == m_limpio:
            discrepancia_inicial = (
                re.sub(r"[VY]", "I", f_tokens[0]) != re.sub(r"[VY]", "I", m_tokens[0])
            )
            return f_limpio, discrepancia_inicial
    return m_limpio, False


def _aplicar_limpieza_y_filtro(apellidos_raw: str, nombres_raw: str) -> tuple[str, str, bool, bool]:
    apellidos_final, limpio_ape = _limpiar_campo_nombre(apellidos_raw)
    nombres_final, limpio_nom = _limpiar_campo_nombre(nombres_raw)

    ruido_detectado = False
    if apellidos_final and _es_ruido_ocr_nombre(apellidos_final):
        apellidos_final = ""
        ruido_detectado = True
    if nombres_final and _es_ruido_ocr_nombre(nombres_final):
        nombres_final = ""
        ruido_detectado = True

    return apellidos_final, nombres_final, (limpio_ape or limpio_nom), ruido_detectado


def parsear_identidad_colombia(texto: str) -> dict:
    por_lineas = _normalizar_lineas(texto)
    plano = _normalizar_plano(texto)
    lineas = por_lineas.splitlines()

    tipo_doc = _detectar_tipo_doc(plano, por_lineas)
    es_amarilla = (
        tipo_doc == "TI"
        or (
            tipo_doc not in ("CE", "PPT")
            and (
                "IDENTIFICACION PERSONAL" in plano
                or ("CEDULA DE CIUDADANIA" in plano and "NUIP" not in plano and "ICCOL" not in plano)
            )
        )
    )
    fuente_ocr = _fuente_ocr_por_tipo(tipo_doc, es_amarilla)

    m_num_amarilla = re.search(r"\bNUMERO\b\s*[:\-]?\s*(\d[\d.\s]{5,14})", plano)
    num_amarilla = re.sub(r"\D", "", m_num_amarilla.group(1)) if m_num_amarilla else None
    if not num_amarilla and tipo_doc == "PPT":
        m_ppt = _RE_PPT_NUM.search(plano)
        if m_ppt:
            num_amarilla = m_ppt.group(1)
    if not num_amarilla and tipo_doc == "CE":
        m_res = _RE_RESIDENTE_NUM.search(plano)
        if m_res:
            num_amarilla = m_res.group(1)
    if not num_amarilla:
        m_cod = _RE_CODIGO_DOC.search(por_lineas.replace(" ", ""))
        num_amarilla = m_cod.group(1) if m_cod else None

    m_nuip = re.search(r"\bNUIP\b\s*[:\-]?\s*(\d[\d.\s]{5,14})", plano)
    nuip_frente = re.sub(r"\D", "", m_nuip.group(1)) if m_nuip else None

    if tipo_doc == "PPT":
        apellidos = _extraer_valor_por_etiqueta(lineas, "APELLIDOS", preferir_arriba=True)
        nombres = _extraer_valor_por_etiqueta(lineas, "NOMBRES", preferir_arriba=True)
        if not apellidos or not nombres:
            ape_fb, nom_fb = _extraer_nombres_ppt_frente(lineas, num_amarilla)
            apellidos = apellidos or ape_fb
            nombres = nombres or nom_fb
    elif es_amarilla:
        apellidos, nombres = _extraer_nombres_amarilla(lineas, num_amarilla)
        if tipo_doc == "TI" and not apellidos:
            apellidos = _rescatar_apellidos_ti(lineas, nombres)
        if not apellidos:
            cand_ape = _extraer_valor_por_etiqueta(lineas, "APELLIDOS", preferir_arriba=True)
            saneada = _sanear_candidata_nombre(cand_ape, max_palabras=3)
            if saneada and _parece_apellido_valido(saneada):
                apellidos = saneada
        if not nombres:
            cand_nom = _extraer_valor_por_etiqueta(lineas, "NOMBRES", preferir_arriba=True)
            saneada_nom = _sanear_candidata_nombre(cand_nom, max_palabras=3)
            if saneada_nom and not _es_ruido_ocr_nombre(saneada_nom):
                nombres = saneada_nom
    else:
        apellidos = _extraer_valor_por_etiqueta(lineas, "APELLIDOS", preferir_arriba=False)
        nombres = _extraer_valor_por_etiqueta(lineas, "NOMBRES", preferir_arriba=False)

    if not apellidos:
        m_ape = re.search(r"APELLIDOS\s+([A-Z ]+?)(?=\s+NOMBRES\b|\s+NACIONALIDAD\b|$)", plano)
        if m_ape:
            saneada = _sanear_candidata_nombre(m_ape.group(1), max_palabras=3)
            if saneada and _parece_apellido_valido(saneada):
                apellidos = saneada

    if not nombres:
        m_nom = re.search(r"NOMBRES\s+([A-Z ]+?)(?=\s+NACIONALIDAD\b|\s+ESTATURA\b|\s+SEXO\b|$)", plano)
        if m_nom:
            saneada_nom = _sanear_candidata_nombre(m_nom.group(1), max_palabras=3)
            if saneada_nom and not _es_ruido_ocr_nombre(saneada_nom):
                nombres = saneada_nom

    fecha_venc, fecha_venc_iso = (None, None)
    vencido = False
    documento_vigente = True
    revision_vencimiento = False

    if tipo_doc == "TI":
        fecha_venc, fecha_venc_iso = extraer_vencimiento_ti(por_lineas)
        if fecha_venc:
            vencido = fecha_venc < date.today()
            documento_vigente = not vencido
        else:
            vencido = None
            documento_vigente = False
            revision_vencimiento = True
    elif tipo_doc == "CE":
        fecha_venc, fecha_venc_iso = extraer_vencimiento_ce(por_lineas)
        if fecha_venc:
            vencido = fecha_venc < date.today()
            documento_vigente = not vencido
        else:
            vencido = None
            documento_vigente = False
            revision_vencimiento = True
    elif tipo_doc == "PPT":
        fecha_venc, fecha_venc_iso = extraer_vencimiento_ppt(por_lineas)
        if fecha_venc:
            vencido = fecha_venc < date.today()
            documento_vigente = not vencido
        else:
            vencido = None
            documento_vigente = False
            revision_vencimiento = True

    mrz = parsear_mrz(por_lineas, tipo_doc_hint=tipo_doc)
    if mrz and mrz["numero_doc"] and (mrz["apellidos"] or mrz["nombres"]):
        documento_mrz = mrz["numero_doc"]
        referencia_frente = nuip_frente or num_amarilla
        tipo_final = tipo_doc or mrz["tipo_doc"]
        discrepancia_ppt = False
        if tipo_final == "PPT":
            apellidos_origen, disc_ape = _preferir_nombre_frente_ppt(apellidos, mrz["apellidos"])
            nombres_origen, disc_nom = _preferir_nombre_frente_ppt(nombres, mrz["nombres"])
            discrepancia_ppt = disc_ape or disc_nom
        else:
            apellidos_origen = mrz["apellidos"] or apellidos
            nombres_origen = mrz["nombres"] or nombres
        apellidos_final, nombres_final, limpieza_ap, ruido_ap = _aplicar_limpieza_y_filtro(
            apellidos_origen,
            nombres_origen,
        )
        revision_manual = bool(
            (referencia_frente and referencia_frente != documento_mrz)
            or revision_vencimiento
            or ruido_ap
            or discrepancia_ppt
            or (tipo_final in ("TI", "CE", "PPT") and not (apellidos_final and nombres_final))
        )
        return {
            "tipo_doc": tipo_final,
            "numero_doc": referencia_frente or documento_mrz,
            "nuip_frente": nuip_frente,
            "documento_mrz": documento_mrz,
            "fecha_vencimiento": fecha_venc_iso,
            "vencido": vencido,
            "documento_vigente": documento_vigente,
            "revision_manual": revision_manual,
            "limpieza_aplicada": limpieza_ap,
            "apellidos": apellidos_final,
            "nombres": nombres_final,
            "nombre_completo": " ".join(x for x in (nombres_final, apellidos_final) if x).strip(),
            "fuente": _fuente_mrz_por_tipo(tipo_final),
        }

    numero_doc = num_amarilla or nuip_frente or (mrz["numero_doc"] if mrz else None)
    apellidos_final, nombres_final, limpieza_ap, ruido_ap = _aplicar_limpieza_y_filtro(
        apellidos or (mrz["apellidos"] if mrz else ""),
        nombres or (mrz["nombres"] if mrz else ""),
    )
    revision_manual = bool(
        revision_vencimiento
        or ruido_ap
        or (tipo_doc in ("TI", "CE", "PPT") and not (apellidos_final and nombres_final))
    )

    return {
        "tipo_doc": tipo_doc,
        "numero_doc": numero_doc,
        "nuip_frente": nuip_frente,
        "documento_mrz": mrz["numero_doc"] if mrz else None,
        "fecha_vencimiento": fecha_venc_iso,
        "vencido": vencido,
        "documento_vigente": documento_vigente,
        "revision_manual": revision_manual,
        "limpieza_aplicada": limpieza_ap,
        "apellidos": apellidos_final,
        "nombres": nombres_final,
        "nombre_completo": " ".join(x for x in (nombres_final, apellidos_final) if x).strip(),
        "fuente": fuente_ocr,
    }


def parsear_identidad(texto: str) -> dict:
    plano = _normalizar_plano(texto)
    datos = parsear_identidad_colombia(texto) or {}
    numero_doc = datos.get("numero_doc")

    plano_sin_codigos = re.sub(r"\b[AP]-\d+-\d+-[MF]-\d+-\d+\b", " ", plano)
    candidatos = re.findall(r"\b\d{6,11}\b", plano_sin_codigos.replace(".", ""))
    if numero_doc and numero_doc not in candidatos:
        candidatos.insert(0, numero_doc)

    datos.setdefault("tipo_doc", None)
    datos.setdefault("numero_doc", numero_doc)
    datos.setdefault("nuip_frente", None)
    datos.setdefault("documento_mrz", None)
    datos.setdefault("fecha_vencimiento", None)
    datos.setdefault("vencido", False)
    datos.setdefault("documento_vigente", True)
    datos.setdefault("revision_manual", False)
    datos.setdefault("limpieza_aplicada", False)
    datos.setdefault("apellidos", "")
    datos.setdefault("nombres", "")
    datos.setdefault("nombre_completo", "")
    datos.setdefault("fuente", "OCR_CAMPOS")
    datos["candidatos_documento"] = list(dict.fromkeys(candidatos))
    datos["texto_normalizado"] = plano
    return datos


def _fusionar_resultado(datos: dict, datos_alt: dict) -> None:
    for campo in ("tipo_doc", "numero_doc", "nuip_frente", "documento_mrz"):
        if datos_alt[campo] and not datos[campo]:
            datos[campo] = datos_alt[campo]

    for campo in ("apellidos", "nombres"):
        if datos_alt[campo] and (not datos[campo] or _es_ruido_ocr_nombre(datos[campo])):
            datos[campo] = datos_alt[campo]

    apellidos_limp, nombres_limp, limpieza_extra, ruido_extra = _aplicar_limpieza_y_filtro(
        datos["apellidos"], datos["nombres"]
    )
    datos["apellidos"] = apellidos_limp
    datos["nombres"] = nombres_limp

    if datos["tipo_doc"] in ("TI", "CE", "PPT"):
        fecha_str = datos["fecha_vencimiento"] or datos_alt["fecha_vencimiento"]
        datos["fecha_vencimiento"] = fecha_str
        if fecha_str:
            datos["vencido"] = date.fromisoformat(fecha_str) < date.today()
            datos["documento_vigente"] = not datos["vencido"]
        else:
            datos["vencido"] = None
            datos["documento_vigente"] = False
    else:
        datos["vencido"] = False
        datos["documento_vigente"] = True

    datos["nombre_completo"] = " ".join(
        x for x in (datos["nombres"], datos["apellidos"]) if x
    ).strip()
    datos["limpieza_aplicada"] = bool(
        datos["limpieza_aplicada"] or datos_alt["limpieza_aplicada"] or limpieza_extra
    )
    datos["revision_manual"] = bool(
        datos["revision_manual"]
        or datos_alt["revision_manual"]
        or ruido_extra
        or (datos["tipo_doc"] in ("TI", "CE", "PPT") and not datos["fecha_vencimiento"])
        or (datos["tipo_doc"] in ("TI", "CE", "PPT") and not (datos["apellidos"] and datos["nombres"]))
        or (
            datos["nuip_frente"]
            and datos["documento_mrz"]
            and datos["nuip_frente"] != datos["documento_mrz"]
        )
    )

    if datos_alt["fuente"].startswith("MRZ_") and datos_alt["numero_doc"]:
        datos["fuente"] = _fuente_mrz_por_tipo(datos["tipo_doc"] or datos_alt["tipo_doc"])
    elif not str(datos["fuente"]).startswith("MRZ_"):
        datos["fuente"] = _fuente_ocr_por_tipo(datos["tipo_doc"], datos["tipo_doc"] == "TI")


def extraer_y_parsear_pdf(pdf_path: Path) -> tuple[str, dict]:
    imgs_base = pdf_a_imagenes(pdf_path, scale=2.5, umbral=None)
    crudo = extraer_texto_imagenes(imgs_base, psm=6)
    datos = parsear_identidad(crudo)

    necesita_reintento = (
        not datos["numero_doc"]
        or not datos["tipo_doc"]
        or not (datos["apellidos"] and datos["nombres"])
        or datos["revision_manual"]
        or _es_ruido_ocr_nombre(datos["apellidos"])
        or (datos["tipo_doc"] in ("TI", "CE", "PPT") and not datos["fecha_vencimiento"])
    )

    if necesita_reintento:
        imgs_alt = pdf_a_imagenes(pdf_path, scale=3.5, umbral=165)
        crudo_alt = extraer_texto_imagenes(imgs_alt, psm=4)
        datos_alt = parsear_identidad(crudo_alt)
        _fusionar_resultado(datos, datos_alt)
        crudo = f"{crudo}\n\n{crudo_alt}"

        if datos["tipo_doc"] in ("TI", "CE", "PPT") and not datos["apellidos"]:
            for umbral_extra, psm_extra in ((135, 11), (195, 11)):
                imgs_extra = pdf_a_imagenes(pdf_path, scale=3.5, umbral=umbral_extra)
                crudo_extra = extraer_texto_imagenes(imgs_extra, psm=psm_extra)
                datos_extra = parsear_identidad(crudo_extra)
                _fusionar_resultado(datos, datos_extra)
                crudo = f"{crudo}\n\n{crudo_extra}"
                if datos["apellidos"]:
                    break

    return crudo, datos


if __name__ == "__main__":
    muestra = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("muestra_cc.pdf")
    if not muestra.exists():
        print(f"Coloca un PDF de prueba en {muestra.resolve()}")
        sys.exit(1)

    crudo, datos = extraer_y_parsear_pdf(muestra)
    for clave in (
        "fuente",
        "tipo_doc",
        "numero_doc",
        "nuip_frente",
        "documento_mrz",
        "fecha_vencimiento",
        "vencido",
        "documento_vigente",
        "revision_manual",
        "limpieza_aplicada",
        "apellidos",
        "nombres",
        "nombre_completo",
        "candidatos_documento",
    ):
        print(f"{clave.upper()}:", datos[clave])