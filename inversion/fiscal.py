"""Fase 7: fiscalidad de las plusvalías (criterio FIFO, base del ahorro en España).

- posiciones.csv solo tiene compras (lotes), no ventas. Por eso aquí se calcula:
    a) la plusvalía LATENTE de cada lote (lo que ganarías o perderías si vendieras hoy), y
    b) la plusvalía FIFO de las ventas que propone el rebalanceo.
- FIFO: al vender, se consumen primero los lotes más antiguos (por fecha de compra).
- El impuesto solo se estima si config/fiscal.yaml está confirmado y con los tramos completos.
  El programa NO trae tramos ni tipos propios: los pones tú con fuente oficial (AEAT/BOE).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import yaml

from .config import DIR_CONFIG

AVISO_NO_CONFIRMADO = "fiscal.yaml no está rellenado/confirmado: no se estima el impuesto"
NOTA_DOS_MESES = ("Regla de los dos meses (antiaplicación): si vendes con pérdida y recompras el mismo valor "
                  "(o uno homogéneo) dentro de los dos meses anteriores o posteriores, esa pérdida puede no "
                  "computarse todavía. Consúltalo con la normativa vigente o un asesor fiscal.")
NOTA_COMPENSACION = ("Las pérdidas de las propias ventas compensan las ganancias de esas ventas (se suma el neto). "
                     "No se tienen en cuenta minusvalías de otros años ni otras compensaciones.")


class ErrorFiscal(ValueError):
    pass


def _vacio(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


# ---------------------------------------------------------------- FIFO
@dataclass
class ResultadoFifo:
    lotes: list[dict]            # {fecha, participaciones, coste, valor, ganancia} de cada lote consumido
    participaciones: float = 0.0
    coste: float = 0.0
    valor: float = 0.0
    ganancia: float = 0.0
    incompleto: bool = False     # True si algún lote no tenía precio de compra (su ganancia no cuenta)


def fifo_ventas(lotes, participaciones_vendidas: float, precio_venta: float) -> ResultadoFifo:
    """Plusvalía FIFO de vender 'participaciones_vendidas' a 'precio_venta'.

    lotes: lista de dicts con fecha, participaciones y precio_medio (precio de compra por participación),
    en cualquier orden. Se consumen primero los de fecha más antigua.
    Error claro si se venden más participaciones de las que hay.
    """
    if participaciones_vendidas < 0:
        raise ErrorFiscal("Las participaciones a vender no pueden ser negativas")
    disponibles = sum(float(l["participaciones"]) for l in lotes)
    if participaciones_vendidas > disponibles + 1e-9:
        raise ErrorFiscal(f"Intentas vender {participaciones_vendidas:g} participaciones pero solo tienes {disponibles:g}")
    lotes = [{**l, "fecha": l.get("fecha") or l.get("fecha_compra") or ""} for l in lotes]   # acepta 'fecha' o 'fecha_compra'
    ordenados = sorted(lotes, key=lambda l: str(l["fecha"]) or "9999-99-99")
    resto = float(participaciones_vendidas)
    r = ResultadoFifo(lotes=[])
    for l in ordenados:
        if resto <= 1e-12:
            break
        n = min(resto, float(l["participaciones"]))
        resto -= n
        pm = l.get("precio_medio")
        valor = n * precio_venta
        if _vacio(pm):
            coste, ganancia, r.incompleto = float("nan"), float("nan"), True
        else:
            coste = n * float(pm)
            ganancia = valor - coste
            r.coste += coste
            r.ganancia += ganancia
        r.valor += valor
        r.participaciones += n
        r.lotes.append({"fecha": l.get("fecha"), "participaciones": n, "coste": coste, "valor": valor,
                        "ganancia": ganancia})
    return r


# ---------------------------------------------------------------- tramos
def cargar_fiscal(ruta: Path | str | None = None) -> dict:
    ruta = Path(ruta) if ruta else DIR_CONFIG / "fiscal.yaml"
    try:
        with open(ruta, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except FileNotFoundError:
        return {}


def tramos_validos(fiscal: dict | None) -> tuple[list[tuple[float | None, float]] | None, str]:
    """Devuelve (tramos, motivo). tramos=None si fiscal.yaml no está confirmado o está incompleto."""
    if not fiscal or not fiscal.get("confirmado"):
        return None, AVISO_NO_CONFIRMADO
    crudos = fiscal.get("tramos_base_ahorro") or []
    if not crudos:
        return None, AVISO_NO_CONFIRMADO
    tramos, anterior = [], 0.0
    for i, t in enumerate(crudos):
        hasta, tipo = t.get("hasta"), t.get("tipo")
        ultimo = i == len(crudos) - 1
        if _vacio(tipo) or not isinstance(tipo, (int, float)) or not 0 <= tipo <= 1:
            return None, AVISO_NO_CONFIRMADO + " (falta algún tipo, o no está entre 0 y 1)"
        if ultimo != _vacio(hasta):
            return None, AVISO_NO_CONFIRMADO + " (todos los tramos menos el último necesitan 'hasta'; el último debe ser null)"
        if not ultimo:
            if not isinstance(hasta, (int, float)) or hasta <= anterior:
                return None, AVISO_NO_CONFIRMADO + " (los límites 'hasta' deben ser ascendentes)"
            anterior = float(hasta)
        tramos.append((None if ultimo else float(hasta), float(tipo)))
    return tramos, ""


def cuota_base_ahorro(base: float, tramos) -> float:
    """Cuota progresiva por tramos. tramos: [(hasta|None, tipo)] ascendente. Base <= 0 -> 0."""
    if base <= 0:
        return 0.0
    cuota, inferior = 0.0, 0.0
    for hasta, tipo in tramos:
        techo = base if hasta is None else min(base, hasta)
        if techo > inferior:
            cuota += (techo - inferior) * tipo
        if hasta is None or base <= hasta:
            break
        inferior = hasta
    return cuota


def impuesto_incremental(ganancia_neta: float, otras_ganancias: float, tramos) -> float:
    """Cuota extra por esta ganancia: cuota(base + ganancia) - cuota(base). Puede ser negativa si compensa otras ganancias."""
    return cuota_base_ahorro(otras_ganancias + ganancia_neta, tramos) - cuota_base_ahorro(otras_ganancias, tramos)


# ---------------------------------------------------------------- sobre la cartera
def plusvalia_latente(c) -> pd.DataFrame:
    """Una fila por lote con coste, valor y plusvalía latente (NaN si falta precio de compra o de mercado)."""
    filas = []
    for _, l in c.lotes.iterrows():
        t = l["ticker"]
        precio = float(c.posiciones.loc[t, "precio"]) if t and t in c.posiciones.index else float("nan")
        pm = l["precio_medio"]
        coste = l["participaciones"] * pm if pd.notna(pm) else float("nan")
        valor = l["participaciones"] * precio if pd.notna(precio) else float("nan")
        filas.append({"ticker": t or "?", "nombre": c.posiciones.loc[t, "nombre"] if t else l["nombre"],
                      "fecha_compra": l["fecha_compra"], "participaciones": l["participaciones"],
                      "precio_medio": pm, "coste": coste, "precio": precio, "valor": valor,
                      "plusvalia": valor - coste})
    return pd.DataFrame(filas, columns=["ticker", "nombre", "fecha_compra", "participaciones", "precio_medio",
                                        "coste", "precio", "valor", "plusvalia"])


@dataclass
class AnalisisVentas:
    ventas: list[dict] = field(default_factory=list)    # una por venta: ticker, nombre, precio, fifo (ResultadoFifo)
    ganancia_total: float = 0.0
    impuesto: float | None = None
    avisos: list[str] = field(default_factory=list)
    notas: list[str] = field(default_factory=list)


def analizar_ventas(c, ventas: list[dict], reparto: dict[str, float] | None = None, fiscal: dict | None = None,
                    otras_ganancias: float = 0.0) -> AnalisisVentas:
    """Plusvalía FIFO de cada venta (Propuesta.ventas) y, si fiscal.yaml es válido, el impuesto estimado."""
    a = AnalisisVentas()
    for v in ventas:
        lotes = c.lotes[c.lotes["ticker"] == v["ticker"]].to_dict("records")
        fifo = fifo_ventas(lotes, v["participaciones"], v["precio"])
        a.ventas.append({"ticker": v["ticker"], "nombre": v["nombre"], "precio": v["precio"], "fifo": fifo})
        a.ganancia_total += fifo.ganancia
        if fifo.incompleto:
            a.avisos.append(f"{v['ticker']}: hay lotes sin precio medio de compra; su ganancia no cuenta en el total")
        if fifo.ganancia < 0 and reparto and reparto.get(v["ticker"], 0) > 0:
            a.avisos.append(f"{v['ticker']}: la venta tiene pérdida y el reparto de este mes vuelve a comprar el mismo "
                            f"valor: la pérdida podría no computar (regla de los dos meses)")
    if a.ventas:
        a.notas += [NOTA_COMPENSACION, NOTA_DOS_MESES]
        tramos, motivo = tramos_validos(fiscal)
        if tramos is None:
            a.avisos.append(motivo)
        else:
            a.impuesto = impuesto_incremental(a.ganancia_total, otras_ganancias, tramos)
    return a
