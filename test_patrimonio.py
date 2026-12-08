"""Importador y exportador de la hoja de patrimonio (libro sintético con la misma maqueta)."""
import hashlib
from datetime import date

import openpyxl
import pandas as pd
import pytest

from inversion import cartera, importar, patrimonio
from inversion.config import Broker, Producto

FMT_E = r"#,##0.00\ [$€-1];[Red]\-#,##0.00\ [$€-1]"
PRODS = [
    Producto(nombre="Mundo ETF (Acc)", ticker="MUN.DE", tipo="etf", bloque="nucleo", clase="rv_global", isin="IE0000000001"),
    Producto(nombre="Cripto Uno", ticker="CU-EUR", tipo="cripto", bloque="especulativo", clase="cripto"),
    Producto(nombre="Otro ETF", ticker="OTR.DE", tipo="etf", bloque="nucleo", clase="rv_global", isin="IE0000000003"),
]
BROKER = Broker(id="x", nombre="Broker X", divisa="EUR", productos=PRODS, avisos=[])
ALIAS = {"mundo app": "MUN.DE", "cripto uno": "CU-EUR"}


def _libro(ruta):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for nombre in ("01-11-2026", "05-12-2026", "Notas"):
        ws = wb.create_sheet(nombre)
        ws["B2"] = "Cartera de Trade Republic"
        ws["B4"] = "Activos"
        for col, t in zip("BCDE", ("Cuenta de valores", "Precio Medio de compra", "Rendimiento", "Posicion")):
            ws[f"{col}5"] = t
        ws["B6"], ws["C6"], ws["D6"], ws["E6"] = "Mundo APP", 100.0, 0.10, 220.0
        ws["B7"], ws["C7"], ws["D7"], ws["E7"] = "Desconocido", 10.0, -0.5, 50.0
        for col, t in zip("BCDE", ("Wallet Crypto", "Precio Medio de compra", "Rendimiento", "Posicion")):
            ws[f"{col}9"] = t
        ws["B10"], ws["C10"], ws["D10"], ws["E10"] = "Cripto Uno", "1.234,56€", -0.5, 30.0
        for celda in ("C6", "E6", "C7", "E7", "E10"):
            ws[celda].number_format = FMT_E
        for celda in ("D6", "D7", "D10"):
            ws[celda].number_format = "0.00%"
        ws.column_dimensions["B"].width = 26
    wb["01-11-2026"]["B6"] = "Hoja vieja"        # para distinguir hojas
    wb.save(ruta)
    return ruta


def _md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


@pytest.mark.parametrize("texto,esperado", [("78534,86€", 78534.86), ("1.234,56 €", 1234.56), ("-3,5 %", -0.035),
                                            (9.79, 9.79), ("9.79", 9.79), ("1,234.56", 1234.56), ("", None), ("abc", None), (None, None)])
def test_parseo_numeros(texto, esperado):
    r = importar.parsear_numero(texto)
    assert (r is None) if esperado is None else r == pytest.approx(esperado)


def test_hoja_mas_reciente_y_secciones(tmp_path):
    wb = openpyxl.load_workbook(_libro(tmp_path / "l.xlsx"))
    ws, f = importar.elegir_hoja(wb)
    assert ws.title == "05-12-2026" and f == date(2026, 12, 5)
    filas, av = importar.leer_hoja(ws)
    assert [(x.nombre, x.seccion) for x in filas] == [("Mundo APP", "activos"), ("Desconocido", "activos"), ("Cripto Uno", "cripto")]
    assert filas[2].precio_medio == pytest.approx(1234.56)
    assert importar.elegir_hoja(wb, "Notas")[1] is None
    with pytest.raises(RuntimeError):
        importar.elegir_hoja(wb, "no existe")


def test_participaciones_y_csv(tmp_path):
    xl = _libro(tmp_path / "l.xlsx")
    csv = tmp_path / "pos.csv"
    csv.write_text("broker,ISIN,nombre,participaciones,precio_medio,fecha_compra\nx,,Viejo,1,1,2020-01-01\n")
    res = importar.importar(xl, BROKER, salida=csv, alias=ALIAS)
    f = res.filas[0]
    assert f.participaciones == pytest.approx(220 / (100 * 1.10), abs=1e-6)
    assert f.ticker == "MUN.DE" and f.isin == "IE0000000001"
    assert res.filas[1].ticker == "" and any("no está en config/brokers" in a for a in res.avisos)
    assert any("fechas REALES" in a for a in res.avisos)
    assert res.total_hoja == pytest.approx(300.0)
    assert res.copia and res.copia.exists() and "Viejo" in res.copia.read_text()
    df = pd.read_csv(csv, dtype=str, keep_default_na=False)
    assert list(df.columns) == cartera.COLUMNAS and set(df["fecha_compra"]) == {"2026-12-05"}
    # cartera empareja por ISIN y por nombre (alias)
    c = cartera.cargar_cartera(PRODS, "x", csv, precios={"MUN.DE": (110.0, "2026-11"), "CU-EUR": (700.0, "2026-11")})
    assert set(c.valores()) == {"MUN.DE", "CU-EUR"}
    assert (~c.posiciones["reconocida"]).sum() == 1


