import numpy as np
import pandas as pd
import pytest

from inversion.config import FACTORES, Producto
from inversion.rendimiento import (cargar_previsiones, combinar_previsiones, primas_factores,
                                   rendimiento_historico, rf_actual)


def _prod(t, clase="rv_global", ter=0.20, tipo="etf"):
    return Producto(nombre=t, ticker=t, tipo=tipo, bloque="nucleo", clase=clase, ter=ter)


def _hist(mus):
    return pd.DataFrame({"mu_hist": mus}, index=[f"A{i}" for i in range(len(mus))])


def _sigma(tickers, vol=0.15, rho=0.6):
    n = len(tickers)
    S = np.full((n, n), rho * vol**2) + np.eye(n) * (1 - rho) * vol**2
    return pd.DataFrame(S, index=tickers, columns=tickers)


def test_primas_y_rf():
    idx = pd.period_range("2000-01", periods=24, freq="M")
    fr = pd.DataFrame({c: 0.01 for c in ["Mkt-RF", *FACTORES]}, index=idx)
    fr.loc[idx[:12], "WML"] = np.nan
    p = primas_factores(french=fr)
    assert p["Mkt-RF"] == pytest.approx(0.12) and p["WML"] == pytest.approx(0.12)
    f = pd.DataFrame({"RF": [0.0] * 6 + [0.002] * 12}, index=pd.period_range("2020-01", periods=18, freq="M"))
    assert rf_actual(f) == pytest.approx(0.024)


def test_historico_alpha_y_r2_bajo():
    cols = ["beta", *FACTORES, "alpha_reducido_anual", "r2", "fiable_alpha"]
    m = pd.DataFrame([
        [1.0, 0.5, 0.2, 0, 0, 0, 0.03, 0.9, True],
        [1.0, 0.5, 0.2, 0, 0, 0, 0.03, 0.9, False],
        [1.0, 0.5, 0.2, 0, 0, 0, 0.03, 0.1, True],
        [np.nan] * 9,
    ], index=["OK", "SINALPHA", "R2BAJO", "VACIO"], columns=cols)
    primas = pd.Series({"Mkt-RF": 0.06, "SMB": 0.01, "HML": 0.02, "RMW": 0, "CMA": 0, "WML": 0})
    h = rendimiento_historico(m, primas, rf=0.02)
    assert "VACIO" not in h.index
    assert h.loc["OK", "mu_hist"] == pytest.approx(0.02 + 0.06 + 0.005 + 0.004 + 0.03)
    assert h.loc["SINALPHA", "mu_hist"] == pytest.approx(0.02 + 0.06 + 0.005 + 0.004)
    assert h.loc["R2BAJO", "mu_hist"] == pytest.approx(0.02 + 0.06 + 0.03)
    assert h.loc["R2BAJO", "SMB"] == 0 and "R² bajo" in h.loc["R2BAJO", "notas"]


def test_previsiones_plantilla_no_valida():
    # La plantilla vacía (todo null, sin confirmar) no da ninguna previsión válida
    from pathlib import Path
    validas, _ = cargar_previsiones(Path(__file__).parent / "previsiones_plantilla.yaml")
    assert validas == {}


def test_previsiones_reales_cargan():
    # Las previsiones confirmadas en config/ se leen y están en tanto por uno
    validas, _ = cargar_previsiones()
    for clase, p in validas.items():
        assert 0 <= p["rentabilidad_anual"] < 0.2, clase


def test_sin_previsiones_mu_final_igual_hist():
    h = _hist([0.05, 0.07, 0.09])
    prods = {t: _prod(t) for t in h.index}
    tabla, avisos = combinar_previsiones(h, prods, _sigma(list(h.index)), {}, 0.5)
    assert np.allclose(tabla["mu_final"], tabla["mu_hist"])
    assert tabla["mu_prev"].isna().all()
    assert sum("Sin previsión" in a for a in avisos) == 1


def test_con_prevision_mu_final_se_mueve_hacia_la_vista():
    h = _hist([0.05, 0.07])
    prods = {"A0": _prod("A0", "rv_eeuu", ter=0.20), "A1": _prod("A1", "rv_europa")}
    prev = {"rv_eeuu": {"rentabilidad_anual": 0.09, "confianza": 0.5, "fuente": "Test", "confirmado": True}}
    tabla, _ = combinar_previsiones(h, prods, _sigma(["A0", "A1"]), prev, 0.5)
    assert tabla.loc["A0", "mu_prev"] == pytest.approx(0.09 - 0.002)
    # confianza 0,5 y peso 0,5 -> a medio camino (lambda = 0,5)
    assert tabla.loc["A0", "mu_final"] == pytest.approx(0.05 + 0.5 * (0.088 - 0.05))
    assert tabla.loc["A0", "mu_hist"] < tabla.loc["A0", "mu_final"] < 0.088
    assert tabla.loc["A1", "mu_final"] > 0.07          # el activo correlacionado también se mueve algo
    assert "Test" in tabla.loc["A0", "fuente"]


def test_confianza_extremos_y_clases_sin_prevision():
    h = _hist([0.05, 0.05, 0.05])
    prods = {"A0": _prod("A0", "rv_eeuu", ter=0.0), "A1": _prod("A1", "cripto", tipo="cripto"),
             "A2": _prod("A2", "accion_individual", tipo="accion")}
    for conf, esperado in ((0.0, 0.05), (1.0, 0.1002)):
        prev = {"rv_eeuu": {"rentabilidad_anual": 0.1002, "confianza": conf, "fuente": "T", "confirmado": True}}
        t, av = combinar_previsiones(h, prods, _sigma(list(h.index), rho=0.0), prev, 1.0)
        assert t.loc["A0", "mu_final"] == pytest.approx(esperado, abs=1e-4)
        assert t.loc["A1", "mu_final"] == pytest.approx(0.05)
        assert t.loc["A2", "mu_final"] == pytest.approx(0.05)
        assert t.loc["A1", "mu_prev"] != t.loc["A1", "mu_prev"]
    assert any("cripto" in a.lower() for a in av)
