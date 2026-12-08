import pytest

from inversion import fiscal
from inversion.cartera import cargar_cartera, proponer
from inversion.config import Producto

LOTES = [   # desordenados a propósito
    {"fecha": "2025-06-01", "participaciones": 5, "precio_medio": 30.0},
    {"fecha": "2023-01-01", "participaciones": 10, "precio_medio": 10.0},
    {"fecha": "2024-03-01", "participaciones": 10, "precio_medio": 20.0},
]
TRAMOS_OK = {"confirmado": True, "tramos_base_ahorro": [{"hasta": 1000, "tipo": 0.10}, {"hasta": None, "tipo": 0.20}]}


def test_fifo_consume_primero_el_mas_antiguo():
    r = fiscal.fifo_ventas(LOTES, 4, 50.0)
    assert len(r.lotes) == 1 and r.lotes[0]["fecha"] == "2023-01-01"
    assert r.coste == pytest.approx(40) and r.valor == pytest.approx(200) and r.ganancia == pytest.approx(160)


def test_fifo_parte_de_un_lote_y_varios_lotes():
    r = fiscal.fifo_ventas(LOTES, 15, 40.0)       # 10 del más antiguo + 5 del siguiente
    assert [l["fecha"] for l in r.lotes] == ["2023-01-01", "2024-03-01"]
    assert [l["participaciones"] for l in r.lotes] == [10, 5]
    assert r.coste == pytest.approx(10 * 10 + 5 * 20) and r.ganancia == pytest.approx(600 - 200)
    todo = fiscal.fifo_ventas(LOTES, 25, 10.0)    # vende todo; con pérdida en el último lote
    assert len(todo.lotes) == 3 and todo.lotes[-1]["ganancia"] == pytest.approx(5 * (10 - 30))


def test_fifo_venta_excesiva_da_error():
    with pytest.raises(fiscal.ErrorFiscal, match="solo tienes 25"):
        fiscal.fifo_ventas(LOTES, 26, 10.0)


def test_cuota_por_tramos():
    tramos, motivo = fiscal.tramos_validos(TRAMOS_OK)
    assert tramos is not None and motivo == ""
    assert fiscal.cuota_base_ahorro(500, tramos) == pytest.approx(50)
    assert fiscal.cuota_base_ahorro(1000, tramos) == pytest.approx(100)
    assert fiscal.cuota_base_ahorro(3000, tramos) == pytest.approx(100 + 2000 * 0.2)
    assert fiscal.cuota_base_ahorro(-50, tramos) == 0
    # cuota incremental con otras ganancias ya en el segundo tramo
    assert fiscal.impuesto_incremental(500, 2000, tramos) == pytest.approx(500 * 0.2)
    assert fiscal.impuesto_incremental(500, 800, tramos) == pytest.approx(200 * 0.1 + 300 * 0.2)


def test_fiscal_no_confirmado_no_calcula():
    plantilla = {"confirmado": False, "tramos_base_ahorro": [{"hasta": None, "tipo": None}]}
    for f in (plantilla, {**TRAMOS_OK, "confirmado": False}, {}, None):
        tramos, motivo = fiscal.tramos_validos(f)
        assert tramos is None and "no se estima el impuesto" in motivo
    # confirmado pero incompleto: último con límite, o tipo fuera de rango, o límites desordenados
    for t in ([{"hasta": 1000, "tipo": 0.1}], [{"hasta": None, "tipo": 1.5}],
              [{"hasta": 2000, "tipo": 0.1}, {"hasta": 1000, "tipo": 0.2}, {"hasta": None, "tipo": 0.3}]):
        assert fiscal.tramos_validos({"confirmado": True, "tramos_base_ahorro": t})[0] is None


def test_la_plantilla_real_no_esta_confirmada():
    assert fiscal.tramos_validos(fiscal.cargar_fiscal())[0] is None


PRODS = [Producto(nombre="Mundo", ticker="MUN.DE", tipo="etf", bloque="nucleo", clase="x", isin="IE0000000001"),
         Producto(nombre="Europa", ticker="EUR.DE", tipo="etf", bloque="nucleo", clase="x", isin="IE0000000002")]


def _cartera(tmp_path, filas, precios):
    ruta = tmp_path / "p.csv"
    ruta.write_text("broker,ISIN,nombre,participaciones,precio_medio,fecha_compra\n" + "\n".join(filas) + "\n", encoding="utf-8")
    return cargar_cartera(PRODS, "tr", ruta, precios)


def test_analisis_de_ventas_y_plusvalia_latente(tmp_path):
    c = _cartera(tmp_path, ["tr,IE0000000001,,10,100,2025-01-01", "tr,IE0000000001,,10,50,2023-01-01", "tr,IE0000000002,,1,100,2024-01-01"],
                 {"MUN.DE": (120.0, "2026-11"), "EUR.DE": (100.0, "2026-11")})
    lat = fiscal.plusvalia_latente(c)
    assert lat["plusvalia"].sum() == pytest.approx(10 * 20 + 10 * 70 + 0)
    prop = proponer(c, {"MUN.DE": 0.2, "EUR.DE": 0.8}, 100, umbral_venta=0.05, productos={p.ticker: p for p in PRODS})
    assert prop.ventas
    a = fiscal.analizar_ventas(c, prop.ventas, prop.reparto, fiscal.cargar_fiscal(), 0.0)
    assert a.impuesto is None and any("no se estima el impuesto" in x for x in a.avisos)
    # FIFO: el primer lote consumido es el de 2023 (precio 50)
    assert a.ventas[0]["fifo"].lotes[0]["fecha"] == "2023-01-01"
    b = fiscal.analizar_ventas(c, prop.ventas, prop.reparto, TRAMOS_OK, 0.0)
    assert b.impuesto is not None and b.impuesto > 0
