"""Tests de mis_objetivos.yaml (capa de configuración), del asistente interactivo y de la aportación sin posiciones."""
import copy
import json

import pytest
import yaml

import main
from inversion import asistente, config
from inversion.config import ErrorConfig
from inversion.optimizador import InfactibleError


@pytest.fixture
def base():
    return config.cargar_plan(), config.cargar_perfiles()


# ---------------------------------------------------------------- capa mis_objetivos
def test_sin_objetivos_todo_igual(base):
    plan, perfiles = base
    assert config.parametros(4, plan, perfiles) == config.parametros(4, plan, perfiles, objetivos={})
    assert config.cargar_objetivos("/no/existe/mis_objetivos.yaml") == {}


def test_objetivos_sobre_perfil_y_plan(base):
    plan, perfiles = base
    plan = copy.deepcopy(plan)
    plan["beta"]["objetivo"] = 0.9                         # plan.yaml
    plan["factores"]["objetivos"]["SMB"] = 0.3             # plan.yaml fija SMB...
    obj = {"beta": 1.3, "vol_max": 0.11, "factores": {"HML": 0.2, "SMB": None},   # ...y mis_objetivos lo deja libre
           "cripto_max": 0.05, "max_posicion": 0.2, "max_activos": 10}
    p = config.parametros(4, plan, perfiles, objetivos=obj)
    assert p["beta_objetivo"] == 1.3                       # objetivos > plan > perfil
    assert p["vol_max"] == 0.11
    assert p["factores_objetivo"] == {"HML": 0.2}
    assert (p["cripto_max"], p["max_posicion"], p["max_activos"]) == (0.05, 0.2, 10)


def test_cli_sobre_objetivos(base):
    plan, perfiles = base
    obj = {"beta": 1.3, "vol_max": 0.11, "factores": {"HML": 0.2}, "cripto_max": 0.05}
    p = config.parametros(4, plan, perfiles, objetivos=obj, beta=0.8, vol_max=0.2, hml=0.4, cripto_max=0.0)
    assert (p["beta_objetivo"], p["vol_max"], p["cripto_max"]) == (0.8, 0.2, 0.0)
    assert p["factores_objetivo"]["HML"] == 0.4


def test_limites_duros_en_objetivos(base):
    plan, perfiles = base
    for malo in ({"cripto_max": 0.2}, {"max_activos": 16}, {"beta": 3}, {"perfil": 7}, {"factores": {"XYZ": 1}}, {"raro": 1}):
        with pytest.raises(ErrorConfig):
            config.parametros(4, plan, perfiles, objetivos=malo)


def test_guardar_y_cargar_objetivos(tmp_path):
    obj = {"broker": "trade_republic", "perfil": 4, "beta": 1.1, "vol_max": 0.15,
           "factores": {"SMB": None, "HML": 0.2, "RMW": None, "CMA": None, "WML": None},
           "cripto_max": 0.1, "max_posicion": 0.35, "max_activos": 15, "horizonte_anios": 5, "objetivo_eur": None}
    ruta = config.guardar_objetivos(obj, tmp_path / "mis_objetivos.yaml")
    assert "#" in ruta.read_text(encoding="utf-8")
    assert config.cargar_objetivos(ruta) == obj
    plan = config.plan_efectivo(config.cargar_plan(), obj)
    assert plan["broker_por_defecto"] == "trade_republic" and plan["perfil_por_defecto"] == 4 and plan["horizonte_anios"] == 5


# ---------------------------------------------------------------- asistente con entradas simuladas
def _contexto(tmp_path, calcular=None, vmin=0.10, guardado=None):
    plan, perfiles = config.cargar_plan(), config.cargar_perfiles()
    guardados = []
    ctx = asistente.Contexto(
        plan=plan, perfiles=perfiles, brokers=["otro_broker", "trade_republic"],
        vol_minima=lambda b, par: vmin,
        frontera=lambda b, par: [{"vol_max": vmin * 1.005 + i * 0.01, "vol": vmin + i * 0.01, "rendimiento": 0.06 + i * 0.01}
                                 for i in range(6)],
        rango_factor=lambda b, par, f: (-0.3, 0.5),
        calcular=calcular or (lambda b, par: {"par": par, "broker": b}),
        mostrar=lambda r: print("RESULTADO", r["par"]["vol_max"]),
        guardar_plan=lambda r: guardados.append(r),
        ruta_objetivos=tmp_path / "mis_objetivos.yaml", guardado=guardado or {})
    return ctx, guardados


