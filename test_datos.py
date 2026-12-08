import numpy as np
import pandas as pd
import pytest

from inversion import datos

TEXTO_FRENCH = """This file was created by ...

,Mkt-RF,SMB,HML,RMW,CMA,RF
201901,  1.00,  2.00, -3.00,  0.50,  0.10,  0.20
201902, -99.99,  1.00,  1.00,  1.00,  1.00,  0.20

 Annual Factors: January-December
,Mkt-RF,SMB,HML,RMW,CMA,RF
2019, 10.00, 1.00, 1.00, 1.00, 1.00, 2.00
"""


def test_leer_csv_french_ignora_anual():
    df = datos.leer_csv_french(TEXTO_FRENCH)
    assert len(df) == 2
    assert df.index[0] == pd.Period("2019-01", "M")
    assert df.loc[pd.Period("2019-01", "M"), "SMB"] == pytest.approx(0.02)  # % -> tanto por uno
    assert np.isnan(df.loc[pd.Period("2019-02", "M"), "Mkt-RF"])  # -99.99 = dato que falta


def test_leer_csv_french_formato_raro():
    with pytest.raises(ValueError):
        datos.leer_csv_french("nada que ver")


def test_factores_en_eur_a_mano():
    idx = pd.period_range("2020-01", periods=2, freq="M")
    f = pd.DataFrame({"Mkt-RF": [0.0, 0.01], "SMB": [0.02, 0.03], "RF": [0.0, 0.0]}, index=idx)
    fx = pd.Series([1.10, 1.21], index=idx)  # el dólar se deprecia ~9 % -> el mercado en EUR baja
    rf = pd.Series([0.001, 0.001], index=idx)
    out = datos.factores_en_eur(f, fx, rf)
    # El primer mes no tiene tipo de cambio previo -> se descarta; solo queda el segundo
    assert list(out.index) == [idx[1]]
    esperado = (1 + 0.01) * (1.10 / 1.21) - 1 - 0.001
    assert out.loc[idx[1], "Mkt-RF"] == pytest.approx(esperado)
    assert out.loc[idx[1], "SMB"] == 0.03  # SMB no cambia
    assert out.loc[idx[1], "RF"] == 0.001


def test_descargar_precios_con_descarga_falsa(tmp_path):
    idx = pd.period_range("2015-01", periods=40, freq="M")
    llamadas = []

    def falsa(ticker, inicio):
        llamadas.append(ticker)
        if ticker == "MALO":
            return pd.Series(dtype=float), None
        return pd.Series(np.linspace(100, 140, 40), index=idx), "EUR"

    ruta = tmp_path / "precios.csv"
    r = datos.descargar_precios(["AAA", "MALO"], ruta=ruta, descargar=falsa, refrescar=True)
    assert list(r.datos.columns) == ["AAA"]
    assert any("MALO" in a for a in r.avisos)
    assert ruta.exists()
    # Segunda llamada: caché válida, no vuelve a descargar
    llamadas.clear()
    r2 = datos.descargar_precios(["AAA"], ruta=ruta, descargar=falsa)
    assert llamadas == []
    assert len(r2.datos) == 40


def test_rentabilidades():
    p = pd.DataFrame({"A": [100.0, 110.0, 99.0]}, index=pd.period_range("2020-01", periods=3, freq="M"))
    r = datos.rentabilidades(p)
    assert r["A"].tolist() == pytest.approx([0.10, -0.10])
