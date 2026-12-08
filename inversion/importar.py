"""Importa tus posiciones desde la hoja de patrimonio (Excel) a data/posiciones.csv.

El programa solo LEE el Excel (nunca lo modifica). La hoja no trae número de participaciones ni fecha de compra:
las participaciones se calculan como  posición / (precio medio x (1 + rendimiento)).
"""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from .cartera import COLUMNAS, cargar_alias, normalizar
from .patrimonio import cargar_mapeo_patrimonio

_HOJA_FECHA = re.compile(r"^\s*(\d{2})-(\d{2})-(\d{4})\s*(\(\d+\))?\s*$")


# ---------------------------------------------------------------- números
def parsear_numero(v) -> float | None:
    """Número o texto tipo '78534,86€' / '1.234,56 €' / '-3,5 %' -> float. None si está vacío o no se entiende.

    Un texto con '%' se devuelve dividido entre 100. Un único punto sin coma se toma como decimal ('9.79').
    """
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if pd.isna(v) else float(v)
    t = str(v).strip().replace("−", "-").replace("\xa0", " ")
    if not t:
        return None
    pct = "%" in t
    t = re.sub(r"[€$%\s]|EUR|USD", "", t, flags=re.I)
    if not re.fullmatch(r"[+-]?[\d.,]+", t):
        return None
    if "," in t and "." in t:
        dec = "," if t.rfind(",") > t.rfind(".") else "."
        t = t.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in t:
        t = t.replace(",", ".") if t.count(",") == 1 else t.replace(",", "")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        x = float(t)
    except ValueError:
        return None
    return x / 100 if pct else x


def fecha_de_hoja(nombre: str) -> date | None:
    m = _HOJA_FECHA.match(nombre)
    if not m:
        return None
    try:
        return datetime.strptime("-".join(m.groups()[:3]), "%d-%m-%Y").date()
    except ValueError:
        return None


def elegir_hoja(wb, nombre: str | None = None) -> tuple[object, date | None]:
    """La hoja pedida o, por defecto, la de fecha más reciente (si ninguna tiene fecha, la última)."""
    if nombre:
        if nombre not in wb.sheetnames:
            raise RuntimeError(f"No existe la hoja '{nombre}'. Hojas disponibles: {', '.join(wb.sheetnames)}")
        return wb[nombre], fecha_de_hoja(nombre)
    con_fecha = [(fecha_de_hoja(n), i, n) for i, n in enumerate(wb.sheetnames) if fecha_de_hoja(n)]
    if con_fecha:
        f, _, n = max(con_fecha)
        return wb[n], f
    return wb[wb.sheetnames[-1]], None


# ---------------------------------------------------------------- lectura de la hoja
@dataclass
class FilaHoja:
    nombre: str
    seccion: str                  # 'activos' o 'cripto'
    precio_medio: float
    rendimiento: float | None
    posicion: float
    precio_actual: float = float("nan")
    participaciones: float = float("nan")
    ticker: str = ""
    isin: str = ""
    producto: str = ""            # nombre del producto del broker, si se emparejó
    fila: int = 0


def _celdas_texto(ws, fila: int) -> dict[int, str]:
    return {c.column: str(c.value) for c in ws[fila] if c.value is not None and str(c.value).strip()}


def leer_hoja(ws, mapeo: dict | None = None) -> tuple[list[FilaHoja], list[str]]:
    """Detecta las secciones (filas con 'Precio Medio' en la cabecera) y lee sus filas hasta la primera vacía."""
    m = mapeo or cargar_mapeo_patrimonio()
    k_pm, k_rend, k_pos = (normalizar(m[k]) for k in ("col_precio_medio", "col_rendimiento", "col_posicion"))
    # basta con 'precio medio' aunque el texto configurado sea más largo
    marca_pm = "precio medio" if "precio medio" in k_pm else k_pm
    filas: list[FilaHoja] = []
    avisos: list[str] = []
    r = 1
    while r <= ws.max_row:
        celdas = _celdas_texto(ws, r)
        col_pm = next((c for c, t in celdas.items() if marca_pm in normalizar(t)), None)
        if col_pm is None:
            r += 1
            continue
        col_rend = next((c for c, t in celdas.items() if k_rend in normalizar(t)), None)
        col_pos = next((c for c, t in celdas.items() if k_pos in normalizar(t)), None)
        col_nombre = min(celdas)
        titulo = celdas[col_nombre]
        seccion = "cripto" if any(x in normalizar(titulo) for x in m["marcas_cripto"]) else "activos"
        if col_rend is None or col_pos is None:
            avisos.append(f"Fila {r}: la cabecera '{titulo}' no tiene columnas de rendimiento y posición: se salta la sección.")
            r += 1
            continue
        r += 1
        while r <= ws.max_row:
            nombre = ws.cell(r, col_nombre).value
            if nombre is None or not str(nombre).strip():
                break
            pm = parsear_numero(ws.cell(r, col_pm).value)
            rend = parsear_numero(ws.cell(r, col_rend).value)
            pos = parsear_numero(ws.cell(r, col_pos).value)
            if pm is None or pm <= 0 or pos is None or pos <= 0:
                avisos.append(f"Fila {r} ('{nombre}'): precio medio o posición no válidos; se ignora.")
            else:
                if rend is None:
                    avisos.append(f"Fila {r} ('{nombre}'): sin rendimiento; se toma el precio medio como precio actual.")
                elif rend <= -1:
                    avisos.append(f"Fila {r} ('{nombre}'): rendimiento {rend} no válido (¿está en %?); se ignora.")
                    r += 1
                    continue
                filas.append(FilaHoja(str(nombre).strip(), seccion, pm, rend, pos, fila=r))
            r += 1
    if not filas:
        avisos.append("No he encontrado ninguna sección con cabecera 'Precio Medio' (ajusta config/excel.yaml, apartado patrimonio).")
    return filas, avisos


