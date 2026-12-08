"""Asistente interactivo para elegir tus objetivos de inversión (python main.py objetivos).

La lógica está separada de la entrada/salida:
  - funciones puras (parse_*, valores_defecto, resumen_objetivos...) que se pueden probar sin teclado;
  - `preguntar(texto, defecto, validar)`, la única que usa input();
  - `asistente(ctx)`, que recorre las preguntas. El acceso a datos de mercado y al optimizador llega
    a través de un `Contexto` con funciones, para poder probarlo con datos falsos.
"""
from __future__ import annotations

import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config
from .config import CRIPTO_MAX_ABSOLUTO, FACTORES

NOMBRES_FACTOR = {
    "SMB": "empresas pequeñas (tamaño)",
    "HML": "empresas baratas (valor)",
    "RMW": "empresas rentables",
    "CMA": "empresas que invierten poco",
    "WML": "momentum (lo que ha subido últimamente)",
}
LIBRE = ("libre", "-", "no", "ninguno", "ninguna", "n")


class Cancelado(Exception):
    """El usuario ha cancelado el asistente (Ctrl+C o fin de la entrada)."""


# ---------------------------------------------------------------- funciones puras
def _limpio(txt: str) -> str:
    return str(txt).strip().replace(" ", "").replace("€", "")


def parse_numero(txt: str) -> float:
    """Número con coma o punto decimal ('1,1' o '1.1')."""
    try:
        return float(_limpio(txt).replace(",", "."))
    except ValueError:
        raise ValueError(f"'{txt}' no es un número") from None


def parse_fraccion(txt: str) -> float:
    """Porcentaje: acepta '15', '15%', '15,5' y '0.15'. Un número mayor que 1 es un porcentaje; hasta 1 es un tanto por uno."""
    t = _limpio(txt)
    try:
        if t.endswith("%"):
            return float(t[:-1].replace(",", ".")) / 100
        v = float(t.replace(",", "."))
    except ValueError:
        raise ValueError(f"'{txt}' no es un porcentaje (ejemplos: 15, 15%, 0.15, 15,5)") from None
    return v / 100 if v > 1 else v


def parse_dinero(txt: str) -> float:
    t = _limpio(txt)
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", t):       # 50.000 = cincuenta mil
        t = t.replace(".", "")
    return parse_numero(t)


def fmt_pct(v: float | None) -> str:
    return "libre" if v is None else f"{v * 100:g} %"


def valores_defecto(perfil: int, plan: dict, perfiles: dict, guardado: dict | None) -> dict:
    """Valores por defecto de las preguntas (beta, vol_max, cripto, máx. por activo, nº de activos).

    Salen del perfil elegido (y de plan.yaml). Si el perfil es el mismo que ya tenías guardado, se mantienen tus valores.
    """
    guardado = guardado or {}
    base = config.parametros(perfil, plan, perfiles)
    d = {"beta": base["beta_objetivo"], "vol_max": base["vol_max"], "cripto_max": base["cripto_max"],
         "max_posicion": base["max_posicion"], "max_activos": min(15, plan["limites"]["max_activos"])}
    if guardado.get("perfil") == perfil:
        for k in d:
            if guardado.get(k) is not None:
                d[k] = guardado[k]
    d["cripto_max"] = min(d["cripto_max"], perfiles[perfil]["cripto_max"], CRIPTO_MAX_ABSOLUTO)
    return d


def resumen_objetivos(obj: dict, perfiles: dict) -> str:
    perfil = obj["perfil"]
    fac = ", ".join(f"{f} {v:+.2f}" for f, v in (obj.get("factores") or {}).items() if v is not None) or "libres"
    lineas = [
        f"  Broker: {obj['broker']}",
        f"  Perfil de riesgo: {perfil} ({perfiles[perfil]['nombre']})",
        f"  Beta objetivo: {obj['beta']:g}",
        f"  Volatilidad máxima: {fmt_pct(obj['vol_max'])}",
        f"  Factores: {fac}",
        f"  Cripto máx.: {fmt_pct(obj['cripto_max'])}   Máx. por activo: {fmt_pct(obj['max_posicion'])}   "
        f"Máx. de activos: {obj['max_activos']}",
        f"  Horizonte: {obj['horizonte_anios']:g} años   Patrimonio objetivo: "
        + ("ninguno" if obj.get("objetivo_eur") is None else f"{obj['objetivo_eur']:,.0f} €".replace(",", ".")),
    ]
    return "\n".join(lineas)


def vol_minima_aceptable(vmin: float) -> float:
    """Menor volatilidad que se acepta: algo por encima del mínimo teórico (el redondeo de pesos la sube un poco)."""
    return vmin * 1.005


