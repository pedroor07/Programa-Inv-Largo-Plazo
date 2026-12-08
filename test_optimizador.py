import numpy as np
import pandas as pd
import pytest

from inversion.config import FACTORES, Producto
from inversion.optimizador import InfactibleError, PESO_MINIMO, resolver

TOL = 1e-5


def _universo(n=24, seed=1):
    rng = np.random.default_rng(seed)
    tickers = [f"T{i}" for i in range(n)]
    tipos = (["cripto"] * 3 + ["materia_prima"] * 3 + ["accion"] * 5 + ["etf"] * (n - 11))
    bloques = ["especulativo"] * 3 + ["satelite"] * 8 + ["nucleo"] * (n - 11)
    prods = {t: Producto(nombre=t, ticker=t, tipo=ti, bloque=b, clase="x")
             for t, ti, b in zip(tickers, tipos, bloques)}
    beta = np.concatenate([rng.uniform(1.5, 2.5, 3), rng.uniform(0.0, 0.5, 3), rng.uniform(0.7, 1.4, 5),
                           rng.uniform(0.0, 1.2, n - 11)])
    cargas = {f: rng.normal(0, 0.3, n) for f in FACTORES}
    mu = 0.02 + 0.06 * beta + 0.02 * cargas["HML"] + rng.normal(0, 0.01, n)
    A = rng.normal(0, 0.1, (n, 6))
    S = A @ A.T / 2 + np.diag(rng.uniform(0.005, 0.03, n)) + 0.01 * np.outer(beta, beta) * 0.5
    tabla = pd.DataFrame({"mu_final": mu, "beta": beta, **cargas}, index=tickers)
    return tabla, pd.DataFrame(S, index=tickers, columns=tickers), prods


def _par(**kw):
    p = {"aversion_riesgo": 3.0, "beta_objetivo": 1.0, "beta_tolerancia": 0.05, "cripto_max": 0.10,
         "materias_primas_max": 0.15, "max_posicion": 0.20, "max_activos": 15, "factores_objetivo": {},
         "factores_tolerancia": 0.05,
         "bloques": {"nucleo": {"min": 0.4, "max": 1.0}, "satelite": {"min": 0.0, "max": 0.4},
                     "especulativo": {"min": 0.0, "max": 0.10}}}
    p.update(kw)
    return p


def _comprobar(res, tabla, prods, p):
    w = res.pesos
    m = res.metricas()
    assert w.sum() == pytest.approx(1.0, abs=1e-9)
    assert (w >= 0).all()
    assert (w[w > 0] >= PESO_MINIMO - 1e-9).all()          # tras el redondeo
    assert m["cripto"] <= min(p["cripto_max"], 0.15) + TOL
    assert m["materias_primas"] <= p["materias_primas_max"] + TOL
    assert w.max() <= p["max_posicion"] + TOL
    assert m["n_activos"] <= p["max_activos"]
    assert abs(m["beta"] - p["beta_objetivo"]) <= p["beta_tolerancia"] + TOL
    for f, o in p["factores_objetivo"].items():
        assert abs(m["cargas"][f] - o) <= p["factores_tolerancia"] + TOL
    for b, lim in p["bloques"].items():
        assert lim["min"] - TOL <= m["bloques"][b] <= lim["max"] + TOL


def test_restricciones_basicas_con_muchos_candidatos():
    tabla, S, prods = _universo()
    p = _par(factores_objetivo={"HML": 0.1, "SMB": 0.0})
    res = resolver(tabla, S, prods, p)
    _comprobar(res, tabla, prods, p)
    assert res.metricas()["n_activos"] > 0


def test_cardinalidad_recorta_a_max_activos():
    tabla, S, prods = _universo(n=30)
    p = _par(max_activos=5, max_posicion=0.35, aversion_riesgo=1.0)
    res = resolver(tabla, S, prods, p)
    _comprobar(res, tabla, prods, p)
    assert res.metricas()["n_activos"] <= 5


def test_cripto_se_limita_aunque_el_perfil_deje_mas():
    tabla, S, prods = _universo()
    tabla.loc[["T0", "T1", "T2"], "mu_final"] = 0.5      # cripto muy atractiva
    p = _par(cripto_max=0.15, aversion_riesgo=0.2, beta_objetivo=1.1, beta_tolerancia=0.15, max_posicion=0.3)
    res = resolver(tabla, S, prods, p)
    _comprobar(res, tabla, prods, p)
    assert res.metricas()["cripto"] <= 0.15 + TOL
    assert res.metricas()["cripto"] > 0.01


