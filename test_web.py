"""Tests de la versión web: almacén en Supabase (con un cliente falso) y lógica de inversion/web.py."""
import json
import sys
import types

import pytest

from inversion import almacen, config, web


# ---------------------------------------------------------------- cliente de Supabase falso (en memoria)
class _Consulta:
    def __init__(self, bd, tabla):
        self.bd, self.tabla, self.filtros, self.op, self.fila = bd, tabla, {}, None, None

    def select(self, *_):
        self.op = "select"
        return self

    def eq(self, col, val):
        self.filtros[col] = val
        return self

    def upsert(self, fila, on_conflict=None):
        self.op, self.fila = "upsert", fila
        return self

    def execute(self):
        filas = self.bd.setdefault(self.tabla, {})
        if self.op == "upsert":
            filas[(self.fila["user_id"], self.fila["clave"])] = json.loads(json.dumps(self.fila))
            return types.SimpleNamespace(data=[self.fila])
        datos = [f for f in filas.values() if all(f[k] == v for k, v in self.filtros.items())]
        return types.SimpleNamespace(data=datos)


class ClienteFalso:
    def __init__(self):
        self.bd = {}
        self.auth = types.SimpleNamespace(
            sign_in_with_password=lambda d: types.SimpleNamespace(
                user=types.SimpleNamespace(id="u1", email=d["email"])),
            sign_out=lambda: None)

    def table(self, nombre):
        return _Consulta(self.bd, nombre)


def test_almacen_guarda_y_lee_por_usuario():
    cli = ClienteFalso()
    a, b = almacen.Almacen(cli, "u1"), almacen.Almacen(cli, "u2")
    assert a.leer("objetivos") is None
    a.guardar("objetivos", {"perfil": 4})
    a.guardar("objetivos", {"perfil": 5})            # sobrescribe, no duplica
    assert a.leer("objetivos") == {"perfil": 5}
    assert b.leer("objetivos") is None                # otro usuario no lo ve
    with pytest.raises(ValueError):
        a.guardar("otra_cosa", 1)


def test_posiciones_ida_y_vuelta():
    csv = ("broker,ISIN,nombre,participaciones,precio_medio,fecha_compra\n"
           "trade_republic,IE00B4L5Y983,iShares Core MSCI World,10,80.5,2024-01-15\n,,,,,\n")
    filas = almacen.csv_a_posiciones(csv)
    assert len(filas) == 1 and filas[0]["participaciones"] == "10"
    assert almacen.posiciones_a_csv(filas).splitlines()[1].startswith("trade_republic,IE00B4L5Y983")
    with pytest.raises(ValueError):
        almacen.csv_a_posiciones("a,b\n1,2\n")


# ---------------------------------------------------------------- cálculo del plan (usa la caché de data/ si existe)
@pytest.fixture(scope="module")
def mercado():
    return web.preparar_mercado(config.cargar_plan()["broker_por_defecto"])


def test_plan_web_respeta_limites(mercado):
    obj = web.objetivos_por_defecto(4)
    obj.update(beta=1.1, vol_max=0.15, cripto_max=0.10)
    plan_g = web.calcular_plan(obj, mercado)
    pesos = plan_g["pesos"]
    assert abs(sum(pesos.values()) - 1) < 1e-4
    assert len(pesos) <= 15
    assert plan_g["metricas"]["cripto"] <= 0.10 + 1e-6
    assert abs(plan_g["metricas"]["beta"] - 1.1) <= 0.05 + 1e-4
    json.dumps(plan_g)                                # se puede guardar en Supabase (JSON)
    assert len(web.tabla_aportacion(plan_g, 500)) == len(pesos)
    r = web.simular(plan_g, 1000, 300, 5, None, caminos=500)
    assert list(web.tabla_simulacion(r).columns) == ["pesimista (p10)", "mediana (p50)", "optimista (p90)"]


def test_seguimiento_web(mercado):
    plan_g = web.calcular_plan(web.objetivos_por_defecto(3), mercado)
    tabla, c = web.tabla_seguimiento(plan_g, [])
    assert tabla is None and c.vacia
    t = next(iter(plan_g["pesos"]))
    p = config.cargar_broker(plan_g["broker"]).por_ticker()[t]
    filas = [{"broker": plan_g["broker"], "ISIN": p.isin, "nombre": p.nombre, "participaciones": "2",
              "precio_medio": "10", "fecha_compra": "2024-01-01"}]
    tabla, c = web.tabla_seguimiento(plan_g, filas)
    assert tabla["coste €"].sum() == 20                       # incluye también los activos del plan sin posición
    assert set(tabla.index) >= {p.nombre}


# ---------------------------------------------------------------- la página completa, con Supabase falso
def test_app_login_y_plan(monkeypatch):
    from streamlit.testing.v1 import AppTest
    cli = ClienteFalso()
    falso = types.ModuleType("supabase")
    falso.create_client = lambda url, key: cli
    monkeypatch.setitem(sys.modules, "supabase", falso)

    at = AppTest.from_file("../streamlit_app.py", default_timeout=600)
    at.secrets["supabase"] = {"url": "https://x.supabase.co", "key": "k"}
    at.run()
    assert not at.exception
    at.text_input[0].input("yo@ejemplo.com")
    at.text_input[1].input("secreta")
    at.button[0].click().run()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["Objetivos y plan", "Aportación del mes", "Mis posiciones", "Simulación"]
    calcular = next(b for b in at.button if b.label == "Calcular plan")
    calcular.click().run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    next(b for b in at.button if b.label == "Guardar estos objetivos y este plan").click().run()
    assert not at.exception
    guardado = cli.bd["datos_usuario"]
    assert ("u1", "plan") in guardado and ("u1", "objetivos") in guardado
    simular = next(b for b in at.button if b.label == "Simular")
    simular.click().run()
    assert not at.exception