def _entradas(monkeypatch, lista):
    it = iter(lista)
    preguntas = []

    def falso(prompt=""):
        preguntas.append(prompt)
        try:
            return next(it)
        except StopIteration:
            raise EOFError
    monkeypatch.setattr("builtins.input", falso)
    return preguntas


def test_asistente_recorre_todo_y_guarda(tmp_path, monkeypatch, capsys):
    ctx, guardados = _contexto(tmp_path)
    preguntas = _entradas(monkeypatch, [
        "2",            # broker (número)
        "4",            # perfil
        "1,1",          # beta con coma
        "8",            # vol por debajo del mínimo (10 %): se vuelve a preguntar
        "12%",          # vol válida
        "s",            # fijar factores
        "", "0,2", "libre", "", "",       # SMB Enter, HML 0,2, RMW libre, CMA, WML Enter
        "5", "", "10",  # cripto 5 %, máx. por activo Enter, 10 activos
        "7", "50.000",  # 7 años y 50.000 €
        "S"])
    assert asistente.asistente(ctx) == 0
    salida = capsys.readouterr().out
    assert "por debajo del mínimo posible (10.0 %)" in salida
    assert any("volatilidad máxima aceptas" in q for q in preguntas)
    obj = config.cargar_objetivos(ctx.ruta_objetivos)
    assert obj["broker"] == "trade_republic" and obj["perfil"] == 4 and obj["beta"] == 1.1
    assert obj["vol_max"] == pytest.approx(0.12)
    assert obj["factores"]["HML"] == 0.2 and obj["factores"]["SMB"] is None and obj["factores"]["RMW"] is None
    assert obj["cripto_max"] == pytest.approx(0.05) and obj["max_posicion"] == 0.35 and obj["max_activos"] == 10
    assert obj["horizonte_anios"] == 7 and obj["objetivo_eur"] == 50000
    assert len(guardados) == 1 and guardados[0]["par"]["vol_max"] == pytest.approx(0.12)


def test_asistente_todo_enter_y_no_guardar(tmp_path, monkeypatch):
    ctx, guardados = _contexto(tmp_path)
    _entradas(monkeypatch, ["", "4", "1.1", "15", "n", "", "", "", "", "", "n"])
    assert asistente.asistente(ctx) == 0
    assert not ctx.ruta_objetivos.exists() and not guardados


def test_asistente_enter_mantiene_valores_guardados(tmp_path, monkeypatch):
    guardado = {"broker": "trade_republic", "perfil": 4, "beta": 1.2, "vol_max": 0.16, "factores": {"HML": 0.2},
                "cripto_max": 0.03, "max_posicion": 0.25, "max_activos": 8, "horizonte_anios": 9, "objetivo_eur": 40000}
    ctx, _ = _contexto(tmp_path, guardado=guardado)
    # Enter en: broker, perfil, beta, vol, factores (s por haber guardados), 5 factores, 3 límites, 2 de horizonte = 15
    _entradas(monkeypatch, [""] * 15 + ["S"])
    assert asistente.asistente(ctx) == 0
    obj = config.cargar_objetivos(ctx.ruta_objetivos)
    assert obj["beta"] == 1.2 and obj["vol_max"] == 0.16 and obj["factores"]["HML"] == 0.2
    assert obj["max_posicion"] == 0.25 and obj["max_activos"] == 8 and obj["objetivo_eur"] == 40000


def test_asistente_infactible_vuelve_a_preguntar(tmp_path, monkeypatch, capsys):
    llamadas = []

    def calcular(b, par):
        llamadas.append(par["vol_max"])
        if len(llamadas) == 1:
            raise InfactibleError("Diagnóstico de prueba: sube la volatilidad.")
        return {"par": par, "broker": b}
    ctx, guardados = _contexto(tmp_path, calcular=calcular)
    _entradas(monkeypatch, ["", "4", "1.1", "15", "n", "", "", "", "", "",   # respuestas normales
                            "1", "20",                                      # infactible: cambiar volatilidad -> 20
                            "S"])
    assert asistente.asistente(ctx) == 0
    assert "Diagnóstico de prueba" in capsys.readouterr().out
    assert llamadas == [0.15, 0.20]
    assert config.cargar_objetivos(ctx.ruta_objetivos)["vol_max"] == 0.20


