import pandas as pd
import pytest

from inversion.cartera import cargar_cartera, proponer, seguimiento, repartir, agrupar_minimos
from inversion.config import Producto

PRODS = [
    Producto(nombre="Mundo ETF (Acc)", ticker="MUN.DE", tipo="etf", bloque="nucleo", clase="x", isin="IE0000000001", plan_ahorro=True),
    Producto(nombre="Europa ETF (Acc)", ticker="EUR.DE", tipo="etf", bloque="nucleo", clase="x", isin="IE0000000002", plan_ahorro=True),
    Producto(nombre="Oro físico ETC", ticker="ORO.DE", tipo="materia_prima", bloque="satelite", clase="x", isin="IE0000000003"),
    Producto(nombre="Bitcoin", ticker="BTC-EUR", tipo="cripto", bloque="especulativo", clase="cripto"),
]
PRECIOS = {"MUN.DE": (100.0, "2026-11"), "EUR.DE": (50.0, "2026-11"), "ORO.DE": (200.0, "2026-11"),
           "BTC-EUR": (50000.0, "2026-11")}
PESOS = {"MUN.DE": 0.5, "EUR.DE": 0.3, "ORO.DE": 0.15, "BTC-EUR": 0.05}


def _csv(tmp_path, filas):
    ruta = tmp_path / "pos.csv"
    ruta.write_text("broker,ISIN,nombre,participaciones,precio_medio,fecha_compra\n" + "\n".join(filas) + "\n", encoding="utf-8")
    return ruta


def _cartera(tmp_path, filas):
    return cargar_cartera(PRODS, "trade_republic", _csv(tmp_path, filas), PRECIOS)


def test_vacio_y_reparto_igual_a_objetivo(tmp_path):
    c = _cartera(tmp_path, [])
    assert c.vacia and any("vacío" in a for a in c.avisos)
    p = proponer(c, PESOS)
    assert sum(p.reparto.values()) == pytest.approx(1.0)
    assert p.reparto == pytest.approx({t: w for t, w in PESOS.items()})


def test_emparejado_por_isin_nombre_y_cripto(tmp_path):
    c = _cartera(tmp_path, [
        "trade_republic,IE0000000001,otro nombre,10,90,2025-01-01",
        "trade_republic,,EUROPA etf,20,45,2025-02-01",
        "trade_republic,,bitcoin,0.01,40000,2025-03-01",
        "trade_republic,,Cosa Rara,1,10,2025-03-01",
        "otro_broker,IE0000000001,ignorado,5,10,2025-03-01",
    ])
    assert set(c.posiciones.index) == {"MUN.DE", "EUR.DE", "BTC-EUR", "?Cosa Rara"}
    assert any("no reconocida" in a and "Cosa Rara" in a for a in c.avisos)
    assert c.posiciones.loc["BTC-EUR", "valor"] == pytest.approx(500)
    assert c.total == pytest.approx(1000 + 1000 + 500 + 10)   # lo no reconocido cuenta (a coste)
    assert c.fecha_precio == "2026-11"


def test_varios_lotes_se_suman(tmp_path):
    c = _cartera(tmp_path, ["trade_republic,IE0000000001,x,10,80,2025-01-01", "trade_republic,IE0000000001,x,5,90,2025-02-01"])
    assert c.posiciones.loc["MUN.DE", "participaciones"] == 15
    assert c.posiciones.loc["MUN.DE", "coste"] == pytest.approx(800 + 450)


def test_reparto_suma_100_y_prioriza_huecos(tmp_path):
    c = _cartera(tmp_path, ["trade_republic,IE0000000001,x,50,90,2025-01-01"])   # todo en MUN: 5000 EUR
    p = proponer(c, PESOS, importe=1000)
    assert sum(p.reparto.values()) == pytest.approx(1.0)
    assert sum(p.importes.values()) == pytest.approx(1000)
    assert p.reparto["MUN.DE"] == 0                     # ya está por encima de su objetivo
    assert not p.ventas
    # sin importe: referencia 5 % de V
    q = proponer(c, PESOS)
    assert q.es_referencia and q.importe_base == pytest.approx(250)
    assert sum(q.reparto.values()) == pytest.approx(1.0)


def test_sin_ventas_bajo_umbral_y_con_ventas_sobre_umbral(tmp_path):
    # MUN 55 %: desviación 5 pp, no supera el umbral de 5 pp (estricto) -> sin ventas
    c = _cartera(tmp_path, ["trade_republic,IE0000000001,x,55,90,2025-01-01",
                            "trade_republic,IE0000000002,x,60,45,2025-01-01",
                            "trade_republic,IE0000000003,x,7.5,150,2025-01-01",
                            "trade_republic,,btc,0.1,40000,2025-01-01"])
    # valores: 5500, 3000, 1500, 5000 -> BTC 33 % frente a 5 %
    r = proponer(c, PESOS, importe=500, umbral_venta=0.05)
    assert len(r.ventas) >= 1 and r.ventas[0]["ticker"] == "BTC-EUR"
    V = c.total
    assert r.ventas[0]["importe"] == pytest.approx(5000 - 0.05 * V)
    assert sum(r.reparto.values()) == pytest.approx(1.0)
    assert r.reparto["BTC-EUR"] < 0.01   # solo recibe su parte del hueco de la aportación
    # con umbral enorme no hay ventas
    assert not proponer(c, PESOS, importe=500, umbral_venta=0.9).ventas


def test_minimo_por_orden_agrupa():
    imp, _ = agrupar_minimos({"A": 600, "B": 30, "C": 20}, 50)
    assert imp == {"A": 650, "B": 0, "C": 0}


def test_seguimiento_objetivo_cero_fuera_del_plan(tmp_path):
    c = _cartera(tmp_path, ["trade_republic,IE0000000001,x,10,90,2025-01-01", "trade_republic,,Cosa Rara,1,10,2025-03-01"])
    s = seguimiento(c, PESOS)
    assert s.loc["?Cosa Rara", "objetivo"] == 0
    assert s.loc["EUR.DE", "valor"] == 0 and s.loc["EUR.DE", "desviacion"] == pytest.approx(-0.3)


def test_candidato_false_se_empareja_pero_no_recibe_peso(tmp_path):
    prods = PRODS + [Producto(nombre="Apalancado x3", ticker="L3.MI", tipo="etf", bloque="especulativo",
                              clase="apalancado", isin="IE0000000009", candidato=False)]
    precios = dict(PRECIOS, **{"L3.MI": (10.0, "2026-11")})
    ruta = _csv(tmp_path, ["trade_republic,IE0000000009,x,10,8,2025-01-01",
                           "trade_republic,IE0000000001,x,10,90,2025-01-01"])
    c = cargar_cartera(prods, "trade_republic", ruta, precios)
    assert c.posiciones.loc["L3.MI", "reconocida"]
    pesos = {p.ticker: w for p, w in zip(PRODS, [0.5, 0.3, 0.15, 0.05])}  # el plan nunca incluye candidato=False
    prop = proponer(c, pesos, 100)
    assert "L3.MI" not in prop.reparto and sum(prop.reparto.values()) == pytest.approx(1.0)
