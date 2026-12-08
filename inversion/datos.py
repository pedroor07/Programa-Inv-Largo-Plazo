"""Descarga y caché de datos de mercado.

- Precios mensuales de Yahoo Finance (ajustados por dividendos), convertidos a EUR.
- Factores de Fama-French (Kenneth French Data Library), mensuales, en tanto por uno.
- Tipo libre de riesgo en EUR: Euribor 3 meses del BCE; si falla, rentabilidad del ETF monetario XEON.

Todas las series usan un índice mensual (pandas Period 'M'). El mes en curso, que aún no ha
terminado, se descarta. Los datos se guardan en data/ para no descargarlos cada vez.
"""
from __future__ import annotations

import io
import logging
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .config import RAIZ

DIR_DATOS = RAIZ / "data"
URL_FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/{nombre}_CSV.zip"
URL_EURIBOR = (
    "https://data-api.ecb.europa.eu/service/data/FM/M.U2.EUR.RT.MM.EURIBOR3MD_.HSTA"
    "?format=csvdata&startPeriod={inicio}"
)
FICHEROS_FRENCH = {
    "Developed": ("Developed_5_Factors", "Developed_Mom_Factor"),
    "Europe": ("Europe_5_Factors", "Europe_Mom_Factor"),
}

logging.getLogger("yfinance").setLevel(logging.CRITICAL)


@dataclass
class Resultado:
    """Datos + avisos para el usuario."""
    datos: pd.DataFrame
    avisos: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- utilidades de caché
def _cache_valida(ruta: Path, dias: float) -> bool:
    return ruta.exists() and (time.time() - ruta.stat().st_mtime) < dias * 86400


def _guardar(df: pd.DataFrame, ruta: Path) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(ruta, index_label="mes")


def _leer(ruta: Path) -> pd.DataFrame:
    df = pd.read_csv(ruta, index_col="mes")
    df.index = pd.PeriodIndex(df.index, freq="M")
    return df


def mes_actual() -> pd.Period:
    return pd.Timestamp.today().to_period("M")