@pytest.mark.parametrize("fallo", [EOFError, KeyboardInterrupt])
def test_asistente_cancelar_sin_traceback(tmp_path, monkeypatch, capsys, fallo):
    ctx, guardados = _contexto(tmp_path)

    def input_roto(prompt=""):
        raise fallo
    monkeypatch.setattr("builtins.input", input_roto)
    assert asistente.asistente(ctx) == 1
    assert "Asistente cancelado, no se ha guardado nada." in capsys.readouterr().out
    assert not ctx.ruta_objetivos.exists() and not guardados


def test_parse_porcentajes():
    for txt in ("15", "15%", "0.15", "15,5", " 15 % "):
        assert 0.14 < asistente.parse_fraccion(txt) < 0.16
    with pytest.raises(ValueError):
        asistente.parse_fraccion("mucho")


# ---------------------------------------------------------------- aportación sin posiciones
@pytest.fixture
def plan_falso(tmp_path, monkeypatch):
    broker = config.cargar_broker("trade_republic")
    cand = [p for p in broker.productos if p.candidato and p.isin][:3]
    pesos = {cand[0].ticker: 0.5, cand[1].ticker: 0.3, cand[2].ticker: 0.2}
    par = {"perfil": 4, "nombre": "Dinámico", "modo": "max-rentabilidad", "vol_max": 0.15, "beta_objetivo": 1.0,
           "beta_tolerancia": 0.05, "factores_objetivo": {}, "factores_tolerancia": 0.05, "cripto_max": 0.1,
           "materias_primas_max": 0.15, "max_activos": 15}
    plan_g = {"fecha": "2026-01-01T00:00:00", "broker": "trade_republic", "parametros": par, "pesos": pesos,
              "restricciones_activas": [], "avisos": [],
              "metricas": {"rendimiento": 0.08, "volatilidad": 0.14, "beta": 1.0, "cargas": {f: 0.0 for f in config.FACTORES},
                           "cripto": 0.0, "materias_primas": 0.0, "n_activos": 3,
                           "bloques": {"nucleo": 1.0, "satelite": 0.0, "especulativo": 0.0}}}
    ruta = tmp_path / "plan_actual.json"
    ruta.write_text(json.dumps(plan_g), encoding="utf-8")
    monkeypatch.setattr(main, "ARCHIVO_PLAN", ruta)
    monkeypatch.setattr(config, "RUTA_OBJETIVOS", tmp_path / "no_existe.yaml")
    # posiciones que, de tenerse en cuenta, cambiarían el reparto: todo el dinero en el tercer activo
    csv = tmp_path / "pos.csv"
    csv.write_text("broker,ISIN,nombre,participaciones,precio_medio,fecha_compra\n"
                   f"trade_republic,{cand[0].isin},{cand[0].nombre},100,100,2025-01-01\n"
                   f"trade_republic,{cand[1].isin},{cand[1].nombre},100,100,2025-01-01\n", encoding="utf-8")
    return plan_g, csv, broker


def test_aportacion_por_defecto_ignora_posiciones(plan_falso, capsys):
    plan_g, csv, broker = plan_falso
    assert main.main(["aportacion", "--posiciones", str(csv)]) == 0
    sin = capsys.readouterr().out
    df = main.tabla_aportacion(plan_g, broker.por_ticker())
    assert [float(x) for x in df["% de tu aportación mensual"]] == [50.0, 30.0, 20.0]        # = pesos objetivo
    assert abs(sum(float(x) for x in df["% de tu aportación mensual"]) - 100) < 1e-9
    assert "Suma: 100.0 %" in sin
    assert "Tus posiciones actuales no se tienen en cuenta" in sin
    assert "€ este mes" not in sin
    # con --con-posiciones el reparto cambia (el tercer activo recibe mucho más que su 20 %)
    assert main.main(["aportacion", "--con-posiciones", "--posiciones", str(csv)]) == 0
    con = capsys.readouterr().out
    assert con != sin and "peso actual %" in con


def test_aportacion_con_importe_añade_euros(plan_falso, capsys):
    plan_g, csv, broker = plan_falso
    assert main.main(["aportacion", "--importe", "800"]) == 0
    salida = capsys.readouterr().out
    assert "€ este mes" in salida and "400" in salida and "240" in salida and "160" in salida


def test_aportacion_no_lee_el_csv(plan_falso, monkeypatch, capsys):
    from inversion import cartera
    plan_g, csv, broker = plan_falso

    def prohibido(*a, **k):
        raise AssertionError("no debería leer posiciones")
    monkeypatch.setattr(cartera, "cargar_cartera", prohibido)
    monkeypatch.setattr(cartera, "leer_posiciones", prohibido)
    assert main.main(["aportacion"]) == 0