def calcular_participaciones(f: FilaHoja) -> None:
    f.precio_actual = f.precio_medio * (1 + (f.rendimiento or 0.0))
    f.participaciones = round(f.posicion / f.precio_actual, 6)


def emparejar_filas(filas: list[FilaHoja], broker, alias: dict[str, str] | None = None) -> list[str]:
    """Rellena ticker/ISIN/producto de las filas que están en el broker. Devuelve avisos."""
    from .cartera import emparejar
    alias = cargar_alias() if alias is None else alias
    avisos = []
    for tk in sorted({v for v in alias.values()}):
        if tk not in broker.por_ticker():
            avisos.append(f"config/nombres_broker.yaml menciona el ticker {tk}, que no está en config/brokers/{broker.id}.yaml.")
    for f in filas:
        p, _ = emparejar("", f.nombre, broker.productos, alias)
        if p is None:
            avisos.append(f"'{f.nombre}': el producto no está en config/brokers/{broker.id}.yaml: añádelo con su ISIN y ticker "
                          "(y su nombre en config/nombres_broker.yaml). Se importa con ISIN vacío.")
        else:
            f.ticker, f.isin, f.producto = p.ticker, p.isin or "", p.nombre
    return avisos


@dataclass
class Resultado:
    filas: list[FilaHoja]
    hoja: str
    fecha: date | None
    avisos: list[str] = field(default_factory=list)
    ruta_csv: Path | None = None
    copia: Path | None = None
    total_hoja: float = 0.0


def importar(ruta_excel: Path | str, broker, hoja: str | None = None, salida: Path | str | None = None,
             mapeo: dict | None = None, alias: dict[str, str] | None = None, escribir: bool = True) -> Resultado:
    import openpyxl
    from .cartera import RUTA_POSICIONES
    ruta_excel = Path(ruta_excel)
    if not ruta_excel.exists():
        raise RuntimeError(f"No encuentro el Excel: {ruta_excel}")
    wb = openpyxl.load_workbook(ruta_excel, data_only=True, read_only=False)
    ws, fecha = elegir_hoja(wb, hoja)
    filas, avisos = leer_hoja(ws, mapeo)
    for f in filas:
        calcular_participaciones(f)
    avisos += emparejar_filas(filas, broker, alias)
    fecha_txt = (fecha or date.today()).isoformat()
    if fecha is None:
        avisos.append(f"La hoja '{ws.title}' no tiene fecha en el nombre: como fecha de compra se usa hoy ({fecha_txt}).")
    avisos.append(f"La hoja no trae la fecha de compra: se ha puesto la fecha de la hoja ({fecha_txt}) en todas las filas. "
                  "Para el cálculo fiscal FIFO hacen falta las fechas REALES de compra: corrígelas en el CSV "
                  "(y si compraste en varias fechas, añade una fila por compra).")
    res = Resultado(filas, ws.title, fecha, avisos, total_hoja=sum(f.posicion for f in filas))
    if not escribir:
        return res
    destino = Path(salida) if salida else RUTA_POSICIONES
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists():
        previo = pd.read_csv(destino, dtype=str, keep_default_na=False)
        if len(previo[(previo != "").any(axis=1)]):
            copia = destino.with_name(destino.name + ".bak")
            if copia.exists():
                copia = destino.with_name(f"{destino.name}.bak.{datetime.now():%Y%m%d-%H%M%S}")
            shutil.copy2(destino, copia)
            res.copia = copia
    filas_csv = [{"broker": broker.id, "ISIN": f.isin, "nombre": f.nombre, "participaciones": f.participaciones,
                  "precio_medio": f.precio_medio, "fecha_compra": fecha_txt} for f in filas]
    pd.DataFrame(filas_csv, columns=COLUMNAS).to_csv(destino, index=False)
    res.ruta_csv = destino
    return res