def _a_mensual(serie: pd.Series) -> pd.Series:
    """Índice de fechas -> índice mensual (Period), quitando zona horaria y el mes en curso."""
    idx = pd.DatetimeIndex(serie.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    s = pd.Series(serie.values, index=idx.to_period("M"))
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s[s.index < mes_actual()]


# ---------------------------------------------------------------- precios
def _descargar_ticker(ticker: str, inicio: str) -> tuple[pd.Series, str | None]:
    import yfinance as yf

    tk = yf.Ticker(ticker)
    h = tk.history(start=inicio, interval="1mo", auto_adjust=True)
    if h is None or h.empty:
        return pd.Series(dtype=float), None
    divisa = (tk.history_metadata or {}).get("currency")
    return _a_mensual(h["Close"].dropna()), divisa


def _tipo_cambio(divisa: str, inicio: str) -> pd.Series:
    """Unidades de 'divisa' por 1 EUR, mensual (p. ej. USD por EUR)."""
    serie, _ = _descargar_ticker(f"EUR{divisa}=X", inicio)
    return serie


def convertir_a_eur(precios: pd.Series, divisa: str, eur_x: pd.Series | None) -> pd.Series:
    """Convierte una serie de precios en 'divisa' a EUR. eur_x = unidades de divisa por 1 EUR."""
    if divisa == "EUR":
        return precios
    if divisa in ("GBp", "GBX"):  # peniques
        precios = precios / 100
    if eur_x is None or eur_x.empty:
        raise ValueError(f"No hay tipo de cambio EUR/{divisa}")
    return (precios / eur_x.reindex(precios.index)).dropna()


def descargar_precios(
    tickers: list[str], anios: int = 10, dias_cache: float = 7, refrescar: bool = False,
    ruta: Path = DIR_DATOS / "precios_eur.csv", descargar=_descargar_ticker,
) -> Resultado:
    """Precios mensuales en EUR (ajustados por dividendos) de los tickers pedidos."""
    avisos: list[str] = []
    cache = _leer(ruta) if ruta.exists() else pd.DataFrame()
    faltan = [t for t in tickers if t not in cache.columns]
    if not refrescar and _cache_valida(ruta, dias_cache) and not faltan:
        return Resultado(cache[tickers], avisos)

    inicio = (pd.Timestamp.today() - pd.DateOffset(years=anios, months=1)).strftime("%Y-%m-01")
    a_bajar = tickers if (refrescar or not _cache_valida(ruta, dias_cache)) else faltan
    series: dict[str, pd.Series] = {}
    cambios: dict[str, pd.Series] = {}
    for t in a_bajar:
        try:
            s, divisa = descargar(t, inicio)
        except Exception as e:  # red caída, ticker retirado…
            avisos.append(f"{t}: error al descargar ({type(e).__name__})")
            continue
        if s.empty:
            avisos.append(f"{t}: Yahoo no devuelve precios; revisa el ticker")
            continue
        divisa = divisa or "EUR"
        if divisa != "EUR":
            clave = "GBP" if divisa in ("GBp", "GBX") else divisa
            if clave not in cambios:
                cambios[clave] = descargar(f"EUR{clave}=X", inicio)[0]
            s = convertir_a_eur(s, divisa, cambios[clave])
            avisos.append(f"{t}: cotiza en {divisa}; convertido a EUR")
        series[t] = s

    nuevos = pd.DataFrame(series)
    if not cache.empty:
        cache = cache.drop(columns=[c for c in nuevos.columns if c in cache.columns])
        nuevos = cache.join(nuevos, how="outer") if not nuevos.empty else cache
    if not nuevos.empty:
        nuevos = nuevos.sort_index()
        _guardar(nuevos, ruta)
    for t in tickers:
        if t in nuevos.columns:
            n = nuevos[t].notna().sum()
            if n < 36:
                avisos.append(f"{t}: solo {n} meses de historia (pocos para estimar con fiabilidad)")
    disponibles = [t for t in tickers if t in nuevos.columns]
    return Resultado(nuevos[disponibles] if disponibles else pd.DataFrame(), avisos)


def rentabilidades(precios: pd.DataFrame) -> pd.DataFrame:
    """Rentabilidad mensual simple de cada columna (los huecos iniciales se quedan en NaN)."""
    return precios.pct_change(fill_method=None).iloc[1:]


# ---------------------------------------------------------------- factores Fama-French
def leer_csv_french(texto: str) -> pd.DataFrame:
    """Extrae la tabla MENSUAL de un CSV de la Kenneth French Data Library (en tanto por uno)."""
    lineas = texto.splitlines()
    filas, columnas, dentro = [], None, False
    for linea in lineas:
        celdas = [c.strip() for c in linea.split(",")]
        if not dentro:
            if len(celdas) > 1 and celdas[0] == "" and all(celdas[1:]):
                columnas, dentro = celdas[1:], True
            continue
        if len(celdas[0]) == 6 and celdas[0].isdigit():
            filas.append([celdas[0]] + celdas[1:])
        else:
            break  # fin de la sección mensual (empiezan los datos anuales)
    if not columnas or not filas:
        raise ValueError("Formato de fichero de French no reconocido")
    df = pd.DataFrame(filas, columns=["mes"] + columnas).set_index("mes")
    df.index = pd.PeriodIndex(pd.to_datetime(df.index, format="%Y%m"), freq="M")
    df = df.astype(float).replace(-99.99, np.nan) / 100
    df.columns = [c.replace("Mom", "WML").strip() for c in df.columns]
    return df


def _bajar_french(nombre: str) -> pd.DataFrame:
    r = requests.get(URL_FRENCH.format(nombre=nombre), timeout=60)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    return leer_csv_french(z.read(z.namelist()[0]).decode("latin-1"))


def descargar_factores(
    region: str = "Developed", dias_cache: float = 7, refrescar: bool = False,
    directorio: Path = DIR_DATOS,
) -> Resultado:
    """Factores mensuales Mkt-RF, SMB, HML, RMW, CMA, WML y RF (en USD, tanto por uno)."""
    ruta = directorio / f"factores_{region.lower()}.csv"
    if not refrescar and _cache_valida(ruta, dias_cache):
        return Resultado(_leer(ruta))
    avisos = []
    try:
        cinco, mom = (_bajar_french(n) for n in FICHEROS_FRENCH[region])
        df = cinco.join(mom, how="left")
        _guardar(df, ruta)
    except Exception as e:
        if ruta.exists():
            avisos.append(f"No se pudo actualizar los factores ({type(e).__name__}); uso la copia guardada")
            df = _leer(ruta)
        else:
            raise RuntimeError(f"No se pudieron descargar los factores de French: {e}") from e
    ultimo = df.index.max()
    if (mes_actual() - ultimo).n > 4:
        avisos.append(f"Los factores de French solo llegan hasta {ultimo}")
    return Resultado(df, avisos)


# ---------------------------------------------------------------- tipo libre de riesgo en EUR
def _bajar_euribor(inicio: str) -> pd.Series:
    r = requests.get(URL_EURIBOR.format(inicio=inicio), timeout=30)
    r.raise_for_status()
    d = pd.read_csv(io.StringIO(r.text))
    s = pd.Series(d["OBS_VALUE"].astype(float).values,
                  index=pd.PeriodIndex(d["TIME_PERIOD"], freq="M"))
    # tipo anual en % -> rentabilidad mensual equivalente
    return ((1 + s / 100) ** (1 / 12) - 1).sort_index()


def libre_riesgo_eur(
    anios: int = 10, respaldo: str = "XEON.DE", dias_cache: float = 7, refrescar: bool = False,
    directorio: Path = DIR_DATOS,
) -> Resultado:
    """Rentabilidad mensual libre de riesgo en EUR (columna 'RF_EUR')."""
    ruta = directorio / "libre_riesgo_eur.csv"
    if not refrescar and _cache_valida(ruta, dias_cache):
        return Resultado(_leer(ruta))
    avisos = []
    inicio = (pd.Timestamp.today() - pd.DateOffset(years=anios, months=1)).strftime("%Y-%m")
    try:
        s = _bajar_euribor(inicio)
        fuente = "Euribor 3M (BCE)"
    except Exception as e:
        try:
            precios, _ = _descargar_ticker(respaldo, inicio + "-01")
        except Exception:
            precios = pd.Series(dtype=float)
        if precios.empty:
            if ruta.exists():
                return Resultado(_leer(ruta), [
                    "No se pudo actualizar el tipo libre de riesgo (BCE y ETF de respaldo sin "
                    "respuesta); uso la copia guardada"])
            raise RuntimeError("No se pudo obtener el tipo libre de riesgo en EUR") from e
        s = precios.pct_change().dropna()
        fuente = f"rentabilidad del ETF monetario {respaldo}"
        avisos.append(f"El BCE no responde ({type(e).__name__}); tipo libre de riesgo = {fuente}")
    s = s[s.index < mes_actual()]
    df = pd.DataFrame({"RF_EUR": s})
    df.attrs["fuente"] = fuente
    _guardar(df, ruta)
    ruta.with_suffix(".fuente.txt").write_text(fuente, encoding="utf-8")
    return Resultado(df, avisos)


# ---------------------------------------------------------------- factores en EUR
def factores_en_eur(factores: pd.DataFrame, usd_por_eur: pd.Series, rf_eur: pd.Series) -> pd.DataFrame:
    """Pasa el factor de mercado de French (USD) al punto de vista de un inversor en EUR.

    Mercado en EUR = (1 + Mkt-RF + RF en USD) × (variación del dólar frente al euro) − 1,
    y su exceso se calcula sobre el tipo libre de riesgo en EUR.
    SMB, HML, RMW, CMA y WML son diferencias entre carteras (largo − corto): el efecto de la
    divisa casi se anula, así que se usan tal cual.
    """
    mercado_usd = factores["Mkt-RF"] + factores["RF"]
    fx = usd_por_eur.reindex(factores.index)
    efecto_divisa = fx.shift(1) / fx  # >1 si el dólar se aprecia frente al euro
    mercado_eur = (1 + mercado_usd) * efecto_divisa - 1
    salida = factores.drop(columns=["Mkt-RF", "RF"]).copy()
    salida.insert(0, "Mkt-RF", mercado_eur - rf_eur.reindex(factores.index))
    salida["RF"] = rf_eur.reindex(factores.index)
    return salida.dropna(subset=["Mkt-RF", "RF"])


# ---------------------------------------------------------------- todo junto
@dataclass
class DatosMercado:
    precios: pd.DataFrame          # precios mensuales en EUR
    rentabilidades: pd.DataFrame   # rentabilidades mensuales en EUR
    factores: pd.DataFrame         # Mkt-RF (EUR), SMB, HML, RMW, CMA, WML, RF (EUR)
    benchmark: str
    fuente_rf: str
    avisos: list[str]


def cargar_datos(tickers: list[str], plan: dict, refrescar: bool = False) -> DatosMercado:
    cfg = plan.get("datos", {})
    anios = cfg.get("anios_historia", 10)
    dias = cfg.get("dias_validez_cache", 7)
    benchmark = cfg.get("benchmark", "EUNL.DE")
    respaldo = cfg.get("libre_riesgo_respaldo", "XEON.DE")
    region = plan.get("factores", {}).get("region", "Developed")

    todos = list(dict.fromkeys(tickers + [benchmark]))
    precios = descargar_precios(todos, anios, dias, refrescar)
    fact = descargar_factores(region, dias, refrescar)
    rf = libre_riesgo_eur(anios, respaldo, dias, refrescar)

    ruta_fx = DIR_DATOS / "usd_por_eur.csv"
    avisos_fx: list[str] = []
    if not refrescar and _cache_valida(ruta_fx, dias):
        fx = _leer(ruta_fx)["EURUSD"]
    else:
        inicio = (pd.Timestamp.today() - pd.DateOffset(years=anios, months=1)).strftime("%Y-%m-01")
        try:
            fx, _ = _descargar_ticker("EURUSD=X", inicio)
        except Exception:
            fx = pd.Series(dtype=float)
        if not fx.empty:
            _guardar(pd.DataFrame({"EURUSD": fx}), ruta_fx)
        elif ruta_fx.exists():  # no machacar una copia buena con una descarga vacía
            fx = _leer(ruta_fx)["EURUSD"]
            avisos_fx.append("No se pudo actualizar el tipo de cambio EUR/USD; uso la copia guardada")
        else:
            raise RuntimeError("No se pudo descargar el tipo de cambio EUR/USD")

    fuente_rf = rf.datos.attrs.get("fuente") or _fuente_rf_guardada(rf.datos)
    factores = factores_en_eur(fact.datos, fx, rf.datos["RF_EUR"])
    avisos = precios.avisos + fact.avisos + rf.avisos + avisos_fx
    if benchmark not in precios.datos.columns:
        avisos.append(f"No hay datos del índice de referencia {benchmark}")
    return DatosMercado(
        precios=precios.datos, rentabilidades=rentabilidades(precios.datos), factores=factores,
        benchmark=benchmark, fuente_rf=fuente_rf, avisos=avisos,
    )


def _fuente_rf_guardada(df: pd.DataFrame) -> str:
    ruta = DIR_DATOS / "libre_riesgo_eur.fuente.txt"
    return ruta.read_text(encoding="utf-8") if ruta.exists() else "desconocida"
