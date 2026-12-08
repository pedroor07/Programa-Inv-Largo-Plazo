"""Fase 4: optimizador de cartera con todas las restricciones (cvxpy).

Modo principal ("max-rentabilidad"):
    maximiza el rendimiento esperado  mu'w   con volatilidad anual sqrt(w'Sw) <= vol_max
    (se resta una penalización minúscula EPS_DESEMPATE x w'Sw solo para desempatar: entre carteras
    con el mismo rendimiento se queda la de menor riesgo; no cambia el resultado de forma apreciable).
Modo antiguo ("media-varianza"):
    maximiza   rendimiento_esperado - aversion x varianza    (unidades anuales)
En ambos casos, sujeto a: pesos >= 0 y suman 1; cripto <= máximo; materias primas <= máximo; peso máximo por activo;
límites por bloque; beta = objetivo +- tolerancia; cada factor fijado = objetivo +- tolerancia;
como mucho max_activos activos (cardinalidad, ver resolver()).
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from itertools import combinations

import cvxpy as cp
import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf

from .config import CRIPTO_MAX_ABSOLUTO, FACTORES, Producto

UMBRAL_ACTIVO = 1e-4      # peso por encima del cual un activo "cuenta" para la cardinalidad
PESO_MINIMO = 0.005       # pesos por debajo de 0,5 % se redondean a 0
TOL_NUM = 1e-6
EPS_DESEMPATE = 1e-4      # penalización diminuta 1e-4 x varianza en el modo máxima rentabilidad (desempate)
MODOS = ("max-rentabilidad", "media-varianza")


class InfactibleError(Exception):
    """Las restricciones no se pueden cumplir a la vez. El mensaje explica cuáles fallan."""


# ---------------------------------------------------------------- covarianza
def covarianza_anual(rent: pd.DataFrame, tickers: list[str]) -> tuple[pd.DataFrame, str, str]:
    """Covarianza anual (Ledoit-Wolf, rentabilidades mensuales x 12) en la ventana común.

    Devuelve (matriz, aviso, ventana). El aviso dice qué activo limita la ventana común.
    """
    r = rent[tickers]
    comun = r.dropna()
    if len(comun) < 24:
        raise InfactibleError("La ventana común de los activos es de menos de 24 meses: no se puede estimar la covarianza.")
    lw = LedoitWolf().fit(comun.to_numpy())
    sigma = pd.DataFrame(lw.covariance_ * 12, index=tickers, columns=tickers)
    primero = r.apply(lambda s: s.first_valid_index())
    limita = primero.idxmax()
    ventana = f"{comun.index.min()} a {comun.index.max()} ({len(comun)} meses)"
    aviso = (f"Covarianza calculada en la ventana común {ventana}; la limita {limita} "
             f"(historia desde {primero[limita]}).")
    return sigma, aviso, ventana


# ---------------------------------------------------------------- problema
@dataclass
class Datos:
    tickers: list[str]
    mu: np.ndarray
    sigma: np.ndarray
    beta: np.ndarray
    cargas: dict[str, np.ndarray]
    tipo: list[str]
    bloque: list[str]


def _datos(tabla: pd.DataFrame, sigma: pd.DataFrame, productos: dict[str, Producto]) -> Datos:
    t = list(tabla.index)
    return Datos(
        tickers=t, mu=tabla["mu_final"].to_numpy(float), sigma=sigma.loc[t, t].to_numpy(float),
        beta=tabla["beta"].to_numpy(float), cargas={f: tabla[f].to_numpy(float) for f in FACTORES},
        tipo=[productos[x].tipo for x in t], bloque=[productos[x].bloque for x in t],
    )


def _restricciones(w, d: Datos, p: dict, omitir: frozenset = frozenset()) -> list:
    """Restricciones por grupos. 'omitir' quita grupos (para diagnosticar infactibilidades)."""
    n = len(d.tickers)
    cons = [w >= 0, cp.sum(w) == 1]
    tipo = np.array(d.tipo)
    bloque = np.array(d.bloque)
    if "max_posicion" not in omitir:
        cons.append(w <= p["max_posicion"])
    if "max_accion" not in omitir and p.get("max_accion_individual") is not None and (tipo == "accion").any():
        cons.append(w[tipo == "accion"] <= p["max_accion_individual"])
    if "cripto" not in omitir:
        if (tipo == "cripto").any():
            cons.append(cp.sum(w[tipo == "cripto"]) <= min(p["cripto_max"], CRIPTO_MAX_ABSOLUTO))
    if "materias_primas" not in omitir and (tipo == "materia_prima").any():
        cons.append(cp.sum(w[tipo == "materia_prima"]) <= p["materias_primas_max"])
    if "bloques" not in omitir:
        for b, lim in p["bloques"].items():
            idx = np.where(bloque == b)[0]
            if len(idx):
                s = cp.sum(w[idx])
                cons += [s >= lim["min"], s <= lim["max"]]
            elif lim["min"] > 0:
                cons.append(cp.Constant(0) >= lim["min"])
    if "vol" not in omitir and p.get("modo", "media-varianza") == "max-rentabilidad":
        L = np.linalg.cholesky(d.sigma + 1e-10 * np.eye(n))
        cons.append(cp.sum_squares(L.T @ w) <= p["vol_max"] ** 2)      # volatilidad anual <= vol_max
    if "beta" not in omitir:
        e = d.beta @ w
        cons += [e >= p["beta_objetivo"] - p["beta_tolerancia"], e <= p["beta_objetivo"] + p["beta_tolerancia"]]
    for f, obj in p["factores_objetivo"].items():
        if f not in omitir:
            e = d.cargas[f] @ w
            cons += [e >= obj - p["factores_tolerancia"], e <= obj + p["factores_tolerancia"]]
    return cons


def _resolver_una(d: Datos, p: dict, omitir=frozenset(), permitidos=None, minimo=None):
    """Resuelve el problema continuo. permitidos = índices que pueden tener peso;
    minimo = índices que, si tienen peso, deben tener al menos PESO_MINIMO (los de 'minimo' son todos los permitidos)."""
    n = len(d.tickers)
    w = cp.Variable(n)
    cons = _restricciones(w, d, p, omitir)
    if permitidos is not None:
        fuera = [i for i in range(n) if i not in set(permitidos)]
        if fuera:
            cons.append(w[fuera] == 0)
    if minimo is not None:
        cons.append(w[list(minimo)] >= PESO_MINIMO)
    L = np.linalg.cholesky(d.sigma + 1e-10 * np.eye(n))
    if p.get("modo", "media-varianza") == "max-rentabilidad":
        obj = cp.Maximize(d.mu @ w - EPS_DESEMPATE * cp.sum_squares(L.T @ w))
    else:
        obj = cp.Maximize(d.mu @ w - p["aversion_riesgo"] * cp.sum_squares(L.T @ w))
    prob = cp.Problem(obj, cons)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")      # "solución algo imprecisa": se acepta (optimal_inaccurate) y se comprueba después
            prob.solve(solver=cp.CLARABEL, tol_gap_abs=1e-10, tol_gap_rel=1e-10, tol_feas=1e-10)
    except cp.SolverError:
        return None
    if prob.status not in ("optimal", "optimal_inaccurate") or w.value is None:
        return None
    x = np.clip(w.value, 0, None)
    return x / x.sum()


def _vol_minima(d: Datos, p: dict, omitir=frozenset()) -> float | None:
    """Volatilidad anual mínima posible cumpliendo todas las demás restricciones (sin la de volatilidad)."""
    n = len(d.tickers)
    w = cp.Variable(n)
    cons = _restricciones(w, d, p, frozenset(omitir) | {"vol"})
    L = np.linalg.cholesky(d.sigma + 1e-10 * np.eye(n))
    pr = cp.Problem(cp.Minimize(cp.sum_squares(L.T @ w)), cons)
    try:
        pr.solve(solver=cp.CLARABEL)
    except cp.SolverError:
        return None
    if pr.status not in ("optimal", "optimal_inaccurate") or w.value is None:
        return None
    x = np.clip(w.value, 0, None)
    x = x / x.sum()
    return float(np.sqrt(x @ d.sigma @ x))


def volatilidad_minima(tabla: pd.DataFrame, sigma: pd.DataFrame, productos: dict[str, Producto], p: dict) -> float | None:
    """Volatilidad mínima alcanzable con el resto de restricciones (None si no hay ninguna cartera válida)."""
    return _vol_minima(_datos(tabla, sigma, productos), p)


def _rango(d: Datos, p: dict, expr_coef: np.ndarray, omitir) -> tuple[float, float] | None:
    n = len(d.tickers)
    w = cp.Variable(n)
    cons = _restricciones(w, d, p, omitir)
    res = []
    for sentido in (cp.Minimize, cp.Maximize):
        pr = cp.Problem(sentido(expr_coef @ w), cons)
        try:
            pr.solve()
        except cp.SolverError:
            return None
        if pr.status not in ("optimal", "optimal_inaccurate"):
            return None
        res.append(float(pr.value))
    return res[0], res[1]


def rango_carga(tabla: pd.DataFrame, sigma: pd.DataFrame, productos: dict[str, Producto], p: dict,
                factor: str) -> tuple[float, float] | None:
    """Carga mínima y máxima posible en un factor con el resto de restricciones (None si no hay cartera válida)."""
    d = _datos(tabla, sigma, productos)
    return _rango(d, p, d.cargas[factor], frozenset([factor]))


NOMBRES_GRUPO = {
    "vol": "la volatilidad máxima",
    "beta": "la beta objetivo", "max_posicion": "el máximo por activo", "max_accion": "el máximo por acción individual", "cripto": "el límite de cripto",
    "materias_primas": "el límite de materias primas", "bloques": "los límites por bloque",
}


def _diagnostico(d: Datos, p: dict) -> str:
    modo_max = p.get("modo", "media-varianza") == "max-rentabilidad"
    grupos = (["vol"] if modo_max else []) + ["beta", *[f for f in p["factores_objetivo"]], "bloques", "cripto", "materias_primas", "max_posicion", "max_accion"]
    nombre = lambda g: NOMBRES_GRUPO.get(g, f"la carga objetivo del factor {g}")
    desbloquean = []
    for g in grupos:
        if _resolver_una(d, p, omitir=frozenset([g])) is not None:
            desbloquean.append(g)
    lineas = ["No hay ninguna cartera que cumpla todas las restricciones con los productos disponibles."]
    if desbloquean:
        lineas.append("Se desbloquea al quitar (cada una por separado): " + ", ".join(nombre(g) for g in desbloquean) + ".")
        for g in desbloquean:
            if g == "vol":
                v = _vol_minima(d, p)
                if v is not None:
                    fo = "".join(f" y {f} {o:.2f}" for f, o in p["factores_objetivo"].items())
                    lineas.append(f"  - Con beta {p['beta_objetivo']:.2f} ± {p['beta_tolerancia']:.2f}{fo} y el resto de límites, "
                                  f"la volatilidad mínima posible es {v*100:.1f} %: pides como máximo {p['vol_max']*100:.1f} %.")
            elif g == "beta":
                r = _rango(d, p, d.beta, frozenset(["beta"]))
                if r:
                    limite_vol = (f"con volatilidad ≤ {p['vol_max']*100:.1f} % "
                                  if p.get("modo") == "max-rentabilidad" and p.get("vol_max") else "")
                    lineas.append(f"  - Con estos productos, {limite_vol}y el resto de límites, la beta posible va de {r[0]:.2f} a {r[1]:.2f} "
                                  f"(pides {p['beta_objetivo']:.2f} ± {p['beta_tolerancia']:.2f}).")
            elif g in FACTORES:
                r = _rango(d, p, d.cargas[g], frozenset([g]))
                if r:
                    lineas.append(f"  - La carga posible en {g} va de {r[0]:.2f} a {r[1]:.2f} "
                                  f"(pides {p['factores_objetivo'][g]:.2f} ± {p['factores_tolerancia']:.2f}).")
            else:
                lineas.append(f"  - Relaja {nombre(g)} para que haya solución.")
    else:
        encontrados = []
        for a, b in combinations(grupos, 2):
            if _resolver_una(d, p, omitir=frozenset([a, b])) is not None:
                encontrados.append(f"{nombre(a)} + {nombre(b)}")
        if encontrados:
            lineas.append("Ninguna restricción sola lo arregla; sí al relajar a la vez: " + "; ".join(encontrados[:5]) + ".")
        else:
            lineas.append("Ni siquiera relajando dos grupos de restricciones hay solución: revisa los límites a la vez.")
    return "\n".join(lineas)


# ---------------------------------------------------------------- cardinalidad y redondeo
def resolver(tabla: pd.DataFrame, sigma: pd.DataFrame, productos: dict[str, Producto], p: dict) -> "ResultadoOptimo":
    """Resuelve con cardinalidad y redondeo.

    1) Se resuelve sin límite de nº de activos. 2) Si hay más de max_activos con peso > 1e-4,
    se dejan los max_activos de mayor peso y se re-resuelve; si no hay solución, se van sustituyendo
    los de menor peso por los siguientes candidatos (por orden de peso en el problema relajado).
    3) Los pesos < 0,5 % se ponen a 0 y se re-resuelve con ese conjunto de activos exigiendo >= 0,5 % a cada uno.
    """
    d = _datos(tabla, sigma, productos)
    n = len(d.tickers)
    K = p["max_activos"]
    notas = []
    w = _resolver_una(d, p)
    if w is None:
        raise InfactibleError(_diagnostico(d, p))
    # prioridad de candidatos: por peso relajado y luego por rendimiento ajustado al riesgo
    orden = list(np.argsort(-w, kind="stable"))
    if (w > UMBRAL_ACTIVO).sum() > K:
        notas.append(f"El problema sin límite daba {(w > UMBRAL_ACTIVO).sum()} activos; se reduce a {K}.")
        sel = orden[:K]
        w2 = _resolver_una(d, p, permitidos=sel)
        r = 1
        while w2 is None and r <= n - K:
            # sustituir los r de menor peso por los r siguientes candidatos
            sel = orden[:K - r] + orden[K:K + r]
            w2 = _resolver_una(d, p, permitidos=sel)
            r += 1
        if w2 is None:
            raise InfactibleError(
                f"Con como máximo {K} activos no encuentro ninguna cartera que cumpla las restricciones "
                "(sin ese límite sí existe). Sube --max-activos o relaja beta/factores.")
        w = w2
    # redondeo: quitar pesos < 0,5 % y re-resolver exigiendo >= 0,5 % a los que quedan
    soporte = [i for i in range(n) if w[i] >= PESO_MINIMO]
    w3 = _resolver_una(d, p, permitidos=soporte, minimo=soporte)
    if w3 is None:
        w3 = _resolver_una(d, p, permitidos=soporte)
        if w3 is not None:
            w3 = np.where(w3 < PESO_MINIMO, 0.0, w3)
    if w3 is not None and w3.sum() > 0:
        w = w3 / w3.sum()
    w = np.where(w < 1e-6, 0.0, w)
    w = w / w.sum()
    return ResultadoOptimo(d, w, notas, p)


@dataclass
class ResultadoOptimo:
    _d: Datos
    pesos_arr: np.ndarray
    notas: list[str] = field(default_factory=list)
    p: dict | None = None

    def activas(self, holgura: float = 0.01) -> list[str]:
        """Restricciones que están "al límite" (holgura ~ 0) y por tanto frenan el rendimiento. Texto sencillo."""
        d, w, p = self._d, self.pesos_arr, self.p
        if p is None:
            return []
        m = self.metricas()
        out = []
        tol = 1e-4
        if p.get("modo") == "max-rentabilidad" and m["volatilidad"] >= (1 - holgura) * p["vol_max"]:
            out.append("la volatilidad máxima")
        bt, bl = p["beta_objetivo"], p["beta_tolerancia"]
        if m["beta"] >= bt + bl - tol:
            out.append("la beta (en el tope superior de la tolerancia)")
        elif m["beta"] <= bt - bl + tol:
            out.append("la beta (en el tope inferior de la tolerancia)")
        for f, o in p["factores_objetivo"].items():
            if abs(m["cargas"][f] - o) >= p["factores_tolerancia"] - tol:
                out.append(f"la carga objetivo de {f}")
        if w.max() >= p["max_posicion"] - tol:
            out.append("el máximo por activo")
        tipo = np.array(d.tipo)
        if (tipo == "accion").any() and p.get("max_accion_individual") is not None \
                and w[tipo == "accion"].max() >= p["max_accion_individual"] - tol:
            out.append("el máximo por acción individual")
        if (tipo == "cripto").any() and m["cripto"] >= min(p["cripto_max"], CRIPTO_MAX_ABSOLUTO) - tol:
            out.append("el límite de cripto")
        if (tipo == "materia_prima").any() and m["materias_primas"] >= p["materias_primas_max"] - tol:
            out.append("el límite de materias primas")
        for b, lim in p["bloques"].items():
            v = m["bloques"][b]
            if (np.array(d.bloque) == b).any():
                if v >= lim["max"] - tol and lim["max"] < 1:
                    out.append(f"el máximo del bloque {b}")
                elif v <= lim["min"] + tol and lim["min"] > 0:
                    out.append(f"el mínimo del bloque {b}")
        if m["n_activos"] >= p["max_activos"]:
            out.append("el máximo de activos")
        return out

    @property
    def pesos(self) -> pd.Series:
        return pd.Series(self.pesos_arr, index=self._d.tickers)

    def metricas(self) -> dict:
        d, w = self._d, self.pesos_arr
        tipo, bloque = np.array(d.tipo), np.array(d.bloque)
        return {
            "rendimiento": float(d.mu @ w),
            "volatilidad": float(np.sqrt(w @ d.sigma @ w)),
            "beta": float(d.beta @ w),
            "cargas": {f: float(d.cargas[f] @ w) for f in FACTORES},
            "cripto": float(w[tipo == "cripto"].sum()),
            "materias_primas": float(w[tipo == "materia_prima"].sum()),
            "bloques": {b: float(w[bloque == b].sum()) for b in ("nucleo", "satelite", "especulativo")},
            "n_activos": int((w > 0).sum()),
        }


# ---------------------------------------------------------------- frontera
def frontera(tabla: pd.DataFrame, sigma: pd.DataFrame, productos: dict[str, Producto], p: dict,
             puntos: int = 8, vol_tope: float = 0.25) -> list[dict]:
    """Máxima rentabilidad para una rejilla de volatilidades máximas (con las demás restricciones del plan).

    Va desde la volatilidad mínima alcanzable hasta vol_tope (25 %) o la del activo más volátil permitido.
    Cada punto usa la misma heurística de cardinalidad y redondeo que el plan.
    """
    d = _datos(tabla, sigma, productos)
    vmin = _vol_minima(d, p)
    if vmin is None:
        raise InfactibleError(_diagnostico(d, {**p, "modo": "media-varianza"}))
    hi = min(vol_tope, float(np.sqrt(np.diag(d.sigma).max())))
    try:      # más allá de la volatilidad que ya usa la mejor cartera posible, subir el máximo no cambia nada
        hi = min(hi, resolver(tabla, sigma, productos, {**p, "modo": "max-rentabilidad", "vol_max": hi}).metricas()["volatilidad"])
    except InfactibleError:
        pass
    if hi <= vmin * 1.05:
        hi = vmin * 1.5
    filas = []
    for v in np.linspace(vmin * 1.005, hi, puntos):
        q = {**p, "modo": "max-rentabilidad", "vol_max": float(v)}
        try:
            r = resolver(tabla, sigma, productos, q)
        except InfactibleError:
            filas.append({"vol_max": float(v), "vol": None, "rendimiento": None, "n_activos": None, "cripto": None})
            continue
        m = r.metricas()
        filas.append({"vol_max": float(v), "vol": m["volatilidad"], "rendimiento": m["rendimiento"],
                      "n_activos": m["n_activos"], "cripto": m["cripto"]})
    return filas