# ---------------------------------------------------------------- entrada/salida
def preguntar(texto: str, defecto, validar: Callable[[str], object], formato: Callable[[object], str] | None = None):
    """Hace una pregunta y repite hasta que la respuesta sea válida.

    Se muestra el valor actual entre corchetes; Enter lo mantiene. `validar(txt)` devuelve el valor
    o lanza ValueError con un mensaje. Ctrl+C o fin de la entrada lanzan Cancelado.
    """
    mostrado = "" if defecto is None and formato is None else (formato(defecto) if formato else str(defecto))
    sufijo = f" [{mostrado}]" if mostrado != "" else ""
    while True:
        try:
            resp = input(f"{texto}{sufijo}: ")
        except (KeyboardInterrupt, EOFError):
            raise Cancelado() from None
        if not sys.stdin.isatty():
            print(resp)          # con entrada redirigida no se ve lo escrito: lo repetimos
        resp = resp.strip()
        if resp == "":
            if mostrado == "":
                resp = ""
            else:
                resp = mostrado
        try:
            return validar(resp)
        except ValueError as e:
            print(f"  -> {e}. Inténtalo de nuevo.")


def _si_no(defecto: str = "n") -> Callable[[str], bool]:
    """Validador de s/n; Enter (texto vacío) = el valor por defecto."""
    def val(txt: str) -> bool:
        return _parse_si_no(txt or defecto)
    return val


def _parse_si_no(txt: str) -> bool:
    t = txt.strip().lower()
    if t in ("s", "si", "sí", "y", "yes"):
        return True
    if t in ("n", "no"):
        return False
    raise ValueError("responde s o n")


# ---------------------------------------------------------------- contexto (acceso a datos y optimizador)
@dataclass
class Contexto:
    plan: dict
    perfiles: dict
    brokers: list[str]
    # (broker, parámetros) -> volatilidad mínima posible; lanza InfactibleError con el diagnóstico si no hay cartera
    vol_minima: Callable[[str, dict], float]
    frontera: Callable[[str, dict], list[dict]]                   # filas {vol_max, vol, rendimiento, ...}
    rango_factor: Callable[[str, dict, str], tuple | None]
    calcular: Callable[[str, dict], object]                       # lanza InfactibleError si no hay solución
    mostrar: Callable[[object], None]
    guardar_plan: Callable[[object], None]
    ruta_objetivos: Path | None = None
    guardado: dict = field(default_factory=dict)


def _par(ctx: Contexto, obj: dict) -> dict:
    limpio = {k: v for k, v in obj.items() if k in config.CLAVES_OBJETIVOS}
    return config.parametros(obj["perfil"], ctx.plan, ctx.perfiles, objetivos=limpio)


# ---------------------------------------------------------------- pasos
def _paso_broker(ctx, obj):
    actual = obj.get("broker") or ctx.plan.get("broker_por_defecto") or ctx.brokers[0]
    if actual not in ctx.brokers:
        actual = ctx.brokers[0]
    print("\n1. Broker. Brokers disponibles: " + ", ".join(f"{i}) {b}" for i, b in enumerate(ctx.brokers, 1)))

    def val(t):
        if t in ctx.brokers:
            return t
        if t.isdigit() and 1 <= int(t) <= len(ctx.brokers):
            return ctx.brokers[int(t) - 1]
        raise ValueError("elige uno de la lista (nombre o número)")
    obj["broker"] = preguntar("   ¿Con qué broker vas a invertir?", actual, val)


def _paso_perfil(ctx, obj):
    print("\n2. Perfil de riesgo (1 = conservador ... 5 = muy agresivo)")
    for n, p in sorted(ctx.perfiles.items()):
        print(f"   {n}) {p['nombre']:<13} volatilidad máx. {p['vol_max']*100:g} %   cripto máx. {p['cripto_max']*100:g} %   "
              f"beta {p['beta_objetivo']:g}")
    actual = ctx.guardado.get("perfil") or ctx.plan.get("perfil_por_defecto", 3)

    def val(t):
        if t.isdigit() and int(t) in ctx.perfiles:
            return int(t)
        raise ValueError("el perfil debe ser un número del 1 al 5")
    obj["perfil"] = preguntar("   ¿Qué perfil eliges?", actual, val)
    obj["_def"] = valores_defecto(obj["perfil"], ctx.plan, ctx.perfiles, ctx.guardado)
    obj["factores"] = dict(ctx.guardado.get("factores") or {}) if ctx.guardado.get("perfil") == obj["perfil"] else {}
    obj["factores"] = {f: obj["factores"].get(f) for f in FACTORES}


def _paso_beta(ctx, obj):
    d = obj["_def"]

    def val(t):
        v = parse_numero(t)
        if not 0 <= v <= 2:
            raise ValueError("la beta debe estar entre 0 y 2")
        return v
    print("\n3. Beta objetivo: 1 = la cartera se mueve como el mercado mundial; menos de 1 = más defensiva; más de 1 = más agresiva.")
    obj["beta"] = preguntar("   ¿Qué beta quieres?", obj.get("beta") if obj.get("beta") is not None else d["beta"], val,
                            formato=lambda v: f"{v:g}")


