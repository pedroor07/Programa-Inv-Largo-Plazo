"""Fase 2: beta de mercado, cargas factoriales y alpha de cada activo.

Para cada activo se hace una regresión (mínimos cuadrados) de su exceso de rentabilidad
mensual (rentabilidad - tipo libre de riesgo) sobre:
    exceso del mercado (EUNL.DE, MSCI World en EUR) + SMB, HML, RMW, CMA, WML.
La pendiente del mercado es la beta, las demás son las cargas factoriales y el término
independiente es el alpha (lo que el activo da de más o de menos que lo explicado por los factores).
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
import statsmodels.api as sm

from .config import FACTORES, Producto
from .datos import DatosMercado

# El índice de referencia regresado contra sí mismo da un R² trivial (0/0): aviso técnico sin interés
warnings.filterwarnings("ignore", message="invalid value encountered in scalar divide",
                        category=RuntimeWarning, module="statsmodels")

COLUMNAS = ["beta", *FACTORES, "alpha_mensual", "alpha_anual", "t_alpha",
            "alpha_reducido_anual", "r2", "meses", "fiable_alpha", "notas"]
TIPOS_ALPHA_DUDOSO = {"cripto", "materia_prima"}


def estimar_modelo(
    datos: DatosMercado, productos: list[Producto], factores=tuple(FACTORES),
    min_meses: int = 36, k_shrink: float = 4.0, r2_bajo: float = 0.3,
    k_shrink_acciones: float = 16.0,
) -> pd.DataFrame:
    """Devuelve un DataFrame indexado por ticker con beta, cargas, alpha, t, R² y marcas.

    - El benchmark (EUNL.DE) también se estima (sale beta = 1 y alpha 0 por construcción).
    - alpha_anual = (1 + alpha_mensual)**12 - 1 (capitalizado, coherente con rentabilidades
      que se componen mes a mes).
    - t_alpha usa errores estándar HAC (Newey-West, 3 retardos): las rentabilidades mensuales
      pueden tener algo de autocorrelación y varianza cambiante, y los errores normales darían
      un t demasiado optimista.
    - alpha_reducido_anual = alpha_anual * t² / (t² + k)  (k = k_shrink; k_shrink_acciones para tipo 'accion'): con |t| = 2 se queda a la mitad,
      con t menor se reduce más. Un alpha poco significativo vale casi cero.
    """
    factores = list(factores)
    rf = datos.factores["RF"]
    X_todo = pd.DataFrame({"mercado": datos.rentabilidades[datos.benchmark] - rf.reindex(datos.rentabilidades.index)}
                          if datos.benchmark in datos.rentabilidades else {})
    for f in factores:
        X_todo[f] = datos.factores[f]
    filas: dict[str, dict] = {}
    for p in productos:
        fila = {c: np.nan for c in COLUMNAS}
        fila.update(meses=0, fiable_alpha=False, notas="")
        if p.ticker not in datos.rentabilidades or "mercado" not in X_todo:
            fila["notas"] = "sin datos"
            filas[p.ticker] = fila
            continue
        y = datos.rentabilidades[p.ticker] - rf.reindex(datos.rentabilidades.index)
        d = pd.concat([y.rename("y"), X_todo], axis=1).dropna()
        fila["meses"] = len(d)
        if len(d) < min_meses:
            fila["notas"] = "pocos datos"
            filas[p.ticker] = fila
            continue
        X = sm.add_constant(d.drop(columns="y"))
        with warnings.catch_warnings():
            # El índice de referencia regresado contra sí mismo da un R² trivial (0/0): aviso sin interés
            warnings.simplefilter("ignore", RuntimeWarning)
            ols = sm.OLS(d["y"], X).fit()
            hac = sm.OLS(d["y"], X).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
        fila["beta"] = ols.params["mercado"]
        for f in factores:
            fila[f] = ols.params[f]
        a = ols.params["const"]
        t = hac.tvalues["const"]
        if p.ticker == datos.benchmark:  # regresa contra sí mismo: beta 1, alpha 0 (lo demás es ruido numérico)
            a, t = 0.0, 0.0
        elif not np.isfinite(t):
            t = 0.0
        fila.update(alpha_mensual=a, alpha_anual=(1 + a) ** 12 - 1, t_alpha=t, r2=ols.rsquared)
        # acciones individuales: sesgo de selección (son ganadoras elegidas a posteriori) -> reducción más fuerte
        k = k_shrink_acciones if p.tipo == "accion" else k_shrink
        fila["alpha_reducido_anual"] = fila["alpha_anual"] * t**2 / (t**2 + k)
        notas = ["referencia"] if p.ticker == datos.benchmark else []
        if fila["r2"] < r2_bajo:
            notas.append("R² bajo")
        if p.tipo in TIPOS_ALPHA_DUDOSO or fila["r2"] < r2_bajo:
            notas.append("alpha no fiable")
        else:
            fila["fiable_alpha"] = abs(t) >= 2
        if len(d) < 60:
            notas.append("historia corta")
        fila["notas"] = ", ".join(notas)
        filas[p.ticker] = fila
    return pd.DataFrame.from_dict(filas, orient="index")[COLUMNAS]
