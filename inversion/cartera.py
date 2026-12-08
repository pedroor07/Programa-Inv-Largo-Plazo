"""Fase 6: seguimiento de tus posiciones, reparto de la aportación y rebalanceo.

Todo trabaja con tu fichero de posiciones (data/posiciones.csv), que rellenas a mano.
El programa NUNCA se conecta al broker ni ejecuta órdenes.

Reparto de la aportación ("rellenar huecos"), sin vender:
    valor actual V, aportación A, peso objetivo w_i
    objetivo final      T_i     = w_i x (V + A)
    hueco               hueco_i = max(0, T_i - valor_i)
    la aportación se reparte en proporción a los huecos (lo más infraponderado recibe más).
Rebalanceo: igual, pero antes se venden SOLO los activos que se desvían más del umbral
(lo justo para volver a su peso objetivo) y ese dinero se reparte también entre los huecos.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

import yaml

from .config import DIR_CONFIG, RAIZ, Producto

RUTA_POSICIONES = RAIZ / "data" / "posiciones.csv"
RUTA_PRECIOS = RAIZ / "data" / "precios_eur.csv"
COLUMNAS = ["broker", "ISIN", "nombre", "participaciones", "precio_medio", "fecha_compra"]


def normalizar(texto) -> str:
    """Minúsculas, sin acentos y con espacios simples (para comparar nombres)."""
    if texto is None or (isinstance(texto, float) and pd.isna(texto)):
        return ""
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return " ".join(t.lower().split())


def _num(v) -> float:
    if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "":
        return float("nan")
    return float(str(v).strip().replace(",", "."))


# ---------------------------------------------------------------- lectura y emparejado
def leer_posiciones(ruta: Path | str | None = None, broker_id: str | None = None) -> tuple[pd.DataFrame, list[str]]:
    """Lee el CSV de posiciones (una fila por lote). Devuelve (lotes del broker, avisos)."""
    ruta = Path(ruta) if ruta else RUTA_POSICIONES
    avisos: list[str] = []
    if not ruta.exists():
        return pd.DataFrame(columns=COLUMNAS), [f"No existe {ruta}: no hay posiciones."]
    df = pd.read_csv(ruta, dtype=str, keep_default_na=False)
    faltan = [c for c in COLUMNAS if c not in df.columns]
    if faltan:
        raise ValueError(f"A {ruta.name} le faltan columnas: {', '.join(faltan)}")
    df = df[COLUMNAS].copy()
    df = df[(df != "").any(axis=1)]
    if broker_id and len(df):
        mismo = df["broker"].map(normalizar) == normalizar(broker_id)
        if (~mismo).any():
            avisos.append(f"{int((~mismo).sum())} fila(s) de posiciones son de otro broker y se ignoran.")
        df = df[mismo]
    df = df.reset_index(drop=True)
    df["participaciones"] = df["participaciones"].map(_num)
    df["precio_medio"] = df["precio_medio"].map(_num)
    incompletas = df["participaciones"].isna() | (df["participaciones"] <= 0)
    if incompletas.any():
        avisos.append(f"{int(incompletas.sum())} fila(s) sin participaciones válidas se ignoran: "
                      + ", ".join(df.loc[incompletas, "nombre"].map(str)))
        df = df[~incompletas].reset_index(drop=True)
    return df, avisos


def cargar_alias(ruta: Path | str | None = None) -> dict[str, str]:
    """Lee config/nombres_broker.yaml: {nombre normalizado en la app: ticker}."""
    ruta = Path(ruta) if ruta else DIR_CONFIG / "nombres_broker.yaml"
    if not ruta.exists():
        return {}
    crudo = (yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}).get("nombres") or {}
    return {normalizar(k): str(v).strip() for k, v in crudo.items() if v and str(v).strip() and "?" not in str(v)}


def emparejar(isin, nombre, productos: list[Producto], alias: dict[str, str] | None = None) -> tuple[Producto | None, str]:
    """Empareja una fila con un producto: 1º por ISIN, 2º por nombre exacto o por config/nombres_broker.yaml,
    3º por nombre parecido (sin mayúsculas ni acentos).

    Devuelve (producto o None, aviso). El aviso es '' si todo va bien.
    """
    isin = str(isin or "").strip().upper()
    if isin:
        for p in productos:
            if p.isin and p.isin.upper() == isin:
                return p, ""
    n = normalizar(nombre)
    for p in productos:
        if n and normalizar(p.nombre) == n:
            return p, ""
    if alias is None:
        alias = cargar_alias()
    tk = alias.get(n)
    if tk:
        for p in productos:
            if p.ticker == tk:
                return p, ""
    if len(n) >= 3:
        cand = []
        for p in productos:
            pn = normalizar(p.nombre)
            base = normalizar(p.ticker.split(".")[0].split("-")[0])
            if n in pn or pn in n or n == base:
                cand.append(p)
        if len(cand) == 1:
            return cand[0], ""
        if len(cand) > 1:
            return None, f"posición no reconocida: '{nombre}' coincide con varios productos ({', '.join(c.ticker for c in cand)})"
    return None, f"posición no reconocida: '{nombre}' (ISIN '{isin or '-'}')"


def ultimos_precios(ruta: Path | str | None = None) -> dict[str, tuple[float, str]]:
    """Último precio (EUR, cierre de mes) de cada ticker en la caché: {ticker: (precio, 'AAAA-MM')}."""
    ruta = Path(ruta) if ruta else RUTA_PRECIOS
    if not ruta.exists():
        return {}
    df = pd.read_csv(ruta, index_col="mes")
    out = {}
    for t in df.columns:
        s = df[t].dropna()
        if len(s):
            out[t] = (float(s.iloc[-1]), str(s.index[-1]))
    return out


@dataclass
class Cartera:
    lotes: pd.DataFrame                     # un lote por fila, con 'ticker' ('' si no reconocido)
    posiciones: pd.DataFrame                # una fila por ticker (índice) + filas "?nombre" no reconocidas
    avisos: list[str] = field(default_factory=list)
    fecha_precio: str = ""
    vacia: bool = True

    @property
    def total(self) -> float:
        return float(self.posiciones["valor"].sum()) if len(self.posiciones) else 0.0

    def valores(self) -> dict[str, float]:
        """Valor por ticker (solo posiciones reconocidas)."""
        p = self.posiciones[self.posiciones["reconocida"].astype(bool)]
        return {t: float(v) for t, v in p["valor"].items()}


def cargar_cartera(productos: list[Producto], broker_id: str | None = None,
                   ruta_posiciones=None, precios: dict | None = None) -> Cartera:
    lotes, avisos = leer_posiciones(ruta_posiciones, broker_id)
    cols = ["nombre", "participaciones", "coste", "precio", "valor", "reconocida"]
    if lotes.empty:
        avisos.append("El fichero de posiciones está vacío: no hay posiciones que seguir.")
        return Cartera(lotes.assign(ticker=""), pd.DataFrame(columns=cols), avisos, "", True)
    precios = ultimos_precios() if precios is None else precios
    alias = cargar_alias()
    tickers, filas = [], {}
    for _, r in lotes.iterrows():
        prod, av = emparejar(r["ISIN"], r["nombre"], productos, alias)
        coste = r["participaciones"] * r["precio_medio"] if pd.notna(r["precio_medio"]) else float("nan")
        if prod is None:
            avisos.append(av + ": cuenta para el total pero no tiene objetivo")
            clave = "?" + str(r["nombre"])
            nombre, reconocida, precio, fecha = str(r["nombre"]), False, float("nan"), ""
        else:
            clave, nombre, reconocida = prod.ticker, prod.nombre, True
            precio, fecha = precios.get(prod.ticker, (float("nan"), ""))
            if pd.isna(precio):
                avisos.append(f"No hay precio en la caché para {prod.ticker}: se valora al precio medio de compra")
        tickers.append(clave if reconocida else "")
        f = filas.setdefault(clave, {"nombre": nombre, "participaciones": 0.0, "coste": 0.0, "precio": precio,
                                     "valor": 0.0, "reconocida": reconocida, "fecha": fecha})
        f["participaciones"] += r["participaciones"]
        f["coste"] += 0.0 if pd.isna(coste) else coste
        if pd.isna(precio):   # sin precio de mercado: se valora al coste
            f["valor"] += 0.0 if pd.isna(coste) else coste
        else:
            f["valor"] += r["participaciones"] * precio
    if lotes["precio_medio"].isna().any():
        avisos.append("Hay lotes sin precio medio: el coste y la plusvalía de esos lotes no son fiables.")
    pos = pd.DataFrame.from_dict(filas, orient="index")
    fechas = sorted({f for f in pos["fecha"] if f})
    fecha = fechas[-1] if fechas else ""
    return Cartera(lotes.assign(ticker=tickers), pos.drop(columns="fecha"), avisos, fecha, False)


# ---------------------------------------------------------------- seguimiento
def seguimiento(c: Cartera, objetivos: dict[str, float], productos: dict[str, Producto] | None = None) -> pd.DataFrame:
    """Tabla por activo: participaciones, coste, valor, plusvalía, pesos y desviación (en tanto por uno)."""
    total = c.total
    filas = {}
    for k, r in c.posiciones.iterrows():
        obj = objetivos.get(k, 0.0) if r["reconocida"] else 0.0
        peso = r["valor"] / total if total else 0.0
        filas[k] = {"nombre": r["nombre"], "participaciones": r["participaciones"], "coste": r["coste"],
                    "valor": r["valor"], "plusvalia": r["valor"] - r["coste"],
                    "plusvalia_pct": (r["valor"] / r["coste"] - 1) if r["coste"] else float("nan"),
                    "peso": peso, "objetivo": obj, "desviacion": peso - obj, "reconocida": r["reconocida"]}
    for t, w in objetivos.items():    # activos del plan que aún no tienes
        if t not in filas and w > 0:
            filas[t] = {"nombre": productos[t].nombre if productos and t in productos else t, "participaciones": 0.0, "coste": 0.0, "valor": 0.0, "plusvalia": 0.0,
                        "plusvalia_pct": float("nan"), "peso": 0.0, "objetivo": w, "desviacion": -w, "reconocida": True}
    return pd.DataFrame.from_dict(filas, orient="index")


# ---------------------------------------------------------------- reparto
def repartir(valores: dict[str, float], pesos: dict[str, float], dinero: float, total_final: float) -> dict[str, float]:
    """Reparte 'dinero' entre los activos del plan rellenando huecos. Devuelve {ticker: importe}.

    total_final = valor de toda la cartera después de invertir. Objetivo T_i = w_i x total_final.
    """
    if dinero <= 0:
        return {t: 0.0 for t in pesos}
    huecos = {t: max(0.0, w * total_final - valores.get(t, 0.0)) for t, w in pesos.items()}
    s = sum(huecos.values())
    if s <= 0:
        sw = sum(pesos.values())
        return {t: dinero * w / sw for t, w in pesos.items()}
    if s >= dinero:
        return {t: dinero * h / s for t, h in huecos.items()}
    sw = sum(pesos.values())
    resto = dinero - s       # (no debería ocurrir, pero por si acaso) el resto según pesos objetivo
    return {t: huecos[t] + resto * pesos[t] / sw for t in pesos}


def agrupar_minimos(importes: dict[str, float], minimo: float) -> tuple[dict[str, float], list[str]]:
    """Los importes por debajo del mínimo por orden se suman al activo con más importe (más hueco)."""
    avisos: list[str] = []
    if minimo <= 0:
        return dict(importes), avisos
    out = dict(importes)
    pequenos = [t for t, v in out.items() if 0 < v < minimo]
    if not pequenos:
        return out, avisos
    mayor = max(out, key=out.get)
    movido = 0.0
    for t in pequenos:
        if t == mayor:
            continue
        movido += out[t]
        out[t] = 0.0
    out[mayor] += movido
    if out[mayor] < minimo:
        avisos.append(f"Ni siquiera la aportación al activo con más hueco ({mayor}) llega al mínimo por orden "
                      f"({minimo:.2f} €); quizá convenga acumular varios meses.")
    return out, avisos


@dataclass
class Propuesta:
    reparto: dict[str, float]               # tanto por uno de la aportación (suma 1), por ticker del plan
    importes: dict[str, float]              # euros por ticker (con la referencia si no hay importe)
    importe_base: float                     # aportación sobre la que se calcula
    es_referencia: bool                     # True si no se dio importe y se usó uno de referencia
    ventas: list[dict] = field(default_factory=list)    # {ticker, nombre, participaciones, importe, precio}
    avisos: list[str] = field(default_factory=list)
    compras_con_ventas: float = 0.0         # dinero total a repartir (aportación + ventas)


def proponer(c: Cartera, pesos: dict[str, float], importe: float | None = None, referencia_pct: float = 0.05,
             minimo_orden: float = 0.0, umbral_venta: float | None = None,
             productos: dict[str, Producto] | None = None) -> Propuesta:
    """Reparto de la aportación; si umbral_venta no es None, también propone ventas (rebalanceo)."""
    avisos: list[str] = []
    V = c.total
    es_ref = not importe
    A = float(importe) if importe else (V * referencia_pct if V > 0 else 1.0)
    ventas: list[dict] = []
    valores = c.valores()
    if V <= 0:
        reparto = {t: w / sum(pesos.values()) for t, w in pesos.items()}
        imp = {t: A * v for t, v in reparto.items()}
        if c.vacia:
            avisos.append("Sin posiciones: el reparto es igual a los pesos objetivo.")
        return Propuesta(reparto, imp, A, es_ref, ventas, avisos, A)

    S = 0.0
    if umbral_venta is not None:
        for t, v in list(valores.items()):
            w = pesos.get(t, 0.0)
            if v / V - w > umbral_venta:
                venta = v - w * V                       # lo justo para volver al objetivo
                precio = float(c.posiciones.loc[t, "precio"])
                if pd.isna(precio) or precio <= 0:
                    avisos.append(f"{t}: sin precio de mercado, no puedo calcular las participaciones a vender")
                    continue
                part = min(venta / precio, float(c.posiciones.loc[t, "participaciones"]))
                ventas.append({"ticker": t, "nombre": c.posiciones.loc[t, "nombre"], "participaciones": part,
                               "importe": venta, "precio": precio})
                valores[t] = v - venta
                S += venta
        if ventas:
            avisos.append("Vender genera plusvalías (o minusvalías) tributables. La estimación fiscal (FIFO) "
                          "sale justo debajo de las ventas; consulta antes de vender.")
    dinero = A + S
    imp = repartir(valores, pesos, dinero, V + A)
    if minimo_orden > 0:
        if es_ref:
            avisos.append("El mínimo por orden solo se aplica si das --importe; con el importe de referencia se ignora.")
        else:
            imp, av = agrupar_minimos(imp, minimo_orden)
            avisos += av
    reparto = {t: v / dinero for t, v in imp.items()}
    return Propuesta(reparto, imp, A, es_ref, ventas, avisos, dinero)