def _paso_vol(ctx, obj) -> bool:
    """Pregunta la volatilidad máxima mostrando antes el mínimo y la frontera. False si hay que cambiar la beta."""
    from .optimizador import InfactibleError
    d = obj["_def"]
    obj.setdefault("cripto_max", d["cripto_max"])
    obj.setdefault("max_posicion", d["max_posicion"])
    obj.setdefault("max_activos", d["max_activos"])
    par = _par(ctx, obj)
    print("\n4. Volatilidad máxima: lo que puede oscilar tu cartera en un año (más volatilidad = más rentabilidad esperada, "
          "pero más sustos).")
    print("   Calculando con tu beta y tus límites (puede tardar un poco)...")
    try:
        vmin = ctx.vol_minima(obj["broker"], par)
        filas = ctx.frontera(obj["broker"], par)
    except InfactibleError as e:
        print(f"   Con esa beta no hay ninguna cartera posible:\n{_sangrar(str(e))}")
        return False
    minimo = vol_minima_aceptable(vmin)
    print(f"   La volatilidad mínima posible con beta {obj['beta']:g} es {vmin*100:.1f} %.")
    validas = [f for f in filas if f.get("rendimiento") is not None]
    if validas:
        print("   Volatilidad que aceptas -> rentabilidad esperada de la mejor cartera (antes de impuestos):")
        for f in validas:
            print(f"     {f['vol_max']*100:5.1f} % -> {f['rendimiento']*100:5.1f} %/año")

    def val(t):
        v = parse_fraccion(t)
        if not 0 < v <= 1:
            raise ValueError("la volatilidad debe estar entre 0 y 100 %")
        if v < minimo:
            raise ValueError(f"por debajo del mínimo posible ({vmin*100:.1f} %) no existe ninguna cartera; "
                             f"elige al menos {math.ceil(minimo * 1000) / 10:g} %")
        return v
    obj["vol_max"] = preguntar("   ¿Qué volatilidad máxima aceptas? (ejemplos: 15, 15%, 0.15)",
                               obj.get("vol_max") if obj.get("vol_max") is not None else d["vol_max"], val, formato=fmt_pct)
    return True


def _sangrar(txt: str) -> str:
    return "\n".join("   " + l for l in txt.splitlines())


def _paso_factores(ctx, obj):
    fijados = any(v is not None for v in obj["factores"].values())
    print("\n5. Factores (opcional): sirven para inclinar la cartera hacia un tipo de empresas.")
    quiere = preguntar("   ¿Quieres fijar exposición a factores? (s/N)" if not fijados else
                       "   ¿Quieres fijar exposición a factores? (S/n)", None, _si_no("s" if fijados else "n"))
    if not quiere:
        obj["factores"] = {f: None for f in FACTORES}
        return
    tol = _par(ctx, obj)["factores_tolerancia"]
    for f in FACTORES:
        par = _par(ctx, obj)
        rango = ctx.rango_factor(obj["broker"], par, f)
        extra = f" Alcanzable con tu beta y tu volatilidad: de {rango[0]:+.2f} a {rango[1]:+.2f}." if rango else ""
        print(f"   {f}: {NOMBRES_FACTOR[f]}. 0 = neutral; positivo = más de ese tipo.{extra}")

        def val(t, f=f, rango=rango):
            if t.strip().lower() in LIBRE or t == "":
                return None
            v = parse_numero(t)
            if rango and not rango[0] - tol <= v <= rango[1] + tol:
                raise ValueError(f"fuera de lo alcanzable ({rango[0]:+.2f} a {rango[1]:+.2f})")
            return v
        obj["factores"][f] = preguntar(f"   Carga objetivo de {f} (Enter o 'libre' = sin fijar)",
                                       obj["factores"].get(f), val,
                                       formato=lambda v: "libre" if v is None else f"{v:g}")


