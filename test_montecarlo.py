import numpy as np
import pytest

from inversion.montecarlo import simular, aportaciones


def _args():
    return dict(pesos=[0.6, 0.4], mu=[0.07, 0.05], sigma=[[0.03, 0.01], [0.01, 0.02]])


def test_sin_rentabilidad_ni_riesgo_final_es_capital_mas_aportaciones():
    r = simular([0.5, 0.5], [0, 0], np.zeros((2, 2)), anios=5, capital_inicial=1000,
                aportacion_media=100, n_caminos=200)
    assert r.percentiles_final[10] == pytest.approx(1000 + 100 * 60)
    assert r.percentiles_final[90] == pytest.approx(1000 + 100 * 60)
    assert r.total_aportado_medio == pytest.approx(6000)
    assert r.drawdown_p90 == pytest.approx(0, abs=1e-9)


def test_percentiles_ordenados_y_aportaciones_variables():
    r = simular(**_args(), anios=5, aportacion_min=500, aportacion_max=1100, n_caminos=2000)
    p = r.percentiles_final
    assert p[10] < p[50] < p[90]
    for y in r.percentiles_anuales.values():
        assert y[10] <= y[50] <= y[90]
    assert sorted(r.percentiles_anuales) == [1, 2, 3, 4, 5]
    assert r.total_aportado_medio == pytest.approx(800 * 60, rel=0.02)
    assert 0 <= r.drawdown_mediana <= r.drawdown_p90 <= 1


def test_semilla_reproducible():
    a = simular(**_args(), anios=3, aportacion_media=200, n_caminos=500, semilla=7)
    b = simular(**_args(), anios=3, aportacion_media=200, n_caminos=500, semilla=7)
    c = simular(**_args(), anios=3, aportacion_media=200, n_caminos=500, semilla=8)
    assert a.percentiles_final == b.percentiles_final
    assert a.percentiles_final != c.percentiles_final


def test_probabilidad_objetivo():
    r = simular(**_args(), anios=5, aportacion_media=100, objetivo=1.0, n_caminos=300)
    assert r.prob_objetivo == 1.0
    assert simular(**_args(), anios=5, aportacion_media=100, n_caminos=300).prob_objetivo is None


def test_normal_truncada_no_negativa():
    a = aportaciones(np.random.default_rng(1), 500, 24, media=50, dispersion=100)
    assert (a >= 0).all()
