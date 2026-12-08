"""Hoja de patrimonio: maqueta de tu Excel (Cartera_Trade_Republic.xlsx) y exportación del plan.

La exportación abre una COPIA de tu libro y añade una hoja nueva con la fecha de hoy; el original no se toca.
Los textos de la maqueta se pueden cambiar en config/excel.yaml (apartado "patrimonio").
"""
from __future__ import annotations

import copy
from datetime import date
from pathlib import Path

import yaml

from .config import DIR_CONFIG, RAIZ

NOTA = "Simulación basada en datos históricos y previsiones de terceros; no es asesoramiento financiero."
FMT_EUR = r"#,##0.00\ [$€-1];[Red]\-#,##0.00\ [$€-1]"     # igual que tu hoja
FMT_PCT = "0.00%"

DEFECTO = {
    "titulo": "Cartera de Trade Republic",
    "seccion_activos": "Activos",
    "cabecera_activos": "Cuenta de valores",
    "cabecera_cripto": "Wallet Crypto",
    "marcas_cripto": ["crypto", "cripto"],
    "col_precio_medio": "Precio Medio de compra",
    "col_rendimiento": "Rendimiento",
    "col_posicion": "Posicion",
    "plan": {"peso_actual": "Peso actual", "peso_objetivo": "Peso objetivo", "aportacion_pct": "% de tu aportación mensual",
             "aportacion_eur": "Aportación mensual (€)", "nota": "Nota"},
    "nuevos": {"titulo": "Plan: activos nuevos a comprar", "nombre": "Nombre", "isin": "ISIN", "peso_objetivo": "Peso objetivo",
               "aportacion_pct": "% de tu aportación mensual", "aportacion_eur": "Aportación mensual (€)"},
    "anchos": {"B": 26.09, "C": 20.27, "D": 14, "E": 14, "F": 3, "G": 14, "H": 14, "I": 22, "J": 22, "K": 55},
}


def cargar_mapeo_patrimonio(ruta: Path | str | None = None) -> dict:
    """Valores por defecto + lo que diga el apartado 'patrimonio' de config/excel.yaml."""
    m = copy.deepcopy(DEFECTO)
    ruta = Path(ruta) if ruta else DIR_CONFIG / "excel.yaml"
    if ruta.exists():
        crudo = (yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}).get("patrimonio") or {}
        for k, v in crudo.items():
            if k not in m or v in (None, ""):
                continue
            if isinstance(m[k], dict) and isinstance(v, dict):
                m[k].update({a: b for a, b in v.items() if b not in (None, "")})
            else:
                m[k] = v
    return m


def ruta_salida_por_defecto(origen: Path | str, hoy: date | None = None) -> Path:
    hoy = hoy or date.today()
    return RAIZ / "informes" / f"{Path(origen).stem}_{hoy.isoformat()}.xlsx"


def _nombre_hoja_libre(wb, base: str) -> str:
    if base not in wb.sheetnames:
        return base
    n = 2
    while f"{base} ({n})" in wb.sheetnames:
        n += 1
    return f"{base} ({n})"


