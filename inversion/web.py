"""Lógica de la versión web (sin Streamlit), para poder probarla con pytest.

Reutiliza exactamente los mismos cálculos que la terminal (main.py), pero en vez de leer
mis_objetivos.yaml, plan_actual.json y posiciones.csv recibe esos datos como diccionarios
(los que vienen de Supabase).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import main
from inversion import almacen, cartera, config, montecarlo, optimizador

NOTA = main.NOTA


def preparar_mercado(nombre_broker: str):
    """Datos de mercado + modelo factorial + rendimiento esperado de un broker (lo lento; se cachea en la web)."""
    with contextlib.redirect_stdout(io.StringIO()):          # main._datos imprime mensajes de terminal
        plan_ef, broker, d = main._datos(argparse.Namespace(broker=nombre_broker, refrescar=False))
    tabla, sigma, productos, avisos, rf, primas = main.preparar_mercado(plan_ef, broker, d)
    return {"broker": broker, "tabla": tabla, "sigma": sigma, "productos": productos,
            "avisos": avisos, "rf": rf, "primas": primas}


def objetivos_por_defecto(perfil: int = 3) -> dict:
    """Valores iniciales del formulario: los del perfil y plan.yaml."""
    plan, perfiles = config.cargar_plan(), config.cargar_perfiles()
    p = perfiles[perfil]
    return {"broker": plan.get("broker_por_defecto"), "perfil": perfil,
            "beta": (plan.get("beta") or {}).get("objetivo") or p["beta_objetivo"],
            "vol_max": p.get("vol_max"), "factores": {f: None for f in config.FACTORES},
            "cripto_max": p["cripto_max"], "max_posicion": p["max_posicion"], "max_activos": 15,
            "horizonte_anios": plan.get("horizonte_anios", 5), "objetivo_eur": plan.get("objetivo_eur")}


def parametros(objetivos: dict) -> dict:
    """Objetivos (validados) -> parámetros del optimizador, igual que hace la terminal."""
    obj = config.validar_objetivos(dict(objetivos))
    plan = config.cargar_plan()
    perfil = obj.get("perfil") or plan.get("perfil_por_defecto", 3)
    return config.parametros(perfil, plan, config.cargar_perfiles(), objetivos=obj)


def calcular_plan(objetivos: dict, mercado: dict) -> dict:
    """Calcula el plan (mismo diccionario que data/plan_actual.json). Lanza InfactibleError o ErrorConfig."""
    par = parametros(objetivos)
    res = optimizador.resolver(mercado["tabla"], mercado["sigma"], mercado["productos"], par)
    avisos = list(mercado["avisos"]) + res.notas
    plan_g = main._dict_plan(mercado["broker"], par, res, mercado["tabla"], avisos)
    main._completar_avisos(avisos, mercado["broker"], mercado["productos"], list(plan_g["pesos"]))
    plan_g["avisos"] = avisos
    plan_g["fecha"] = datetime.now().isoformat(timespec="seconds")
    return plan_g


def tabla_aportacion(plan_g: dict, importe: float | None = None, detalle: bool = False) -> pd.DataFrame:
    broker = config.cargar_broker(plan_g["broker"])
    return main.tabla_aportacion(plan_g, broker.por_ticker(), importe, detalle)


def totales(plan_g: dict) -> list[tuple[str, str]]:
    """Totales de la cartera en texto, para mostrarlos como métricas."""
    par, m = plan_g["parametros"], plan_g["metricas"]
    filas = [("Rentabilidad esperada", f"{m['rendimiento']*100:.1f} %/año"),
             ("Volatilidad esperada", f"{m['volatilidad']*100:.1f} %/año"),
             ("Beta", f"{m['beta']:.2f} (objetivo {par['beta_objetivo']:.2f})"),
             ("Cripto", f"{m['cripto']*100:.1f} % (máx. {par['cripto_max']*100:.0f} %)"),
             ("Nº de activos", f"{m['n_activos']} (máx. {par['max_activos']})")]
    for f, o in par["factores_objetivo"].items():
        filas.append((f"Factor {f}", f"{m['cargas'][f]:.2f} (objetivo {o:.2f})"))
    return filas


def cargar_cartera(plan_g: dict, posiciones: list[dict] | None):
    """Posiciones guardadas en Supabase -> Cartera (pasando por un CSV temporal, como en la terminal)."""
    broker = config.cargar_broker(plan_g["broker"])
    with tempfile.TemporaryDirectory() as tmp:
        ruta = Path(tmp) / "posiciones.csv"
        ruta.write_text(almacen.posiciones_a_csv(posiciones), encoding="utf-8")
        c = cartera.cargar_cartera(broker.productos, broker.id, ruta)
    return broker, c


def tabla_seguimiento(plan_g: dict, posiciones: list[dict] | None):
    """Tabla de seguimiento (valor, plusvalía, peso actual vs objetivo). Devuelve (tabla o None, cartera)."""
    broker, c = cargar_cartera(plan_g, posiciones)
    if c.vacia:
        return None, c
    s = cartera.seguimiento(c, plan_g["pesos"], broker.por_ticker())
    df = pd.DataFrame({
        "activo": s["nombre"], "participaciones": s["participaciones"].round(4),
        "coste €": s["coste"].round(0), "valor €": s["valor"].round(0),
        "plusvalía €": s["plusvalia"].round(0), "plusvalía %": (s["plusvalia_pct"] * 100).round(1),
        "peso %": (s["peso"] * 100).round(1), "objetivo %": (s["objetivo"] * 100).round(1),
        "desviación pp": (s["desviacion"] * 100).round(1)})
    return df.sort_values("valor €", ascending=False).set_index("activo"), c


def simular(plan_g: dict, capital: float, aportacion: float, anios: float, objetivo: float | None,
            caminos: int = 5000):
    act = plan_g.get("activos")
    if not act:
        raise ValueError("El plan guardado no tiene los datos para simular: vuelve a calcularlo.")
    pesos = np.array([plan_g["pesos"][t] for t in act["tickers"]])
    return montecarlo.simular(pesos, np.array(act["mu"]), np.array(act["sigma"]), anios, capital,
                              aportacion, None, None, None, objetivo, caminos, 12345)


def tabla_simulacion(r) -> pd.DataFrame:
    filas = [{"año": a, "pesimista (p10)": round(v[10]), "mediana (p50)": round(v[50]),
              "optimista (p90)": round(v[90])} for a, v in r.percentiles_anuales.items()]
    return pd.DataFrame(filas).set_index("año")