def _paso_limites(ctx, obj):
    d, perfil = obj["_def"], obj["perfil"]
    tope_c = min(ctx.perfiles[perfil]["cripto_max"], CRIPTO_MAX_ABSOLUTO)
    print("\n6. Límites")
    if tope_c <= 0:
        print("   Tu perfil no admite criptomonedas: cripto máx. 0 %.")
        obj["cripto_max"] = 0.0
    else:
        def val_c(t):
            v = parse_fraccion(t)
            if not 0 <= v <= tope_c + 1e-9:
                raise ValueError(f"debe estar entre 0 y {tope_c*100:g} % (máximo de tu perfil; nunca más de 15 %)")
            return v
        obj["cripto_max"] = preguntar(f"   Cripto máxima (hasta {tope_c*100:g} %)",
                                      min(obj.get("cripto_max", d["cripto_max"]), tope_c), val_c, formato=fmt_pct)

    def val_p(t):
        v = parse_fraccion(t)
        if not 0.02 <= v <= 1:
            raise ValueError("debe estar entre 2 % y 100 %")
        return v
    obj["max_posicion"] = preguntar("   Máximo en un solo activo", obj.get("max_posicion", d["max_posicion"]), val_p,
                                    formato=fmt_pct)

    def val_n(t):
        if not t.isdigit() or not 1 <= int(t) <= 15:
            raise ValueError("debe ser un número entero entre 1 y 15")
        if int(t) * obj["max_posicion"] < 1 - 1e-9:
            raise ValueError(f"con {t} activos de máx. {fmt_pct(obj['max_posicion'])} no se llega al 100 %: "
                             "sube el máximo por activo o el número de activos")
        return int(t)
    obj["max_activos"] = preguntar("   Número máximo de activos (hasta 15)", min(obj.get("max_activos", d["max_activos"]), 15),
                                   val_n)


def _paso_horizonte(ctx, obj):
    print("\n7. Horizonte")

    def val_h(t):
        v = parse_numero(t)
        if not 0 < v <= 60:
            raise ValueError("debe estar entre 1 y 60 años")
        return int(v) if v == int(v) else v
    h = ctx.guardado.get("horizonte_anios") or ctx.plan.get("horizonte_anios", 5)
    obj["horizonte_anios"] = preguntar("   ¿Cuántos años vas a invertir?", h, val_h, formato=lambda v: f"{v:g}")

    def val_o(t):
        if t == "" or t.lower() in ("ninguno", "ninguna", "no", "-", "0"):
            return None
        v = parse_dinero(t)
        if v <= 0:
            raise ValueError("debe ser un importe positivo")
        return v
    o = ctx.guardado.get("objetivo_eur") if ctx.guardado.get("objetivo_eur") is not None else ctx.plan.get("objetivo_eur")
    obj["objetivo_eur"] = preguntar("   Patrimonio que quieres alcanzar, en € (opcional; 'ninguno' = sin objetivo)", o, val_o,
                                    formato=lambda v: "ninguno" if v is None else f"{v:g}")


def _objetivos_limpios(obj: dict) -> dict:
    return {k: obj.get(k) for k in config.CLAVES_OBJETIVOS}


# ---------------------------------------------------------------- asistente
def asistente(ctx: Contexto) -> int:
    from .optimizador import InfactibleError
    print("Asistente de objetivos de inversión. Responde a cada pregunta o pulsa Enter para dejar el valor que aparece "
          "entre corchetes.\nCtrl+C para cancelar (no se guarda nada).")
    obj: dict = {}
    try:
        _paso_broker(ctx, obj)
        _paso_perfil(ctx, obj)
        while True:
            _paso_beta(ctx, obj)
            if _paso_vol(ctx, obj):
                break
        _paso_factores(ctx, obj)
        _paso_limites(ctx, obj)
        _paso_horizonte(ctx, obj)

        while True:
            final = _objetivos_limpios(obj)
            print("\nResumen de tus objetivos")
            print(resumen_objetivos(final, ctx.perfiles))
            print("\nCalculando tu plan (puede tardar un poco)...")
            try:
                resultado = ctx.calcular(obj["broker"], _par(ctx, obj))
            except InfactibleError as e:
                print(f"\nCon esos objetivos no hay plan posible:\n{_sangrar(str(e))}")

                def val_m(t):
                    if t in ("1", "2", "3", "4"):
                        return t
                    raise ValueError("elige 1, 2, 3 o 4")
                op = preguntar("\n¿Qué quieres cambiar? 1) volatilidad máxima  2) beta  3) factores  4) salir sin guardar",
                               "1", val_m)
                if op == "4":
                    print("No se ha guardado nada.")
                    return 1
                if op == "2":
                    while True:
                        _paso_beta(ctx, obj)
                        if _paso_vol(ctx, obj):
                            break
                elif op == "1":
                    while not _paso_vol(ctx, obj):
                        _paso_beta(ctx, obj)
                else:
                    _paso_factores(ctx, obj)
                continue
            break

        print()
        ctx.mostrar(resultado)
        if not preguntar("\n¿Guardar estos objetivos? (S/n)", None, _si_no("s")):
            print("No se ha guardado nada.")
            return 0
        ruta = config.guardar_objetivos(final, ctx.ruta_objetivos)
        ctx.guardar_plan(resultado)
        print(f"\nObjetivos guardados en {ruta}")
        print("Plan guardado. Cada mes, para saber cómo repartir tu aportación: python main.py aportacion")
        return 0
    except (Cancelado, KeyboardInterrupt, EOFError):
        print("\nAsistente cancelado, no se ha guardado nada.")
        return 1