def test_mayor_aversion_da_menos_volatilidad():
    tabla, S, prods = _universo()
    amplio = dict(beta_objetivo=0.8, beta_tolerancia=0.5)
    v_alta = resolver(tabla, S, prods, _par(aversion_riesgo=20, **amplio)).metricas()["volatilidad"]
    v_baja = resolver(tabla, S, prods, _par(aversion_riesgo=0.5, **amplio)).metricas()["volatilidad"]
    assert v_alta < v_baja


def test_infactible_menciona_la_beta():
    tabla, S, prods = _universo()
    p = _par(beta_objetivo=5.0)
    with pytest.raises(InfactibleError) as e:
        resolver(tabla, S, prods, p)
    assert "beta" in str(e.value).lower()
    assert "va de" in str(e.value)


def test_infactible_menciona_el_factor():
    tabla, S, prods = _universo()
    p = _par(factores_objetivo={"HML": 3.0})
    with pytest.raises(InfactibleError) as e:
        resolver(tabla, S, prods, p)
    assert "HML" in str(e.value)


def test_accion_individual_no_supera_el_tope():
    tabla, S, prods = _universo()
    acciones = [t for t, pr in prods.items() if pr.tipo == "accion"]
    tabla.loc[acciones, "mu_final"] = 0.40            # acciones muy atractivas
    p = _par(aversion_riesgo=0.5, beta_objetivo=1.0, beta_tolerancia=0.3, max_posicion=0.30,
             max_accion_individual=0.05)
    res = resolver(tabla, S, prods, p)
    _comprobar(res, tabla, prods, p)
    w = res.pesos
    assert w[acciones].max() <= 0.05 + TOL
    assert w[acciones].max() > 0.04                   # el tope está activo


# ---------------------------------------------------------------- modo máxima rentabilidad con volatilidad máxima
def _par_mr(vol_max, **kw):
    return _par(modo="max-rentabilidad", vol_max=vol_max, **kw)


def _vol_min(tabla, S, prods, p):
    from inversion.optimizador import volatilidad_minima
    return volatilidad_minima(tabla, S, prods, p)


def test_vol_max_se_respeta_con_cardinalidad_y_redondeo():
    tabla, S, prods = _universo()
    for k in (15, 6):
        p = _par_mr(0.16, max_activos=k, factores_objetivo={"HML": 0.1})
        vmin = _vol_min(tabla, S, prods, p)
        p["vol_max"] = max(0.16, vmin * 1.3)
        res = resolver(tabla, S, prods, p)
        _comprobar(res, tabla, prods, p)
        assert res.metricas()["volatilidad"] <= p["vol_max"] + 1e-4


def test_subir_vol_max_no_reduce_rentabilidad():
    tabla, S, prods = _universo()
    base = _par_mr(0.1, beta_tolerancia=0.15, max_activos=15)
    vmin = _vol_min(tabla, S, prods, base)
    rends = []
    for k in (1.05, 1.2, 1.5, 2.0):
        r = resolver(tabla, S, prods, {**base, "vol_max": vmin * k})
        rends.append(r.metricas()["rendimiento"])
    assert all(b >= a - 1e-4 for a, b in zip(rends, rends[1:]))
    assert rends[-1] > rends[0]


def test_vol_max_por_debajo_del_minimo_es_infactible_y_lo_explica():
    tabla, S, prods = _universo()
    base = _par_mr(0.1)
    vmin = _vol_min(tabla, S, prods, base)
    with pytest.raises(InfactibleError) as e:
        resolver(tabla, S, prods, {**base, "vol_max": vmin * 0.8})
    msg = str(e.value)
    assert "volatilidad mínima" in msg and f"{vmin*100:.1f} %" in msg


def test_modo_media_varianza_sigue_funcionando():
    tabla, S, prods = _universo()
    p = _par(modo="media-varianza", aversion_riesgo=3.0)
    res = resolver(tabla, S, prods, p)
    _comprobar(res, tabla, prods, p)


def test_frontera_es_creciente():
    from inversion.optimizador import frontera
    tabla, S, prods = _universo()
    filas = frontera(tabla, S, prods, _par_mr(0.1, beta_tolerancia=0.15), puntos=5)
    r = [f["rendimiento"] for f in filas if f["rendimiento"] is not None]
    assert len(r) >= 4 and all(b >= a - 1e-4 for a, b in zip(r, r[1:]))
    assert all(f["vol"] <= f["vol_max"] + 1e-4 for f in filas if f["vol"] is not None)


def test_construir_plan_filtra_no_candidatos():
    import inspect, main
    assert "productos[t].candidato" in inspect.getsource(main.preparar_mercado)
