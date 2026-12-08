import numpy as np
import pandas as pd
import pytest

from inversion.config import Producto
from inversion.datos import DatosMercado
from inversion.factores import estimar_modelo


def _prod(t, tipo="etf"):
    return Producto(nombre=t, ticker=t, tipo=tipo, bloque="nucleo", clase="x")


def _datos(n=120, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.period_range("2015-01", periods=n, freq="M")
    rf = pd.Series(0.001, index=idx)
    fact = pd.DataFrame({
        "Mkt-RF": rng.normal(0.006, 0.04, n),
        "SMB": rng.normal(0, 0.02, n), "HML": rng.normal(0, 0.02, n),
        "RMW": rng.normal(0, 0.015, n), "CMA": rng.normal(0, 0.015, n),
        "WML": rng.normal(0, 0.025, n), "RF": rf,
    }, index=idx)
    mercado = fact["Mkt-RF"] + rf
    rent = pd.DataFrame({"BENCH": mercado}, index=idx)
    ruido = lambda s: rng.normal(0, s, n)
    # Activo con beta 1.2, SMB 0.5, HML 0.3, alpha 0.2 %/mes, poco ruido
    rent["CONOCIDO"] = rf + 0.002 + 1.2 * fact["Mkt-RF"] + 0.5 * fact["SMB"] + 0.3 * fact["HML"] + ruido(0.005)
    # Activo sin alpha real pero con ruido grande -> alpha estimado poco significativo
    rent["RUIDOSO"] = rf + 0.003 + 1.0 * fact["Mkt-RF"] + ruido(0.04)
    rent["CORTO"] = rent["CONOCIDO"].where(np.arange(n) >= n - 20)
    rent["CRIPTO"] = rf + 1.0 * fact["Mkt-RF"] + ruido(0.02)
    precios = (1 + rent).cumprod() * 100
    return DatosMercado(precios=precios, rentabilidades=rent, factores=fact, benchmark="BENCH",
                        fuente_rf="test", avisos=[])


def test_recupera_beta_y_cargas():
    d = _datos()
    m = estimar_modelo(d, [_prod("CONOCIDO")])
    f = m.loc["CONOCIDO"]
    assert f["beta"] == pytest.approx(1.2, abs=0.05)
    assert f["SMB"] == pytest.approx(0.5, abs=0.05)
    assert f["HML"] == pytest.approx(0.3, abs=0.05)
    assert f["RMW"] == pytest.approx(0.0, abs=0.05)
    assert f["alpha_mensual"] == pytest.approx(0.002, abs=0.001)
    assert f["r2"] > 0.9
    assert f["fiable_alpha"]


def test_benchmark_beta_uno():
    m = estimar_modelo(_datos(), [_prod("BENCH")])
    assert m.loc["BENCH", "beta"] == pytest.approx(1.0, abs=1e-6)
    assert m.loc["BENCH", "alpha_anual"] == 0


def test_alpha_poco_significativo_se_reduce_mas_de_la_mitad():
    m = estimar_modelo(_datos(), [_prod("RUIDOSO")])
    f = m.loc["RUIDOSO"]
    assert abs(f["t_alpha"]) < 2
    assert abs(f["alpha_reducido_anual"]) <= 0.5 * abs(f["alpha_anual"])
    assert not f["fiable_alpha"]


def test_pocos_datos():
    m = estimar_modelo(_datos(), [_prod("CORTO")])
    assert np.isnan(m.loc["CORTO", "beta"])
    assert m.loc["CORTO", "notas"] == "pocos datos"
    assert m.loc["CORTO", "meses"] == 20


def test_cripto_nunca_alpha_fiable():
    m = estimar_modelo(_datos(), [_prod("CRIPTO", "cripto")])
    assert not m.loc["CRIPTO", "fiable_alpha"]
    assert "alpha no fiable" in m.loc["CRIPTO", "notas"]


def test_alpha_de_acciones_se_reduce_mas_que_el_de_etf():
    d = _datos()
    m_etf = estimar_modelo(d, [_prod("CONOCIDO", "etf")])
    m_acc = estimar_modelo(d, [_prod("CONOCIDO", "accion")])
    t = m_etf.loc["CONOCIDO", "t_alpha"]
    a = m_etf.loc["CONOCIDO", "alpha_anual"]
    assert m_etf.loc["CONOCIDO", "alpha_reducido_anual"] == pytest.approx(a * t**2 / (t**2 + 4))
    assert m_acc.loc["CONOCIDO", "alpha_reducido_anual"] == pytest.approx(a * t**2 / (t**2 + 16))