def exportar_patrimonio(origen: Path | str, salida: Path | str | None, plan_g: dict, broker, c, prop,
                        importe: float | None = None, hoy: date | None = None,
                        mapeo: dict | None = None) -> tuple[Path, str, list[str]]:
    """Copia el libro `origen` a `salida` y añade la hoja de hoy. Devuelve (ruta, nombre de la hoja, avisos)."""
    import openpyxl
    hoy = hoy or date.today()
    m = mapeo or cargar_mapeo_patrimonio()
    origen = Path(origen)
    if not origen.exists():
        raise RuntimeError(f"No encuentro el Excel de patrimonio: {origen}")
    salida = Path(salida) if salida else ruta_salida_por_defecto(origen, hoy)
    if salida.resolve() == origen.resolve():
        raise RuntimeError("La salida no puede ser el mismo fichero que el original: nunca se sobrescribe tu hoja de patrimonio.")
    avisos: list[str] = []
    wb = openpyxl.load_workbook(origen)
    ws = wb.create_sheet(_nombre_hoja_libre(wb, hoy.strftime("%d-%m-%Y")))

    pesos = plan_g["pesos"]
    productos = broker.por_ticker()
    reparto = prop.reparto if prop is not None else {}
    importes = prop.importes if prop is not None else {}
    total = c.total
    nombre_app: dict[str, str] = {}
    if len(c.lotes):
        for _, r in c.lotes.iterrows():
            if r["ticker"]:
                nombre_app.setdefault(r["ticker"], str(r["nombre"]))

    ws["B2"] = m["titulo"]
    ws["B4"] = m["seccion_activos"]
    pl, nu = m["plan"], m["nuevos"]

    def cabecera(fila: int, primera: str) -> None:
        for col, txt in zip("BCDE", (primera, m["col_precio_medio"], m["col_rendimiento"], m["col_posicion"])):
            ws[f"{col}{fila}"] = txt
        for col, txt in zip("GHIJK", (pl["peso_actual"], pl["peso_objetivo"], pl["aportacion_pct"],
                                     pl["aportacion_eur"] if importe else None, pl["nota"])):
            if txt:
                ws[f"{col}{fila}"] = txt

    def fila_activo(fila: int, clave: str, r) -> None:
        reconocida = bool(r["reconocida"])
        prod = productos.get(clave) if reconocida else None
        ws[f"B{fila}"] = nombre_app.get(clave) or str(r["nombre"])
        if r["participaciones"]:
            ws[f"C{fila}"] = float(r["coste"] / r["participaciones"])
        ws[f"C{fila}"].number_format = FMT_EUR
        if r["coste"]:
            ws[f"D{fila}"] = float(r["valor"] / r["coste"] - 1)
        ws[f"D{fila}"].number_format = FMT_PCT
        ws[f"E{fila}"] = float(r["valor"])
        ws[f"E{fila}"].number_format = FMT_EUR
        if total:
            ws[f"G{fila}"] = float(r["valor"] / total)
        ws[f"G{fila}"].number_format = FMT_PCT
        ws[f"H{fila}"] = float(pesos.get(clave, 0.0)) if reconocida else None
        ws[f"H{fila}"].number_format = FMT_PCT
        ws[f"I{fila}"] = float(reparto.get(clave, 0.0)) if reconocida else None
        ws[f"I{fila}"].number_format = FMT_PCT
        if importe and reconocida:
            ws[f"J{fila}"] = float(importes.get(clave, 0.0))
            ws[f"J{fila}"].number_format = FMT_EUR
        notas = []
        if not reconocida:
            notas.append("producto no está en el broker: sin objetivo; valorado al precio de compra")
        elif prod is not None and not prod.candidato:
            notas.append("fuera del plan (candidato: false): sin aportaciones; se mantiene salvo que supere el umbral de venta")
        elif clave not in pesos:
            notas.append("no está en el plan: objetivo 0 %")
        if prod is not None and not prod.plan_ahorro and clave in pesos:
            notas.append("compra manual, no disponible en plan de ahorro")
        if notas:
            ws[f"K{fila}"] = "; ".join(notas)

    pos = c.posiciones if len(c.posiciones) else None
    activos, cripto = [], []
    if pos is not None:
        for k, r in pos.iterrows():
            p = productos.get(k) if r["reconocida"] else None
            (cripto if p is not None and p.tipo == "cripto" else activos).append((k, r))
    cabecera(5, m["cabecera_activos"])
    fila = 6
    for k, r in activos:
        fila_activo(fila, k, r)
        fila += 1
    if cripto:
        fila = max(fila, 6) + 1            # una fila vacía
        cabecera(fila, m["cabecera_cripto"])
        fila += 1
        for k, r in cripto:
            fila_activo(fila, k, r)
            fila += 1

    # activos del plan que aún no tienes
    tengo = set(pos.index) if pos is not None else set()
    nuevos = [(t, w) for t, w in sorted(pesos.items(), key=lambda x: -x[1]) if t not in tengo and w > 0]
    fila += 1
    ws[f"B{fila}"] = nu["titulo"]
    fila += 1
    for col, txt in zip("BCDE", (nu["nombre"], nu["isin"], nu["peso_objetivo"], nu["aportacion_pct"])):
        ws[f"{col}{fila}"] = txt
    if importe:
        ws[f"G{fila}"] = nu["aportacion_eur"]
    fila += 1
    for t, w in nuevos:
        p = productos.get(t)
        ws[f"B{fila}"] = p.nombre if p else t
        ws[f"C{fila}"] = (p.isin if p else "") or None
        ws[f"D{fila}"] = float(w)
        ws[f"D{fila}"].number_format = FMT_PCT
        ws[f"E{fila}"] = float(reparto.get(t, 0.0))
        ws[f"E{fila}"].number_format = FMT_PCT
        if importe:
            ws[f"G{fila}"] = float(importes.get(t, 0.0))
            ws[f"G{fila}"].number_format = FMT_EUR
        fila += 1
    if not nuevos:
        ws[f"B{fila}"] = "(ninguno: ya tienes todos los activos del plan)"
        fila += 1
    fila += 1
    if prop is not None and prop.es_referencia:
        ws[f"B{fila}"] = ("El reparto (%) se ha calculado con un importe de referencia, porque no se indicó --importe; "
                          "con otro importe cambia algo.")
        fila += 1
    ws[f"B{fila}"] = NOTA
    for col, ancho in m["anchos"].items():
        ws.column_dimensions[col].width = float(ancho)
    for f in c.avisos:
        avisos.append(f)
    if not len(c.posiciones):
        avisos.append("No hay posiciones en data/posiciones.csv: la hoja sale solo con el plan.")
    salida.parent.mkdir(parents=True, exist_ok=True)
    wb.save(salida)
    return salida, ws.title, avisos
