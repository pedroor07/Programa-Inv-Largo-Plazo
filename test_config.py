import pytest

from inversion import config
from inversion.config import ErrorConfig


def test_isin_valido():
    assert config.isin_valido("IE00B4L5Y983")
    assert config.isin_valido("US0378331005")


def test_isin_invalido():
    assert not config.isin_valido("IE00B4L5Y984")  # dígito de control mal
    assert not config.isin_valido("IE00B4L5Y98")   # corto
    assert not config.isin_valido("")


def test_broker_real_tiene_30_productos():
    b = config.cargar_broker("trade_republic")
    assert len(b.productos) == 30
    assert len(b.por_ticker()) == 30


def test_broker_inexistente():
    with pytest.raises(ErrorConfig):
        config.cargar_broker("no_existe")


def test_perfiles_cripto_maximo_15():
    perfiles = config.cargar_perfiles()
    assert sorted(perfiles) == [1, 2, 3, 4, 5]
    assert all(p["cripto_max"] <= 0.15 for p in perfiles.values())


def test_parametros_respeta_overrides():
    plan, perfiles = config.cargar_plan(), config.cargar_perfiles()
    p = config.parametros(4, plan, perfiles, beta=1.2, hml=0.3, cripto_max=0.05, max_posicion=0.2)
    assert p["beta_objetivo"] == 1.2
    assert p["factores_objetivo"]["HML"] == 0.3
    assert p["cripto_max"] == 0.05
    assert p["max_posicion"] == 0.2
    assert p["max_activos"] <= 15


def test_parametros_rechaza_cripto_sobre_15():
    plan, perfiles = config.cargar_plan(), config.cargar_perfiles()
    with pytest.raises(ErrorConfig):
        config.parametros(3, plan, perfiles, cripto_max=0.20)


def test_parametros_perfil_invalido():
    with pytest.raises(ErrorConfig):
        config.parametros(9, config.cargar_plan(), config.cargar_perfiles())


def test_parametros_vol_max_y_modo():
    plan, perfiles = config.cargar_plan(), config.cargar_perfiles()
    p = config.parametros(4, plan, perfiles)
    assert p["modo"] == "max-rentabilidad" and p["vol_max"] == 0.15
    assert config.parametros(4, plan, perfiles, vol_max=0.1)["vol_max"] == 0.1
    assert config.parametros(4, plan, perfiles, modo="media-varianza")["modo"] == "media-varianza"


def test_candidato_false_se_lee_y_apalancado_avisa(tmp_path):
    from inversion.config import cargar_broker
    (tmp_path / "b.yaml").write_text(
        "broker: {id: b, nombre: B}\nproductos:\n"
        "  - {nombre: A, ticker: A.DE, tipo: etf, bloque: nucleo, clase: x, isin: IE00B4L5Y983, confirmado: true}\n"
        "  - {nombre: L3, ticker: L3.MI, tipo: etf, bloque: especulativo, clase: apalancado, isin: IE00B5BMR087,"
        " candidato: false, confirmado: true}\n", encoding="utf-8")
    b = cargar_broker("b", tmp_path)
    assert [p.candidato for p in b.productos] == [True, False]
    assert [p.ticker for p in b.candidatos()] == ["A.DE"]
    assert any("apalancado" in a for a in b.avisos)
    assert not any("sin confirmar" in a for a in b.avisos)
