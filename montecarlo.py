"""Fase 5: simulación Monte Carlo del patrimonio.

Cada mes se sortea la rentabilidad de cada activo con una normal multivariante
(media = mu/12, covarianza = Sigma/12). La cartera se rebalancea cada mes a los pesos objetivo
(por eso la rentabilidad mensual de la cartera es la media ponderada de los activos).
Cada mes, primero entra la aportación y luego se aplica la rentabilidad:
    V_{t+1} = (V_t + aportación_t) x (1 + r_t)
La aportación mensual puede ser fija, uniforme entre un mínimo y un máximo, o normal truncada (>= 0).
La caída máxima (drawdown) se mide sobre la rentabilidad acumulada de la cartera (sin contar aportaciones),
para que las aportaciones no disimulen las caídas.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

NOTA_NORMAL = ("Las rentabilidades normales infravaloran las caídas extremas, sobre todo en cripto: "
               "las caídas reales pueden ser peores que las simuladas.")


@dataclass
class ResultadoMC:
    anios: float
    n_caminos: int
    semilla: int
    percentiles_final: dict[int, float]
    percentiles_anuales: dict[int, dict[int, float]]    # año -> {10, 50, 90}
    total_aportado_medio: float
    total_aportado_rango: tuple[float, float]           # percentiles 10 y 90
    capital_inicial: float
    prob_objetivo: float | None
    objetivo: float | None
    drawdown_mediana: float
    drawdown_p90: float
    avisos: list[str] = field(default_factory=list)
    percentiles_mensuales: dict[int, dict[int, float]] = field(default_factory=dict)   # mes -> {10, 50, 90}
    aportado_mensual_medio: list[float] = field(default_factory=list)                  # aportado acumulado medio (con capital inicial)


def aportaciones(rng, n: int, meses: int, media: float = 0.0, minimo: float | None = None,
                 maximo: float | None = None, dispersion: float | None = None) -> np.ndarray:
    """Matriz (n, meses) de aportaciones mensuales (EUR, >= 0)."""
    if minimo is not None and maximo is not None:
        if minimo > maximo:
            raise ValueError("La aportación mínima no puede superar a la máxima")
        return rng.uniform(minimo, maximo, (n, meses))
    if dispersion:
        a = rng.normal(media, dispersion, (n, meses))
        for _ in range(20):                    # normal truncada: se vuelve a sortear lo negativo
            neg = a < 0
            if not neg.any():
                break
            a[neg] = rng.normal(media, dispersion, int(neg.sum()))
        return np.clip(a, 0, None)
    return np.full((n, meses), float(media))


def simular(pesos, mu, sigma, anios: float = 5, capital_inicial: float = 0.0, aportacion_media: float = 0.0,
            aportacion_min: float | None = None, aportacion_max: float | None = None,
            aportacion_dispersion: float | None = None, objetivo: float | None = None,
            n_caminos: int = 10_000, semilla: int = 12345) -> ResultadoMC:
    """Simula n_caminos trayectorias mensuales. pesos, mu (anual) y sigma (covarianza anual) en tanto por uno."""
    w = np.asarray(pesos, float)
    mu = np.asarray(mu, float)
    sigma = np.asarray(sigma, float)
    if not np.isclose(w.sum(), 1.0, atol=1e-6):
        w = w / w.sum()
    meses = int(round(anios * 12))
    if meses < 1:
        raise ValueError("El horizonte debe ser de al menos 1 mes")
    rng = np.random.default_rng(semilla)
    # rentabilidades mensuales de los activos (n, meses, k) -> de la cartera rebalanceada (n, meses)
    r_act = rng.multivariate_normal(mu / 12, sigma / 12, size=(n_caminos, meses), method="eigh", check_valid="ignore")
    r = np.clip(r_act @ w, -0.99, None)
    aport = aportaciones(rng, n_caminos, meses, aportacion_media, aportacion_min, aportacion_max, aportacion_dispersion)

    valor = np.full(n_caminos, float(capital_inicial))
    indice = np.ones(n_caminos)                  # rentabilidad acumulada (sin aportaciones)
    pico = np.ones(n_caminos)
    caida = np.zeros(n_caminos)
    anual = {}
    mensual = {}
    aport_acum = np.cumsum(aport, axis=1).mean(axis=0) + float(capital_inicial)
    for m in range(meses):
        valor = (valor + aport[:, m]) * (1 + r[:, m])
        indice *= 1 + r[:, m]
        pico = np.maximum(pico, indice)
        caida = np.maximum(caida, 1 - indice / pico)
        mensual[m + 1] = {q: float(np.percentile(valor, q)) for q in (10, 50, 90)}
        if (m + 1) % 12 == 0 or m + 1 == meses:
            anio = (m + 1 + 11) // 12
            anual[anio] = {q: float(np.percentile(valor, q)) for q in (10, 50, 90)}
    tot = aport.sum(axis=1)
    return ResultadoMC(
        anios=meses / 12, n_caminos=n_caminos, semilla=semilla,
        percentiles_final={q: float(np.percentile(valor, q)) for q in (10, 50, 90)},
        percentiles_anuales=anual,
        total_aportado_medio=float(tot.mean()),
        total_aportado_rango=(float(np.percentile(tot, 10)), float(np.percentile(tot, 90))),
        capital_inicial=float(capital_inicial),
        prob_objetivo=None if objetivo is None else float((valor >= objetivo).mean()),
        objetivo=objetivo,
        drawdown_mediana=float(np.median(caida)), drawdown_p90=float(np.percentile(caida, 90)),
        percentiles_mensuales=mensual, aportado_mensual_medio=[float(x) for x in aport_acum],
    )