def _plan():
    return {"fecha": "2026-12-08T10:00:00", "broker": "x", "pesos": {"MUN.DE": 0.6, "OTR.DE": 0.3, "CU-EUR": 0.1}}


def test_exportar_hoja_nueva_misma_maqueta(tmp_path):
    xl = _libro(tmp_path / "l.xlsx")
    antes = _md5(xl)
    csv = tmp_path / "pos.csv"
    importar.importar(xl, BROKER, salida=csv, alias=ALIAS)
    c = cartera.cargar_cartera(PRODS, "x", csv, precios={"MUN.DE": (110.0, "2026-11"), "CU-EUR": (700.0, "2026-11")})
    plan = _plan()
    prop = cartera.proponer(c, plan["pesos"], 500, 0.05, 0.0, None, {p.ticker: p for p in PRODS})
    salida = tmp_path / "out" / "copia.xlsx"
    ruta, hoja, _ = patrimonio.exportar_patrimonio(xl, salida, plan, BROKER, c, prop, 500, hoy=date(2026, 12, 5))
    assert _md5(xl) == antes                                 # original intacto
    wb = openpyxl.load_workbook(ruta)
    assert wb.sheetnames[:3] == ["01-11-2026", "05-12-2026", "Notas"]       # hojas originales conservadas
    assert hoja == "05-12-2026 (2)" and wb.sheetnames[-1] == hoja            # la fecha ya existía
    nueva, orig = wb[hoja], wb["05-12-2026"]
    for celda in ("B2", "B4", "B5", "C5", "D5", "E5", "B9", "C9", "D9", "E9"):
        assert nueva[celda].value == orig[celda].value
    assert [nueva[f"{c}5"].value for c in "GHIJK"] == ["Peso actual", "Peso objetivo", "% de tu aportación mensual",
                                                       "Aportación mensual (€)", "Nota"]
    assert nueva["B6"].value == "Mundo APP" and nueva["C6"].value == pytest.approx(100.0)
    assert nueva["C6"].number_format == orig["C6"].number_format == FMT_E
    assert nueva["D6"].number_format == "0.00%" and nueva["E6"].number_format == FMT_E
    assert nueva["E6"].value == pytest.approx(c.posiciones.loc["MUN.DE", "valor"])
    assert nueva["B10"].value == "Cripto Uno" and isinstance(nueva["C10"].value, float)   # cripto en su sección, precio como número
    assert nueva["K7"].value and "no está en el broker" in nueva["K7"].value
    assert nueva["H6"].value == pytest.approx(0.6) and nueva["I6"].number_format == "0.00%"
    assert nueva.column_dimensions["B"].width == pytest.approx(26.09)
    textos = [r[0].value for r in nueva.iter_rows(min_col=2, max_col=2) if r[0].value]
    assert "Plan: activos nuevos a comprar" in textos and "Otro ETF" in textos
    assert textos[-1] == patrimonio.NOTA


def test_exportar_no_sobrescribe_original(tmp_path):
    xl = _libro(tmp_path / "l.xlsx")
    c = cartera.cargar_cartera(PRODS, "x", tmp_path / "no_existe.csv", precios={})
    prop = cartera.proponer(c, _plan()["pesos"], None, 0.05, 0.0, None, {p.ticker: p for p in PRODS})
    with pytest.raises(RuntimeError):
        patrimonio.exportar_patrimonio(xl, xl, _plan(), BROKER, c, prop)
    # sin posiciones y sin importe: hoja solo con el plan, sin columna de euros
    ruta, hoja, av = patrimonio.exportar_patrimonio(xl, tmp_path / "v.xlsx", _plan(), BROKER, c, prop, None, hoy=date(2027, 1, 2))
    ws = openpyxl.load_workbook(ruta)[hoja]
    assert hoja == "02-01-2027" and ws["J5"].value is None and ws["B6"].value is None
