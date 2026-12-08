"""Fase 3: rendimiento esperado de cada activo (histórico ajustado + previsiones de terceros).

PASO 1. Primas de factores a largo plazo
    Se usa la serie COMPLETA de Fama-French (Developed, desde 1990, en USD):
    prima anual = media mensual de toda la serie x 12 (suma simple, sin capitalizar),
    para Mkt-RF, SMB, HML, RMW, CMA y WML. Cuanta más historia, menos ruido tiene la prima.
    Tipo libre de riesgo actual = media de los últimos 12 meses de RF (en EUR) x 12.

PASO 2. Rendimiento histórico ajustado (anual, neto de costes porque los precios ya lo son)
    mu_hist = rf + beta x prima_mercado + suma(carga_f x prima_f) + alpha
    - alpha = alpha_reducido_anual SOLO si el alpha es fiable; si no, 0.
    - Si el R² de la regresión es bajo (< 0,3), las cargas SMB..WML no son fiables: se usa
      solo la beta (modelo CAPM) y las cargas pasan a valer 0 (también en el optimizador).

PASO 3. Previsiones de terceros (Black-Litterman simplificado)
    - Vista de un activo = rentabilidad_anual de su clase (previsiones.yaml) - TER del producto.
      Solo cuentan previsiones con cifra, fuente y confirmado: true.
    - Prior (punto de partida) = mu_hist. Sigma = covarianza anual de los activos candidatos.
    - Fórmula:   mu_final = mu_hist + tau x Sigma x P' x (tau x P x Sigma x P' + Omega)^-1 x (q - P x mu_hist)
        tau = 0,05;  P = una fila por activo con vista;  q = vistas;  Omega diagonal.
    - Confianza efectiva de cada vista:  lambda = raiz(confianza x peso_previsiones)
      (confianza 0 o peso 0 -> la vista no cuenta; confianza 1 y peso 1 -> la vista manda del todo;
      confianza 0,5 y peso 0,5 -> lambda = 0,5).
    - Omega_ii = n_clase x tau x Sigma_ii x (1 - lambda) / lambda. Con ello, para un activo con
      vista, mu_final queda en  mu_hist + lambda x (vista - mu_hist), es decir, a "lambda" del camino
      (a medio camino con lambda = 0,5). n_clase = nº de activos con vista en la misma clase
      (evita que varios ETF casi idénticos cuenten como evidencia independiente).
      Los activos sin vista también se mueven algo si están correlacionados con los que sí la tienen.
    - accion_individual y cripto nunca usan previsión (no hay previsiones fiables): solo modelo factorial.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import yaml

from .config import DIR_CONFIG, FACTORES, Producto
from .datos import descargar_factores

COLS_PRIMAS = ["Mkt-RF", *FACTORES]
CLASES_SIN_PREVISION = {"accion_individual", "cripto", "apalancado"}
TAU = 0.05


# ---------------------------------------------------------------- paso 1
def primas_factores(region: str = "Developed", french: pd.DataFrame | None = None) -> pd.Series:
    """Prima anual de cada factor = media de la serie completa de French x 12 (en tanto por uno)."""
    if french is None:
        french = descargar_factores(region).datos
    cols = [c for c in COLS_PRIMAS if c in french.columns]
    return french[cols].mean(skipna=True) * 12


def rf_actual(factores: pd.DataFrame) -> float:
    """Tipo libre de riesgo anual actual = media de los últimos 12 meses de RF (EUR) x 12."""
    return float(factores["RF"].dropna().tail(12).mean() * 12)


# ---------------------------------------------------------------- paso 2
def rendimiento_historico(
    modelo: pd.DataFrame, primas: pd.Series, rf: float, r2_bajo: float = 0.3,
) -> pd.DataFrame:
    """Rendimiento histórico ajustado por activo. Excluye (no incluye) los activos sin modelo.

    Devuelve, indexado por ticker: mu_hist, beta, SMB..WML (cargas USADAS, 0 si R² bajo),
    alpha_usado, r2, notas.
    """
    filas = {}
    for t, m in modelo.iterrows():
        if pd.isna(m["beta"]):
            continue
        notas = []
        r2_ok = not (pd.notna(m["r2"]) and m["r2"] < r2_bajo)
        cargas = {}
        for f in FACTORES:
            c = m[f] if (r2_ok and pd.notna(m[f])) else 0.0
            cargas[f] = float(c)
        if not r2_ok:
            notas.append("R² bajo: solo beta (CAPM)")
        alpha = float(m["alpha_reducido_anual"]) if bool(m["fiable_alpha"]) and pd.notna(m["alpha_reducido_anual"]) else 0.0
        mu = rf + m["beta"] * primas["Mkt-RF"] + sum(cargas[f] * primas.get(f, 0.0) for f in FACTORES) + alpha
        filas[t] = {"mu_hist": float(mu), "beta": float(m["beta"]), **cargas,
                    "alpha_usado": alpha, "r2": float(m["r2"]), "notas": "; ".join(notas)}
    cols = ["mu_hist", "beta", *FACTORES, "alpha_usado", "r2", "notas"]
    return pd.DataFrame.from_dict(filas, orient="index", columns=cols) if filas else pd.DataFrame(columns=cols)


# ---------------------------------------------------------------- paso 3
def cargar_previsiones(ruta=DIR_CONFIG / "previsiones.yaml") -> tuple[dict[str, dict], list[str]]:
    """Lee previsiones.yaml. Devuelve (previsiones válidas por clase, avisos).

    Válida = rentabilidad_anual no vacía, fuente no vacía y confirmado: true.
    """
    avisos = []
    try:
        with open(ruta, encoding="utf-8") as f:
            crudo = (yaml.safe_load(f) or {}).get("previsiones") or {}
    except FileNotFoundError:
        return {}, [f"No encuentro {ruta}: se usa solo el histórico"]
    validas = {}
    for clase, p in crudo.items():
        if p.get("rentabilidad_anual") is None:
            continue
        if not str(p.get("fuente") or "").strip():
            avisos.append(f"Previsión de {clase}: falta la fuente, no se usa")
        elif not p.get("confirmado", False):
            avisos.append(f"Previsión de {clase}: sin confirmar (confirmado: false), no se usa")
        else:
            validas[clase] = p
    return validas, avisos


def combinar_previsiones(
    hist: pd.DataFrame, productos: dict[str, Producto], sigma: pd.DataFrame,
    previsiones: dict[str, dict], peso: float = 0.5, tau: float = TAU,
) -> tuple[pd.DataFrame, list[str]]:
    """Black-Litterman simplificado (ver fórmula arriba).

    Devuelve (tabla con mu_hist, mu_prev [NaN si no hay vista], mu_final, fuente; avisos).
    """
    tickers = list(hist.index)
    pi = hist["mu_hist"].to_numpy(float)
    S = sigma.loc[tickers, tickers].to_numpy(float)
    avisos: list[str] = []

    q, lam, filas, fuente = {}, {}, [], {t: "histórico" for t in tickers}
    for i, t in enumerate(tickers):
        prod = productos[t]
        if prod.clase in CLASES_SIN_PREVISION or prod.clase not in previsiones:
            continue
        p = previsiones[prod.clase]
        if prod.ter is None:
            avisos.append(f"{prod.nombre}: TER sin rellenar; la vista se usa sin descontar costes")
        q[i] = float(p["rentabilidad_anual"]) - (prod.ter or 0.0) / 100.0
        conf = float(p.get("confianza", 0.5))
        lam[i] = float(np.sqrt(max(conf, 0.0) * max(peso, 0.0)))
        if lam[i] > 0:
            filas.append(i)
            fuente[t] = f"hist.+prev. ({p['fuente']})"
    mu_prev = pd.Series(np.nan, index=tickers)
    for i, v in q.items():
        mu_prev.iloc[i] = v
    mu_final = pi.copy()
    if filas:
        n_clase = {}
        for i in filas:
            n_clase[productos[tickers[i]].clase] = n_clase.get(productos[tickers[i]].clase, 0) + 1
        P = np.zeros((len(filas), len(tickers)))
        for r, i in enumerate(filas):
            P[r, i] = 1.0
        qv = np.array([q[i] for i in filas])
        lv = np.array([min(lam[i], 1.0) for i in filas])
        diag = np.array([tau * S[i, i] for i in filas])
        omega = np.array([
            max(n_clase[productos[tickers[i]].clase] * d * (1 - l) / l, 1e-6 * d)
            for i, d, l in zip(filas, diag, lv)
        ])
        A = tau * P @ S @ P.T + np.diag(omega)
        mu_final = pi + tau * S @ P.T @ np.linalg.solve(A, qv - P @ pi)
    tabla = pd.DataFrame({"mu_hist": pi, "mu_prev": mu_prev.to_numpy(), "mu_final": mu_final,
                          "fuente": pd.Series(fuente)[tickers].to_numpy()}, index=tickers)

    sin = sorted({productos[t].clase for t in tickers
                  if productos[t].clase not in CLASES_SIN_PREVISION and not tabla.loc[t, "fuente"].startswith("hist.+")})
    if sin:
        avisos.append("Sin previsión válida (cifra + fuente + confirmada) para: " + ", ".join(sin)
                      + ". En esas clases solo se usa el histórico.")
    indiv = sorted({productos[t].clase for t in tickers if productos[t].clase in CLASES_SIN_PREVISION})
    if indiv:
        avisos.append("Acciones individuales y cripto: no hay previsiones fiables, solo modelo factorial "
                      "(mayor incertidumbre en su rendimiento esperado).")
    return tabla, avisos
