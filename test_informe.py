import numpy as np
import openpyxl
import pytest

from inversion import informe, montecarlo
from inversion.config import Broker, Producto

PRODS = [
    Producto(nombre="Mundo ETF (Acc)", ticker="MUN.DE", tipo="etf", bloque="nucleo", clase="rv_global", isin="IE0000000001"),
    Producto(nombre="Petróleo ETC", ticker="OIL.MI", tipo="materia_prima", bloque="especulativo", clase="petroleo", isin="GB0000000002", futuros=True),
    Producto(nombre="Bitcoin", ticker="BTC-EUR", tipo="cripto", bloque="especulativo", clase="cripto"),
]
PLAN = {
    "fecha": "2026-01-01T10:00:00", "broker": "x",
    "parametros": {"nombre": "Dinámico", "aversion_riesgo": 2.5, "beta_objetivo": 1.0, "beta_tolerancia": 0.05, "cripto_max": 0.1,
                   "materias_primas_max": 0.15, "max_posicion": 0.9, "perfil": 4, "factores_objetivo": {"HML": 0.1},
                   "factores_tolerancia": 0.05, "max_activos": 15},
    "pesos": {"MUN.DE": 0.85, "OIL.MI": 0.1, "BTC-EUR": 0.05},
    "rendimiento_esperado": {"MUN.DE": 0.08, "OIL.MI": 0.06, "BTC-EUR": 0.15},
    "metricas": {"rendimiento": 0.085, "volatilidad": 0.15, "beta": 1.02, "cargas": {"SMB": 0.0, "HML": 0.1, "RMW": 0.0, "CMA": 0.0, "WML": 0.0},
                 "cripto": 0.05, "materias_primas": 0.1, "bloques": {"nucleo": 0.85, "especulativo": 0.15}, "n_activos": 3},
    "avisos": ["Aviso de prueba"],
}


def _datos():
    mc = montecarlo.simular(np.array([0.85, 0.1, 0.05]), np.array([0.08, 0.06, 0.15]), np.diag([0.02, 0.03, 0.2]),
                            2, 1000, 200, n_caminos=300)
    broker = Broker(id="x", nombre="Broker X", divisa="EUR", productos=PRODS, avisos=[])
    return informe.DatosInforme(plan_g=PLAN, broker=broker, productos={p.ticker: p for p in PRODS}, mc=mc, texto_mc="prueba",
                                importe=500, fecha="2026-01-02")


def test_html_con_notas_y_aviso_petroleo(tmp_path):
    d = _datos()
    h, x, av = informe.generar(d, tmp_path)
    texto = h.read_text(encoding="utf-8")
    assert texto.count(informe.NOTA) >= 2                       # arriba y abajo
    assert "petróleo replican futuros" in texto and "contango" in texto
    assert "todas las cifras se basan en el histórico" in texto
    assert h.name == "informe_2026-01-02.html" and x.name == "plan_2026-01-02.xlsx"
    assert "plotly" in texto.lower()


def test_html_lista_previsiones_validas():
    d = _datos()
    d.previsiones = {"oro": {"rentabilidad_anual": 0.03, "fuente": "Fuente de prueba", "fecha_publicacion": "2026-01",
                             "horizonte": "10 años"}}
    texto = informe.generar_html(d, "cdn")
    assert "Fuente de prueba" in texto and "todas las cifras se basan en el histórico" not in texto


def test_excel_hojas_y_pesos(tmp_path):
    x = informe.generar_excel(_datos(), tmp_path / "p.xlsx")
    wb = openpyxl.load_workbook(x)
    assert set(wb.sheetnames) >= {"Plan", "Exposiciones", "Simulación", "Avisos"}
    ws = wb["Plan"]
    cab = [c.value for c in ws[1]]
    assert ws.freeze_panes == "A2" and ws["A1"].font.bold
    pesos = [r[cab.index("Peso objetivo")].value for r in ws.iter_rows(min_row=2)]
    assert sum(pesos) == pytest.approx(1.0)
    assert all(isinstance(p, float) for p in pesos) and ws.cell(2, cab.index("Peso objetivo") + 1).number_format == "0.0%"
    eur = [r[cab.index("Importe del mes (€)")].value for r in ws.iter_rows(min_row=2)]
    assert sum(eur) == pytest.approx(500)
    assert informe.NOTA in [r[0].value for r in wb["Avisos"].iter_rows(min_row=2)]


def test_mapeo_de_columnas_configurable(tmp_path):
    cfg = tmp_path / "excel.yaml"
    cfg.write_text("hojas:\n  plan:\n    nombre_hoja: Mi cartera\n    columnas:\n      ticker: Código\n      peso_objetivo: Peso\n", encoding="utf-8")
    mapeo = informe.cargar_mapeo_excel(cfg)
    x = informe.generar_excel(_datos(), tmp_path / "m.xlsx", mapeo)
    ws = openpyxl.load_workbook(x)["Mi cartera"]
    assert [c.value for c in ws[1]] == ["Código", "Peso"]
