#!/usr/bin/env python
"""Plan de inversión a largo plazo multi-broker (herramienta de análisis personal).

Uso:  python main.py <orden> [opciones]      (python main.py --help para ver las órdenes)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from inversion import cartera, config, fiscal
from inversion.config import ErrorConfig

NOTA_FUERA = "fuera del plan (candidato: false): sin aportaciones; se mantiene salvo que supere el umbral de venta"
NOTA = "Simulación basada en datos históricos y previsiones de terceros; no es asesoramiento financiero."


# ---------------------------------------------------------------- utilidades
def _tabla(df: pd.DataFrame) -> str:
    return df.to_string(na_rep="-")


def _pie() -> None:
    print(f"\n{NOTA}")


def _avisos(avisos: list[str], titulo: str = "Avisos") -> None:
    if avisos:
        print(f"\n{titulo}:")
        for a in avisos:
            print(f"  - {a}")


def _cargar(args):
    plan = config.cargar_plan_efectivo()          # plan.yaml con tus objetivos guardados (mis_objetivos.yaml) encima
    nombre = args.broker or plan.get("broker_por_defecto")
    if not nombre:
        raise ErrorConfig("Indica un broker con --broker (o fija broker_por_defecto en plan.yaml)")
    return plan, config.cargar_broker(nombre)


def _datos(args):
    from inversion.datos import cargar_datos
    plan, broker = _cargar(args)
    print(f"Broker: {broker.nombre}. Cargando datos (si no hay copia válida se descargan; puede tardar)...")
    datos = cargar_datos([p.ticker for p in broker.productos], plan, refrescar=args.refrescar)
    return plan, broker, datos


# ---------------------------------------------------------------- subcomandos
def cmd_productos(args) -> int:
    _, broker = _cargar(args)
    filas = [{
        "ticker": p.ticker, "ISIN": p.isin or "-", "tipo": p.tipo, "bloque": p.bloque,
        "clase": p.clase, "TER %": p.ter, "plan ahorro": "sí" if p.plan_ahorro else "no",
        "confirmado": "sí" if p.confirmado else "no", "candidato": "sí" if p.candidato else "no",
    } for p in broker.productos]
    df = pd.DataFrame(filas).set_index("ticker")
    df["TER %"] = df["TER %"].map(lambda v: "-" if pd.isna(v) else f"{v:.2f}")
    print(f"Productos de {broker.nombre} ({len(df)})\n")
    print(_tabla(df))
    _avisos(broker.avisos)
    return 0


def cmd_datos(args) -> int:
    _, broker, d = _datos(args)
    prec = d.precios
    filas = []
    for p in broker.productos:
        if p.ticker in prec.columns and prec[p.ticker].notna().any():
            s = prec[p.ticker].dropna()
            filas.append({"ticker": p.ticker, "meses": len(s), "desde": str(s.index.min()), "hasta": str(s.index.max())})
        else:
            filas.append({"ticker": p.ticker, "meses": 0, "desde": "-", "hasta": "-"})
    print("\nPrecios mensuales en EUR\n")
    print(_tabla(pd.DataFrame(filas).set_index("ticker")))
    print(f"\nFactores (Fama-French, en EUR): {d.factores.index.min()} a {d.factores.index.max()} "
          f"({len(d.factores)} meses)")
    print(f"Tipo libre de riesgo: {d.fuente_rf}")
    print(f"Índice de referencia (beta de mercado): {d.benchmark}")
    _avisos(d.avisos)
    _pie()
    return 0


def _marcas(fila) -> str:
    return fila["notas"] if isinstance(fila["notas"], str) else ""


def cmd_factores(args) -> int:
    from inversion.factores import estimar_modelo
    plan, broker, d = _datos(args)
    m = estimar_modelo(d, broker.productos, **_k_alpha(plan))
    t = pd.DataFrame(index=m.index)
    for c, n in (("beta", "beta"), ("SMB", "SMB"), ("HML", "HML"), ("RMW", "RMW"), ("CMA", "CMA"), ("WML", "WML")):
        t[n] = m[c].map(lambda v: "-" if pd.isna(v) else f"{v:.2f}")
    t["alpha %/año"] = m["alpha_anual"].map(lambda v: "-" if pd.isna(v) else f"{v*100:.1f}")
    t["t alpha"] = m["t_alpha"].map(lambda v: "-" if pd.isna(v) else f"{v:.1f}")
    t["alpha red. %"] = m["alpha_reducido_anual"].map(lambda v: "-" if pd.isna(v) else f"{v*100:.1f}")
    t["R²"] = m["r2"].map(lambda v: "-" if pd.isna(v) else f"{v:.2f}")
    t["meses"] = m["meses"]
    t["marcas"] = m["notas"]
    print("\nBeta de mercado (frente a MSCI World en EUR), cargas factoriales y alpha anual\n")
    print(_tabla(t))
    print("\nalpha red. = alpha reducido hacia cero según su significación (t). "
          "'alpha no fiable' = no hay que fiarse del alpha.")
    _avisos(d.avisos)
    _pie()
    return 0


ARCHIVO_PLAN = config.RAIZ / "data" / "plan_actual.json"
CLAVES_FACTOR = {"SMB": "smb", "HML": "hml", "RMW": "rmw", "CMA": "cma", "WML": "wml"}


def _corto(nombre: str, n: int = 28) -> str:
    return nombre if len(nombre) <= n else nombre[: n - 1] + "…"


def _pct(v, d=1) -> str:
    return "-" if v is None or pd.isna(v) else f"{v * 100:.{d}f}"


def preparar_mercado(plan, broker, d):
    """Fases 1-3: modelo factorial, rendimiento esperado y covarianza. Solo depende del broker (no de tus objetivos)."""
    from inversion import optimizador, rendimiento
    from inversion.factores import estimar_modelo
    avisos = list(d.avisos)
    productos = broker.por_ticker()
    modelo = estimar_modelo(d, broker.productos, **_k_alpha(plan))
    sin_modelo = [t for t in modelo.index if pd.isna(modelo.loc[t, "beta"])]
    if sin_modelo:
        avisos.append("Excluidos por tener pocos datos para estimar el modelo: " + ", ".join(sin_modelo))
    primas = rendimiento.primas_factores(plan.get("factores", {}).get("region", "Developed"))
    rf = rendimiento.rf_actual(d.factores)
    hist = rendimiento.rendimiento_historico(modelo, primas, rf)
    # el índice de referencia solo sirve de regresor; si no es un producto del broker no es candidato
    hist = hist.loc[[t for t in hist.index if t in productos and productos[t].candidato]]
    sigma, aviso_cov, _ = optimizador.covarianza_anual(d.rentabilidades, list(hist.index))
    avisos.append(aviso_cov)
    excluidos = [p for p in broker.productos if not p.candidato]
    if excluidos:
        avisos.append("Fuera del plan (candidato: false): "
                      + ", ".join(f"{p.nombre} ({p.ticker})" for p in excluidos))
    validas, av_prev = rendimiento.cargar_previsiones()
    avisos += av_prev
    tabla, av_bl = rendimiento.combinar_previsiones(
        hist, productos, sigma, validas, plan.get("peso_previsiones", 0.5))
    avisos += av_bl
    tabla = tabla.join(hist.drop(columns=["mu_hist"]))
    return tabla, sigma, productos, avisos, rf, primas


def parametros_cli(args, plan, objetivos) -> dict:
    """Perfil + plan.yaml + mis_objetivos.yaml + opciones de la línea de comandos (prioridad: CLI > objetivos > plan > perfil)."""
    perfiles = config.cargar_perfiles()
    if args.perfil is not None:
        perfil = args.perfil
    else:
        perfil = objetivos.get("perfil") or plan.get("perfil_por_defecto", 3)
    cambios = {"beta": args.beta, "aversion_riesgo": args.aversion, "cripto_max": args.cripto_max,
               "max_posicion": args.max_posicion, "max_activos": args.max_activos,
               "vol_max": getattr(args, "vol_max", None), "modo": getattr(args, "modo", None)}
    cambios.update({k: getattr(args, k) for k in CLAVES_FACTOR.values()})
    return config.parametros(perfil, plan, perfiles, objetivos=objetivos, **cambios)


def construir_plan(args):
    """Fases 1-4 encadenadas: datos -> modelo factorial -> rendimiento esperado -> optimización."""
    from inversion import optimizador
    objetivos = config.cargar_objetivos()
    plan, broker, d = _datos(args)
    par = parametros_cli(args, config.cargar_plan(), objetivos)
    tabla, sigma, productos, avisos, rf, primas = preparar_mercado(plan, broker, d)
    construir_plan.ultimo = (tabla, sigma, productos, par)      # para --frontera (también si no hay solución)
    res = optimizador.resolver(tabla, sigma, productos, par)
    avisos += res.notas
    return plan, broker, par, tabla, res, avisos, rf, primas


def _k_alpha(plan: dict) -> dict:
    a = plan.get("alpha") or {}
    return {"k_shrink": float(a.get("k_shrink", 4)), "k_shrink_acciones": float(a.get("k_shrink_acciones", 16))}


def _eur(v, importe) -> str:
    return f"{v * importe:,.0f}".replace(",", ".")


def _dict_plan(broker, par, res, tabla, avisos) -> dict:
    """Todo lo que se guarda en data/plan_actual.json (y de donde salen las demás órdenes)."""
    from datetime import datetime
    w, m = res.pesos, res.metricas()
    usados = list(w[w > 0].index)
    activas = res.activas()
    return {
        "fecha": datetime.now().isoformat(timespec="seconds"), "broker": broker.id,
        "modo": par["modo"], "vol_max": par.get("vol_max"), "restricciones_activas": activas,
        "parametros": par, "pesos": {t: round(float(v), 6) for t, v in w[w > 0].items()},
        "rendimiento_esperado": {t: round(float(tabla.loc[t, "mu_final"]), 6) for t in usados},
        "metricas": m, "avisos": avisos,
        # detalle por activo (para el informe): beta, cargas, alpha usado y rendimiento esperado
        "detalle": {t: {"beta": round(float(tabla.loc[t, "beta"]), 4), "alpha": round(float(tabla.loc[t, "alpha_usado"]), 6),
                        "rend": round(float(tabla.loc[t, "mu_final"]), 6),
                        **{f: round(float(tabla.loc[t, f]), 4) for f in config.FACTORES}} for t in usados},
        # para la simulación Monte Carlo (fase 5): rendimiento esperado y covarianza anuales de los activos con peso
        "activos": {"tickers": usados,
                    "mu": [round(float(tabla.loc[t, "mu_final"]), 8) for t in usados],
                    "sigma": [[round(float(x), 10) for x in fila] for fila in
                              res._d.sigma[[res._d.tickers.index(t) for t in usados]][:, [res._d.tickers.index(t) for t in usados]]]},
    }


def guardar_plan_json(plan_g: dict, ruta: Path | None = None) -> Path:
    import json
    ruta = Path(ruta) if ruta is not None else ARCHIVO_PLAN
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(plan_g, ensure_ascii=False, indent=2), encoding="utf-8")
    return ruta


def tabla_aportacion(plan_g: dict, productos: dict, importe: float | None = None, detalle: bool = False) -> pd.DataFrame:
    """Tabla principal: % de la aportación mensual por activo (= peso objetivo), de mayor a menor."""
    pesos = plan_g["pesos"]
    det = plan_g.get("detalle") or {}
    filas = []
    for t, w in sorted(pesos.items(), key=lambda x: -x[1]):
        pr = productos.get(t)
        fila = {"activo": _corto(pr.nombre) if pr else t, "ISIN": (pr.isin if pr else "") or "-",
                "tipo": pr.tipo if pr else "-", "% de tu aportación mensual": _pct(w)}
        if importe:
            fila["€ este mes"] = _eur(w, importe)
        if detalle:
            r = det.get(t, {})
            fila["bloque"] = pr.bloque if pr else "-"
            fila["beta"] = "-" if "beta" not in r else f"{r['beta']:.2f}"
            for f in config.FACTORES:
                fila[f] = "-" if f not in r else f"{r[f]:.2f}"
            fila["alpha %"] = _pct(r.get("alpha"))
            fila["rend. esp. %"] = _pct(r.get("rend"))
        filas.append(fila)
    return pd.DataFrame(filas).set_index("activo")


def mostrar_plan(plan_g: dict, productos: dict, importe: float | None = None, detalle: bool = False) -> None:
    """Resultado principal en porcentajes (sin posiciones) y totales de la cartera."""
    par, m = plan_g["parametros"], plan_g["metricas"]
    df = tabla_aportacion(plan_g, productos, importe, detalle)
    print("Reparto de tu aportación mensual (% de lo que inviertas cada mes)\n")
    print(_tabla(df))
    print(f"  Suma: {sum(plan_g['pesos'].values())*100:.1f} %")
    print("\nTotales de la cartera")
    print(f"  Rentabilidad esperada: {m['rendimiento']*100:.1f} %/año")
    if par["modo"] == "max-rentabilidad":
        print(f"  Volatilidad esperada: {m['volatilidad']*100:.1f} %/año (máx. {par['vol_max']*100:.1f} %)")
    else:
        print(f"  Volatilidad esperada: {m['volatilidad']*100:.1f} %/año")
    print(f"  Beta: {m['beta']:.2f} (objetivo {par['beta_objetivo']:.2f} ± {par['beta_tolerancia']:.2f})")
    for f, o in par["factores_objetivo"].items():
        print(f"  Factor {f}: {m['cargas'][f]:.2f} (objetivo {o:.2f} ± {par['factores_tolerancia']:.2f})")
    print(f"  Cripto: {m['cripto']*100:.1f} % (máx. {par['cripto_max']*100:.0f} %)")
    print(f"  Nº de activos: {m['n_activos']} (máx. {par['max_activos']})")
    if detalle:
        print(f"  Materias primas: {m['materias_primas']*100:.1f} % (máx. {par['materias_primas_max']*100:.0f} %)   "
              "Bloques: " + "  ".join(f"{b} {v*100:.1f} %" for b, v in m["bloques"].items()))
        cargas = "  ".join(f"{f} {m['cargas'][f]:.2f}" for f in config.FACTORES)
        print(f"  Cargas factoriales: {cargas}")
    if par["modo"] == "max-rentabilidad":
        activas = plan_g.get("restricciones_activas") or []
        if "la volatilidad máxima" in activas:
            print("  -> Usas todo el riesgo permitido: con más volatilidad máxima podrías aspirar a más rentabilidad.")
        else:
            otras = [a for a in activas if a != "la volatilidad máxima"]
            print("  -> No usas todo el riesgo permitido; la rentabilidad la limita: "
                  + (", ".join(otras) if otras else "el conjunto de restricciones") + ".")
    if any(productos[t].futuros for t in plan_g["pesos"] if t in productos):
        print("  Aviso: hay un ETC de materia prima sobre futuros (p. ej. petróleo): sufre coste de 'roll' (contango) "
              "a largo plazo; el oro físico no lo sufre.")
    print("\nTus posiciones actuales no se tienen en cuenta: este reparto es para el dinero nuevo de cada mes.")


def _completar_avisos(avisos: list[str], broker, productos: dict, usados: list[str]) -> None:
    sin_conf = [t for t in usados if not productos[t].confirmado]
    if sin_conf:
        avisos.append(f"{len(sin_conf)} de los productos elegidos aún no están confirmados en la app del broker: "
                      + ", ".join(sin_conf))
    avisos += [a for a in broker.avisos if "sin confirmar" not in a and "roll" not in a]


def cmd_plan(args) -> int:
    from inversion.optimizador import InfactibleError
    try:
        plan, broker, par, tabla, res, avisos, rf, primas = construir_plan(args)
    except InfactibleError as e:
        print(f"\nNo se ha podido generar el plan:\n{e}", file=sys.stderr)
        if getattr(args, "frontera", False) and hasattr(construir_plan, "ultimo"):
            _mostrar_frontera(construir_plan.ultimo[3])
        return 1
    productos = broker.por_ticker()
    w = res.pesos
    if par["modo"] == "max-rentabilidad":
        print(f"\nParámetros usados: perfil {par['perfil']} ({par['nombre']})")
        print(f"  Objetivo: máxima rentabilidad con volatilidad ≤ {par['vol_max']*100:.1f} % "
              f"y beta {par['beta_objetivo']:.2f} ± {par['beta_tolerancia']:.2f}")
    else:
        print(f"\nParámetros usados: perfil {par['perfil']} ({par['nombre']}), aversión al riesgo {par['aversion_riesgo']}, "
              f"beta objetivo {par['beta_objetivo']:.2f} ± {par['beta_tolerancia']:.2f}")
        print("  Objetivo: rendimiento esperado menos penalización por riesgo (modo media-varianza).")
    fo = ", ".join(f"{f} {v:.2f}" for f, v in par["factores_objetivo"].items()) or "ninguno"
    print(f"  Factores objetivo: {fo} (± {par['factores_tolerancia']:.2f}). Cripto máx. {par['cripto_max']:.0%}, "
          f"materias primas máx. {par['materias_primas_max']:.0%}, máx. por activo {par['max_posicion']:.0%}, "
          f"máx. {par['max_activos']} activos.")
    excl = [p for p in broker.productos if not p.candidato]
    if excl:
        print("  Excluidos del optimizador (candidato: false): " + ", ".join(f"{p.nombre} ({p.ticker})" for p in excl) + ".")
    print(f"  Tipo libre de riesgo {rf*100:.2f} %/año; prima de mercado {primas['Mkt-RF']*100:.1f} %/año (media de French desde 1990).\n")

    plan_g = _dict_plan(broker, par, res, tabla, avisos)
    mostrar_plan(plan_g, productos, args.importe, getattr(args, "detalle", False))

    _completar_avisos(avisos, broker, productos, list(w[w > 0].index))
    plan_g["avisos"] = avisos
    _avisos(avisos)
    if getattr(args, "frontera", False):
        _mostrar_frontera(par)
    _pie()
    guardar_plan_json(plan_g)
    return 0


def _plan_guardado() -> dict | None:
    import json
    if not ARCHIVO_PLAN.exists():
        print("Todavía no hay plan guardado. Ejecuta primero: python main.py plan --broker trade_republic --perfil N")
        return None
    return json.loads(ARCHIVO_PLAN.read_text(encoding="utf-8"))


def _cartera_de(args, plan_g):
    """Carga broker y posiciones. Devuelve (broker, cartera)."""
    from inversion import cartera
    broker = config.cargar_broker(args.broker or plan_g["broker"])
    c = cartera.cargar_cartera(broker.productos, broker.id, args.posiciones)
    return broker, c


def _cartera_vacia():
    """Cartera sin posiciones (se usa cuando no se piden --con-posiciones)."""
    from inversion.cartera import Cartera
    cols = ["nombre", "participaciones", "coste", "precio", "valor", "reconocida"]
    return Cartera(pd.DataFrame(columns=["ticker"]), pd.DataFrame(columns=cols), [], "", True)


def _prop_solo_pesos(plan_g, importe):
    """Reparto de la aportación = pesos objetivo (sin mirar las posiciones)."""
    from inversion.cartera import Propuesta
    pesos = plan_g["pesos"]
    tot = sum(pesos.values())
    reparto = {t: w / tot for t, w in pesos.items()}
    return Propuesta(reparto, {t: v * (importe or 0.0) for t, v in reparto.items()}, float(importe or 0.0), False, [], [], float(importe or 0.0))


def _aviso_vacia(c) -> None:
    if c.vacia:
        print("\nEl fichero de posiciones está vacío (o no tiene posiciones de este broker): "
              "no hay nada que seguir todavía.")


def cmd_seguimiento(args) -> int:
    from inversion import cartera
    plan_g = _plan_guardado()
    if plan_g is None:
        return 1
    broker, c = _cartera_de(args, plan_g)
    print(f"Seguimiento de posiciones en {broker.nombre} (plan del {plan_g['fecha'][:10]})")
    if c.vacia:
        _aviso_vacia(c)
        _avisos(c.avisos)
        _pie()
        return 0
    s = cartera.seguimiento(c, plan_g["pesos"], broker.por_ticker())
    filas = []
    for k, r in s.sort_values("valor", ascending=False).iterrows():
        filas.append({"activo": _corto(r["nombre"]), "ticker": k if r["reconocida"] else "?",
                      "particip.": f"{r['participaciones']:.4g}", "coste €": f"{r['coste']:,.0f}",
                      "valor €": f"{r['valor']:,.0f}", "plusv. €": f"{r['plusvalia']:+,.0f}",
                      "plusv. %": "-" if pd.isna(r["plusvalia_pct"]) else f"{r['plusvalia_pct']*100:+.1f}",
                      "peso %": _pct(r["peso"]), "objetivo %": _pct(r["objetivo"]),
                      "desv. pp": f"{r['desviacion']*100:+.1f}"})
        pr = broker.por_ticker().get(k) if r["reconocida"] else None
        if pr is not None and not pr.candidato:
            filas[-1]["nota"] = NOTA_FUERA
    print(f"Precios: último cierre mensual en la caché ({c.fecha_precio}); no son precios en directo.\n")
    print(_tabla(pd.DataFrame(filas).set_index("activo")))
    coste, valor = s["coste"].sum(), s["valor"].sum()
    print(f"\nTotales: coste {coste:,.0f} €   valor {valor:,.0f} €   plusvalía latente {valor-coste:+,.0f} € "
          f"({(valor/coste-1)*100:+.1f} %)" if coste else f"\nTotal: valor {valor:,.0f} €")
    _avisos(c.avisos)
    _pie()
    return 0


def _mostrar_fiscal_ventas(c, prop, otras: float = 0.0) -> None:
    """Plusvalía FIFO de las ventas propuestas y, si fiscal.yaml está confirmado, el impuesto estimado."""
    from inversion import fiscal
    a = fiscal.analizar_ventas(c, prop.ventas, prop.reparto, fiscal.cargar_fiscal(), otras)
    print("\nFiscalidad de las ventas (FIFO: se venden primero los lotes más antiguos)")
    for v in a.ventas:
        f = v["fifo"]
        print(f"  {v['ticker']}: ganancia FIFO {f.ganancia:+,.0f} € (coste {f.coste:,.0f} €, valor {f.valor:,.0f} €)"
              + "".join(f"\n      lote {l['fecha'] or 's/f'}: {l['participaciones']:.4f} part., ganancia {l['ganancia']:+,.0f} €"
                        for l in f.lotes))
    print(f"  Ganancia total de las ventas: {a.ganancia_total:+,.0f} €")
    if a.impuesto is not None:
        extra = f" (sumando {otras:,.0f} € de otras ganancias del año)" if otras else ""
        print(f"  Impuesto estimado (base del ahorro, cuota incremental){extra}: {a.impuesto:,.0f} €")
    for n in a.notas:
        print(f"  Nota: {n}")
    _avisos(a.avisos, "Avisos fiscales")


def _mostrar_propuesta(args, plan_g, broker, c, prop, titulo) -> None:
    from inversion import cartera
    productos = broker.por_ticker()
    V = c.total
    pesos = plan_g["pesos"]
    valores = c.valores()
    print(f"{titulo} (plan del {plan_g['fecha'][:10]}, perfil {plan_g['parametros']['perfil']}, {broker.nombre})")
    if c.vacia:
        _aviso_vacia(c)
    else:
        print(f"Valor actual de la cartera: {V:,.0f} € (precios de {c.fecha_precio}).")
    if prop.es_referencia and not c.vacia:
        print(f"No has indicado --importe: el reparto se calcula como porcentajes para un importe de referencia "
              f"de {prop.importe_base:,.0f} € ({args.referencia*100:.0f} % del valor de la cartera; cámbialo con --referencia). "
              f"Con un importe distinto el reparto cambia algo.")
    if prop.ventas:
        print(f"\nVentas propuestas (desviación mayor de {args.umbral_venta*100:.0f} pp):")
        filas = [{"activo": _corto(v["nombre"]), "ticker": v["ticker"], "participaciones": f"{v['participaciones']:.4f}",
                  "precio €": f"{v['precio']:,.2f}", "importe €": f"{v['importe']:,.0f}"} for v in prop.ventas]
        print(_tabla(pd.DataFrame(filas).set_index("activo")))
        print(f"  Total vendido: {sum(v['importe'] for v in prop.ventas):,.0f} €. Ese dinero se suma a la aportación en el reparto.")
        _mostrar_fiscal_ventas(c, prop, getattr(args, "otras_ganancias", 0.0) or 0.0)
    elif getattr(args, "umbral_venta", None) is not None and args.orden == "rebalanceo":
        print(f"\nNinguna desviación supera {args.umbral_venta*100:.0f} pp: no hace falta vender nada.")
    filas = []
    for t, w in sorted(pesos.items(), key=lambda x: -x[1]):
        pr = productos.get(t)
        fila = {"activo": _corto(pr.nombre) if pr else t, "ticker": t, "ISIN": (pr.isin if pr else "") or "-",
                "peso actual %": _pct(valores.get(t, 0.0) / V) if V else "-", "objetivo %": _pct(w),
                "aport. mes %": _pct(prop.reparto.get(t, 0.0))}
        if args.importe:
            fila["€ este mes"] = f"{prop.importes.get(t, 0.0):,.0f}"
        if pr and not pr.plan_ahorro:
            fila["nota"] = "compra manual, no disponible en plan de ahorro"
        filas.append(fila)
    for k, r in (c.posiciones.iterrows() if len(c.posiciones) else []):
        pr = productos.get(k) if r["reconocida"] else None
        if pr is not None and not pr.candidato and k not in pesos:
            filas.append({"activo": _corto(pr.nombre), "ticker": k, "ISIN": pr.isin or "-",
                          "peso actual %": _pct(valores.get(k, 0.0) / V) if V else "-", "objetivo %": _pct(0.0),
                          "aport. mes %": _pct(0.0), **({"€ este mes": "0"} if args.importe else {}),
                          "nota": NOTA_FUERA})
    print("\nReparto de la aportación del mes (% sobre " + ("la aportación + lo vendido" if prop.ventas else "la aportación") + ")\n")
    print(_tabla(pd.DataFrame(filas).set_index("activo")))
    print(f"  Suma: {sum(prop.reparto.values())*100:.1f} %")
    fuera = c.posiciones[~c.posiciones["reconocida"]] if len(c.posiciones) else []
    if len(fuera):
        print(f"\n{len(fuera)} posición(es) no reconocida(s) cuentan en el total pero no tienen objetivo.")
    _avisos(c.avisos + prop.avisos)
    if args.minimo_orden and args.importe:
        print(f"\nMínimo por orden aplicado: {args.minimo_orden:.2f} € (importes menores agrupados en el activo con más hueco).")
    _pie()


def _proponer(args, vender: bool) -> int:
    from inversion import cartera
    plan_g = _plan_guardado()
    if plan_g is None:
        return 1
    broker, c = _cartera_de(args, plan_g)
    umbral = None
    if vender:
        args.umbral_venta = args.umbral_venta if args.umbral_venta is not None else config.cargar_plan().get("umbral_venta", 0.05)
        umbral = args.umbral_venta
    prop = cartera.proponer(c, plan_g["pesos"], args.importe, args.referencia, args.minimo_orden, umbral,
                            broker.por_ticker())
    _mostrar_propuesta(args, plan_g, broker, c, prop, "Rebalanceo" if vender else "Aportación")
    return 0


def cmd_fiscal(args) -> int:
    from inversion import fiscal
    plan_g = _plan_guardado()
    if plan_g is None:
        return 1
    broker, c = _cartera_de(args, plan_g)
    print(f"Fiscalidad de tus posiciones en {broker.nombre} (criterio FIFO, base del ahorro, España)")
    if c.vacia:
        _aviso_vacia(c)
        _avisos(c.avisos)
        _pie()
        return 0
    print(f"Precios: último cierre mensual en la caché ({c.fecha_precio}); no son precios en directo.\n")
    lat = fiscal.plusvalia_latente(c).sort_values(["ticker", "fecha_compra"])
    filas = [{"activo": _corto(str(r["nombre"])), "ticker": r["ticker"], "fecha compra": r["fecha_compra"] or "-",
              "particip.": f"{r['participaciones']:.4g}", "precio medio €": "-" if pd.isna(r["precio_medio"]) else f"{r['precio_medio']:,.2f}",
              "coste €": "-" if pd.isna(r["coste"]) else f"{r['coste']:,.0f}",
              "valor €": "-" if pd.isna(r["valor"]) else f"{r['valor']:,.0f}",
              "plusv. latente €": "-" if pd.isna(r["plusvalia"]) else f"{r['plusvalia']:+,.0f}"} for _, r in lat.iterrows()]
    print("Plusvalía latente por lote (lo que ganarías o perderías si vendieras hoy)\n")
    print(_tabla(pd.DataFrame(filas).set_index("activo")))
    ok = lat.dropna(subset=["plusvalia"])
    print(f"\nTotal con datos completos: coste {ok['coste'].sum():,.0f} €   valor {ok['valor'].sum():,.0f} €   "
          f"plusvalía latente {ok['plusvalia'].sum():+,.0f} €")
    if len(ok) < len(lat):
        print(f"  ({len(lat) - len(ok)} lote(s) sin precio de compra o de mercado no cuentan en el total)")

    umbral = args.umbral_venta if args.umbral_venta is not None else config.cargar_plan().get("umbral_venta", 0.05)
    prop = cartera.proponer(c, plan_g["pesos"], args.importe, args.referencia, 0.0, umbral, broker.por_ticker())
    print(f"\nSimulación FIFO de las ventas del rebalanceo actual (umbral {umbral*100:.0f} pp)")
    if prop.ventas:
        _mostrar_fiscal_ventas(c, prop, args.otras_ganancias or 0.0)
    else:
        print("  El rebalanceo no propone ventas: no hay plusvalía que tributar.")
    _avisos(c.avisos)
    _pie()
    return 0


def cmd_informe(args) -> int:
    from inversion import informe, montecarlo, rendimiento
    from inversion.cartera import seguimiento as seguir
    import numpy as np
    plan_g = _plan_guardado()
    if plan_g is None:
        return 1
    plan = config.cargar_plan_efectivo()
    broker, c = _cartera_de(args, plan_g)
    avisos = []
    d = informe.DatosInforme(plan_g=plan_g, broker=broker, productos=broker.por_ticker(), cartera=c, importe=args.importe)
    # reparto de la aportación y seguimiento
    prop = cartera.proponer(c, plan_g["pesos"], args.importe, 0.05, 0.0, None, broker.por_ticker())
    if not c.vacia:
        d.prop = prop
        d.seguimiento = seguir(c, plan_g["pesos"], broker.por_ticker())
        d.latente = fiscal.plusvalia_latente(c)
    # Monte Carlo
    act = plan_g.get("activos")
    if act:
        media = args.aportacion_media
        sin_aport = media is None and args.aportacion_min is None
        if sin_aport:
            media = 500.0
            avisos.append("No has indicado aportación mensual (--aportacion-media): la simulación usa 500 €/mes como ejemplo.")
        if (args.aportacion_min is None) != (args.aportacion_max is None):
            print("Indica --aportacion-min y --aportacion-max a la vez.")
            return 1
        anios = args.anios or plan.get("horizonte_anios", 5)
        capital = args.capital_inicial if args.capital_inicial is not None else (0.0 if c.vacia else c.total)
        tickers = act["tickers"]
        d.mc = montecarlo.simular(np.array([plan_g["pesos"][t] for t in tickers]), np.array(act["mu"]), np.array(act["sigma"]),
                                  anios, capital, media or 0.0, args.aportacion_min, args.aportacion_max,
                                  args.aportacion_dispersion, plan.get("objetivo_eur"), args.caminos, args.semilla)
        if args.aportacion_min is not None:
            ap = f"uniforme entre {args.aportacion_min:,.0f} y {args.aportacion_max:,.0f} € al mes"
        elif args.aportacion_dispersion:
            ap = f"normal (media {media:,.0f} €, dispersión {args.aportacion_dispersion:,.0f} €) al mes"
        else:
            ap = f"fija de {media:,.0f} € al mes" + (" (importe de ejemplo)" if sin_aport else "")
        d.texto_mc = (f"{d.mc.n_caminos:,} caminos, {d.mc.anios:g} años. Capital inicial {capital:,.0f} €; aportación {ap}. "
                      f"Total aportado (p10 / medio / p90): {d.mc.total_aportado_rango[0]:,.0f} / {d.mc.total_aportado_medio:,.0f} / "
                      f"{d.mc.total_aportado_rango[1]:,.0f} € (más el capital inicial).")
    d.previsiones, d.avisos_previsiones = rendimiento.cargar_previsiones()
    d.extra_avisos = avisos
    carpeta = Path(args.salida) if args.salida else Path("/home/user/informes")
    ruta_html, ruta_xlsx, av = informe.generar(d, carpeta)
    for r in (ruta_html, ruta_xlsx):
        print(f"Generado: {r} ({r.stat().st_size / 1e6:.2f} MB)")
    print("El Excel usa el mapeo de columnas de config/excel.yaml: edítalo para adaptarlo a tu hoja de patrimonio sin tocar código.")
    _avisos(av + avisos)
    if getattr(args, "patrimonio", None):
        print()
        return _exportar_hoja(args, plan_g, args.patrimonio, None)
    _pie()
    return 0


def _cartera_valorada(args, plan_g):
    """Para la hoja de patrimonio se muestran tus posiciones (como en tu hoja), pero el reparto de la aportación
    es igual al peso objetivo salvo que pidas --con-posiciones."""
    from inversion import cartera
    broker, c = _cartera_de(args, plan_g)
    if args.con_posiciones:
        prop = cartera.proponer(c, plan_g["pesos"], args.importe, 0.05, 0.0, None, broker.por_ticker())
    else:
        prop = _prop_solo_pesos(plan_g, args.importe)
    return broker, c, prop


def _exportar_hoja(args, plan_g, origen, salida) -> int:
    from inversion import patrimonio
    broker, c, prop = _cartera_valorada(args, plan_g)
    ruta, hoja, av = patrimonio.exportar_patrimonio(origen, salida, plan_g, broker, c, prop, args.importe)
    print(f"Generado: {ruta}")
    print(f"Hoja nueva '{hoja}' con la misma maqueta que tu hoja de patrimonio (tus hojas originales están intactas; "
          f"el fichero original no se ha tocado).")
    print("Plan a la derecha (columnas G a K) y, debajo, la tabla de activos nuevos a comprar. "
          "Los textos de la maqueta se ajustan en config/excel.yaml (apartado patrimonio).")
    if not c.vacia:
        print(f"Posiciones valoradas con los precios de la caché ({c.fecha_precio}); los productos no reconocidos se valoran a su precio de compra.")
    _avisos(av)
    _pie()
    return 0


def cmd_exportar_patrimonio(args) -> int:
    plan_g = _plan_guardado()
    if plan_g is None:
        return 1
    return _exportar_hoja(args, plan_g, args.ruta, args.salida)


def cmd_importar_excel(args) -> int:
    from inversion import importar
    plan, broker = _cargar(args)
    res = importar.importar(args.ruta, broker, args.hoja, args.salida)
    f = res.fecha.strftime("%d-%m-%Y") if res.fecha else "sin fecha"
    print(f"Importado de la hoja '{res.hoja}' ({f}), broker {broker.nombre}: {len(res.filas)} posición(es).\n")
    tabla = pd.DataFrame([{"nombre en la app": _corto(x.nombre, 30), "sección": x.seccion, "ticker": x.ticker or "?",
                           "ISIN": x.isin or "-", "precio medio": f"{x.precio_medio:,.2f}", "rend. %": "-" if x.rendimiento is None else f"{x.rendimiento*100:+.2f}",
                           "posición €": f"{x.posicion:,.2f}", "precio actual": f"{x.precio_actual:,.2f}",
                           "particip.": f"{x.participaciones:.6f}", "en el broker": x.producto and _corto(x.producto, 32) or "NO"}
                          for x in res.filas]).set_index("nombre en la app")
    print(_tabla(tabla))
    print(f"\nValor total según la hoja (suma de 'Posicion'): {res.total_hoja:,.2f} €")
    if res.ruta_csv:
        print(f"Escrito: {res.ruta_csv}" + (f"   (copia del anterior: {res.copia})" if res.copia else ""))
        c = cartera.cargar_cartera(broker.productos, broker.id, res.ruta_csv)
        if not c.vacia:
            sin_reconocer = c.posiciones[~c.posiciones["reconocida"].astype(bool)]["valor"].sum()
            hoja_rec = sum(x.posicion for x in res.filas if x.ticker)
            hoja_no = res.total_hoja - hoja_rec
            print(f"Valor con precios de la caché (cierre mensual {c.fecha_precio}): {c.total:,.2f} € "
                  f"(diferencia {c.total - res.total_hoja:+,.2f} €).")
            print("  La diferencia viene de que 'seguimiento' valora con el ÚLTIMO CIERRE MENSUAL de la caché, no con el precio de la app "
                  f"de hoy; y los productos sin emparejar ({hoja_no:,.2f} € en la hoja) se valoran a su precio de compra "
                  f"({sin_reconocer:,.2f} €), no a su valor actual.")
    _avisos(res.avisos)
    _pie()
    return 0


def _aviso_plan_antiguo(plan_g) -> None:
    from datetime import datetime
    ruta = config.RUTA_OBJETIVOS
    if ruta.exists() and (datetime.fromtimestamp(ruta.stat().st_mtime) - datetime.fromisoformat(plan_g["fecha"])).total_seconds() > 2:
        print("Atención: has cambiado tus objetivos después de generar este plan. "
              "Ejecuta 'python main.py objetivos' (o 'python main.py plan') para actualizarlo.\n")


def cmd_aportacion(args) -> int:
    if args.con_posiciones:
        return _proponer(args, vender=False)
    plan_g = _plan_guardado()
    if plan_g is None:
        return 1
    broker = config.cargar_broker(args.broker or plan_g["broker"])
    par = plan_g["parametros"]
    print(f"Aportación mensual en {broker.nombre} (plan del {plan_g['fecha'][:10]}, perfil {par['perfil']} ({par['nombre']}))\n")
    _aviso_plan_antiguo(plan_g)
    mostrar_plan(plan_g, broker.por_ticker(), args.importe, args.detalle)
    if args.posiciones:
        print("(Has indicado --posiciones, pero se ignoran: usa --con-posiciones para tenerlas en cuenta.)")
    avisos = [a for a in plan_g.get("avisos", []) if "confirmados" in a or "contango" in a or "Sin previsión" in a]
    _avisos(avisos)
    _pie()
    return 0


def cmd_rebalanceo(args) -> int:
    return _proponer(args, vender=True)


def cmd_simulacion(args) -> int:
    import numpy as np
    from inversion import montecarlo
    plan_g = _plan_guardado()
    if plan_g is None:
        return 1
    act = plan_g.get("activos")
    if not act:
        print("El plan guardado no incluye rendimientos y covarianzas. Vuelve a ejecutar: python main.py plan ...")
        return 1
    plan = config.cargar_plan_efectivo()
    anios = args.anios or plan.get("horizonte_anios", 5)
    objetivo = plan.get("objetivo_eur")
    tickers = act["tickers"]
    pesos = np.array([plan_g["pesos"][t] for t in tickers])
    capital, origen = args.capital_inicial, "indicado con --capital-inicial"
    avisos = []
    if capital is None:
        _, c = _cartera_de(args, plan_g)
        capital, origen = (0.0, "no hay posiciones") if c.vacia else (c.total, f"valor de tus posiciones (precios de {c.fecha_precio})")
    media = args.aportacion_media
    if (args.aportacion_min is None) != (args.aportacion_max is None):
        print("Indica --aportacion-min y --aportacion-max a la vez.")
        return 1
    if args.aportacion_min is not None:
        media_txt = f"uniforme entre {args.aportacion_min:,.0f} y {args.aportacion_max:,.0f} € al mes"
    elif args.aportacion_dispersion:
        media_txt = f"normal truncada (media {media or 0:,.0f} €, dispersión {args.aportacion_dispersion:,.0f} €) al mes"
    else:
        media_txt = f"fija de {media or 0:,.0f} € al mes"
    if not media and args.aportacion_min is None:
        avisos.append("No has indicado aportación mensual (--aportacion-media): se simula solo el capital inicial.")
    r = montecarlo.simular(pesos, np.array(act["mu"]), np.array(act["sigma"]), anios, capital, media or 0.0,
                           args.aportacion_min, args.aportacion_max, args.aportacion_dispersion, objetivo,
                           args.caminos, args.semilla)
    m = plan_g["metricas"]
    print(f"Simulación Monte Carlo: {r.n_caminos:,} caminos, {r.anios:g} años, semilla {r.semilla}")
    print(f"  Plan del {plan_g['fecha'][:10]} (perfil {plan_g['parametros']['perfil']}): rendimiento esperado "
          f"{m['rendimiento']*100:.1f} %/año, volatilidad {m['volatilidad']*100:.1f} %/año, {m['n_activos']} activos.")
    print(f"  Capital inicial: {capital:,.0f} € ({origen}). Aportación: {media_txt}.")
    print(f"  Total aportado (percentiles 10 / media / 90): {r.total_aportado_rango[0]:,.0f} / "
          f"{r.total_aportado_medio:,.0f} / {r.total_aportado_rango[1]:,.0f} € (más el capital inicial)")
    print("\nPatrimonio por año (€, antes de impuestos)\n")
    filas = [{"año": a, "pesimista (p10)": f"{v[10]:,.0f}", "mediana (p50)": f"{v[50]:,.0f}", "optimista (p90)": f"{v[90]:,.0f}"}
             for a, v in r.percentiles_anuales.items()]
    print(_tabla(pd.DataFrame(filas).set_index("año")))
    f = r.percentiles_final
    print(f"\nPatrimonio final: p10 {f[10]:,.0f} €   mediana {f[50]:,.0f} €   p90 {f[90]:,.0f} €")
    if r.prob_objetivo is None:
        print("Objetivo: objetivo_eur es null en plan.yaml, así que no se calcula la probabilidad de alcanzarlo "
              "(rellénalo para verla).")
    else:
        print(f"Probabilidad de alcanzar {r.objetivo:,.0f} €: {r.prob_objetivo*100:.1f} %")
    print(f"Caída máxima (de pico a valle) de la cartera en el horizonte: mediana {r.drawdown_mediana*100:.1f} %, "
          f"percentil 90 {r.drawdown_p90*100:.1f} %")
    print(f"\nNota: {montecarlo.NOTA_NORMAL}")
    _avisos(avisos)
    _pie()
    return 0


def cmd_objetivos(args) -> int:
    """Asistente interactivo: pregunta tus objetivos, calcula el plan y lo guarda."""
    from inversion import asistente, optimizador
    plan = config.cargar_plan()
    cache: dict = {}
    ultimo: dict = {}

    def mercado(nombre):
        if nombre not in cache:
            plan_ef, broker, d = _datos(argparse.Namespace(broker=nombre, refrescar=args.refrescar))
            cache[nombre] = (broker, *preparar_mercado(plan_ef, broker, d))
        return cache[nombre]

    def vol_minima(nombre, par):
        _, tabla, sigma, productos, *_ = mercado(nombre)
        v = optimizador.volatilidad_minima(tabla, sigma, productos, par)
        if v is None:
            optimizador.frontera(tabla, sigma, productos, par)         # lanza InfactibleError con el diagnóstico
            raise optimizador.InfactibleError("No hay ninguna cartera que cumpla las restricciones.")
        return v

    def frontera(nombre, par):
        _, tabla, sigma, productos, *_ = mercado(nombre)
        return optimizador.frontera(tabla, sigma, productos, par, puntos=6)

    def rango_factor(nombre, par, f):
        _, tabla, sigma, productos, *_ = mercado(nombre)
        return optimizador.rango_carga(tabla, sigma, productos, par, f)

    def calcular(nombre, par):
        broker, tabla, sigma, productos, avisos, *_ = mercado(nombre)
        res = optimizador.resolver(tabla, sigma, productos, par)
        avisos = avisos + res.notas
        plan_g = _dict_plan(broker, par, res, tabla, avisos)
        _completar_avisos(avisos, broker, productos, list(plan_g["pesos"]))
        plan_g["avisos"] = avisos
        ultimo["productos"] = productos
        return plan_g

    def mostrar(plan_g):
        mostrar_plan(plan_g, ultimo["productos"], None, args.detalle)
        _avisos([a for a in plan_g["avisos"] if "confirmados" in a])
        _pie()

    def guardar(plan_g):
        from datetime import datetime
        plan_g["fecha"] = datetime.now().isoformat(timespec="seconds")      # el plan es posterior a los objetivos guardados
        guardar_plan_json(plan_g)

    ctx = asistente.Contexto(
        plan=plan, perfiles=config.cargar_perfiles(), brokers=config.listar_brokers(), vol_minima=vol_minima,
        frontera=frontera, rango_factor=rango_factor, calcular=calcular, mostrar=mostrar, guardar_plan=guardar,
        ruta_objetivos=None, guardado=config.cargar_objetivos())
    return asistente.asistente(ctx)


def _mostrar_frontera(par) -> None:
    from inversion import optimizador
    tabla, sigma, productos, _ = construir_plan.ultimo
    print("\nFrontera: máxima rentabilidad según la volatilidad máxima que aceptes "
          f"(beta {par['beta_objetivo']:.2f} ± {par['beta_tolerancia']:.2f} y el resto de restricciones del plan)")
    try:
        filas = optimizador.frontera(tabla, sigma, productos, par)
    except optimizador.InfactibleError as e:
        print(f"  No se puede calcular la frontera:\n{e}")
        return
    df = pd.DataFrame([{"vol. máx. %": _pct(f["vol_max"]), "vol. real %": _pct(f["vol"]),
                        "rend. esp. %": _pct(f["rendimiento"]),
                        "nº activos": "-" if f["n_activos"] is None else f["n_activos"],
                        "cripto %": _pct(f["cripto"])} for f in filas])
    print(_tabla(df.set_index("vol. máx. %")))
    print("  (Cada fila usa la misma heurística de cardinalidad y redondeo que el plan; la primera fila es la volatilidad mínima posible.)")


def _pendiente(fase: int):
    def f(args) -> int:
        print(f"Pendiente: llega en la fase {fase}.")
        return 0
    return f


# ---------------------------------------------------------------- parser
def _num(nombre):
    def f(txt):
        try:
            return float(txt.replace(",", "."))
        except ValueError:
            raise argparse.ArgumentTypeError(f"{nombre}: '{txt}' no es un número")
    return f


def _vol(txt):
    """Volatilidad: acepta 0.15, 15, 15% y coma decimal. Un número mayor que 1 se entiende como porcentaje."""
    t = txt.strip().replace(",", ".")
    try:
        if t.endswith("%"):
            return float(t[:-1]) / 100
        v = float(t)
    except ValueError:
        raise argparse.ArgumentTypeError(f"vol-max: '{txt}' no es un número (ejemplos: 15%, 0.15, 15)")
    return v / 100 if v > 1 else v


def construir_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="main.py", description="Plan de inversión a largo plazo multi-broker. "
                                 "Herramienta de análisis personal: no ejecuta órdenes ni asesora.")
    sub = ap.add_subparsers(dest="orden", required=True, metavar="orden")

    def nuevo(nombre, ayuda, func, broker=True, refrescar=False, alias=()):
        p = sub.add_parser(nombre, help=ayuda, description=ayuda, aliases=list(alias))
        if broker:
            p.add_argument("--broker", help="broker (por defecto, el de plan.yaml)")
        if refrescar:
            p.add_argument("--refrescar", action="store_true", help="vuelve a descargar los datos aunque haya copia válida")
        p.set_defaults(func=func)
        return p

    nuevo("productos", "Lista los productos disponibles en el broker", cmd_productos)
    nuevo("datos", "Descarga o carga los datos de mercado y muestra un resumen", cmd_datos, refrescar=True)
    nuevo("factores", "Estima beta, cargas factoriales y alpha de cada activo", cmd_factores, refrescar=True)

    p = nuevo("objetivos", "Asistente para elegir tus objetivos de inversión (se guardan en config/mis_objetivos.yaml)",
              cmd_objetivos, broker=False, refrescar=True, alias=["asistente"])
    p.add_argument("--detalle", action="store_true", help="muestra también beta, cargas, alpha y rentabilidad de cada activo")

    p = nuevo("plan", "Genera el plan de inversión", cmd_plan, refrescar=True)
    p.add_argument("--detalle", action="store_true", help="muestra también beta, cargas, alpha y rentabilidad de cada activo")
    p.add_argument("--perfil", type=int, choices=range(1, 6), help="perfil de riesgo 1 (conservador) a 5 (muy agresivo)")
    p.add_argument("--beta", type=_num("beta"), help="beta objetivo de la cartera (1.0 = igual que el mercado)")
    p.add_argument("--vol-max", type=_vol, help="volatilidad máxima anual que aceptas, p. ej. 15%% o 0.15 "
                   "(por defecto, la de tu perfil). El programa busca la cartera de máxima rentabilidad sin pasar de ahí")
    p.add_argument("--modo", choices=["max-rentabilidad", "media-varianza"], default="max-rentabilidad",
                   help="max-rentabilidad (por defecto): máxima rentabilidad con tu volatilidad máxima y tu beta; "
                        "media-varianza: método anterior, que equilibra rentabilidad y riesgo con --aversion")
    p.add_argument("--frontera", action="store_true",
                   help="muestra una tabla con la máxima rentabilidad para distintas volatilidades máximas (ayuda a elegir)")
    for f, txt in (("smb", "tamaño"), ("hml", "valor"), ("rmw", "rentabilidad"), ("cma", "inversión"), ("wml", "momentum")):
        p.add_argument(f"--{f}", type=_num(f), help=f"carga objetivo del factor {f.upper()} ({txt})")
    p.add_argument("--cripto-max", type=_num("cripto-max"), help="máximo en cripto (tanto por uno, tope 0,15)")
    p.add_argument("--max-posicion", type=_num("max-posicion"), help="máximo por activo (tanto por uno)")
    p.add_argument("--aversion", type=_num("aversion"), help="aversión al riesgo (solo se usa con --modo media-varianza)")
    p.add_argument("--max-activos", type=int, help="número máximo de activos (tope 15)")
    p.add_argument("--importe", type=_num("importe"), help="importe en euros de la aportación (opcional)")

    def opciones_cartera(p):
        p.add_argument("--posiciones", help="ruta del CSV de posiciones (por defecto data/posiciones.csv)")

    def opciones_simulacion(p):
        p.add_argument("--anios", type=_num("anios"), help="años a simular (por defecto horizonte_anios de plan.yaml)")
        p.add_argument("--aportacion-media", type=_num("aportacion-media"), help="aportación mensual media en euros")
        p.add_argument("--aportacion-min", type=_num("aportacion-min"), help="aportación mensual mínima (uniforme con --aportacion-max)")
        p.add_argument("--aportacion-max", type=_num("aportacion-max"), help="aportación mensual máxima")
        p.add_argument("--aportacion-dispersion", type=_num("aportacion-dispersion"),
                       help="desviación de la aportación mensual (normal truncada en 0, alrededor de --aportacion-media)")
        p.add_argument("--capital-inicial", type=_num("capital-inicial"), help="capital inicial en euros (por defecto, el valor de tus posiciones)")
        p.add_argument("--caminos", type=int, default=10000, help="número de caminos simulados (por defecto 10000)")
        p.add_argument("--semilla", type=int, default=12345, help="semilla del azar (misma semilla = mismo resultado)")

    p = nuevo("simulacion", "Simulación Monte Carlo del patrimonio", cmd_simulacion)
    opciones_cartera(p)
    opciones_simulacion(p)

    def opciones_reparto(p):
        opciones_cartera(p)
        p.add_argument("--importe", type=_num("importe"), help="importe en euros de la aportación")
        p.add_argument("--referencia", type=_num("referencia"), default=0.05,
                       help="sin --importe: aportación de referencia como fracción del valor de la cartera (por defecto 0,05)")
        p.add_argument("--minimo-orden", type=_num("minimo-orden"), default=0.0,
                       help="mínimo en euros por orden/plan de ahorro (por defecto 0 = sin mínimo; compruébalo en la app)")

    p = nuevo("aportacion", "Reparto (%) de tu aportación mensual según tu plan (sin mirar tus posiciones)", cmd_aportacion)
    opciones_reparto(p)
    p.add_argument("--con-posiciones", action="store_true",
                   help="tiene en cuenta tus posiciones (data/posiciones.csv) para corregir desviaciones con el dinero nuevo")
    p.add_argument("--detalle", action="store_true", help="muestra también beta, cargas, alpha y rentabilidad de cada activo")
    p.set_defaults(umbral_venta=None)
    p = nuevo("rebalanceo", "Reparto de la aportación y, si hace falta, ventas", cmd_rebalanceo)
    opciones_reparto(p)
    p.add_argument("--umbral-venta", type=_num("umbral-venta"), help="desviación (tanto por uno) a partir de la cual se vende (por defecto plan.yaml)")
    p.add_argument("--otras-ganancias", type=_num("otras-ganancias"), default=0.0,
                   help="otras ganancias del año en euros, para estimar el impuesto de las ventas")
    p = nuevo("fiscal", "Plusvalías latentes (FIFO) y fiscalidad de las ventas del rebalanceo", cmd_fiscal)
    opciones_reparto(p)
    p.add_argument("--umbral-venta", type=_num("umbral-venta"), help="desviación a partir de la cual se vende (por defecto plan.yaml)")
    p.add_argument("--otras-ganancias", type=_num("otras-ganancias"), default=0.0,
                   help="otras ganancias del año en euros, que se suman a la base del ahorro")
    p = nuevo("seguimiento", "Seguimiento de tus posiciones", cmd_seguimiento)
    opciones_cartera(p)
    p = nuevo("informe", "Informe HTML y Excel del plan", cmd_informe)
    opciones_cartera(p)
    p.add_argument("--con-posiciones", action="store_true", help="tiene en cuenta tus posiciones en el reparto y el seguimiento")
    p.add_argument("--importe", type=_num("importe"), help="importe en euros de la aportación (opcional)")
    p.add_argument("--salida", help="carpeta de salida (por defecto /home/user/informes/)")
    p.add_argument("--patrimonio", metavar="RUTA_XLSX",
                   help="además, copia tu hoja de patrimonio (Excel) y añade una hoja nueva con tus posiciones y el plan")
    opciones_simulacion(p)
    p = nuevo("importar-excel", "Importa tus posiciones desde tu hoja de patrimonio (Excel) a data/posiciones.csv",
              cmd_importar_excel)
    p.add_argument("ruta", help="ruta del Excel de patrimonio (solo se lee, nunca se modifica)")
    p.add_argument("--hoja", help="nombre de la hoja (por defecto, la de fecha más reciente)")
    p.add_argument("--salida", help="CSV de salida (por defecto data/posiciones.csv)")
    p = nuevo("exportar-patrimonio", "Añade a una COPIA de tu hoja de patrimonio una hoja nueva con tus posiciones y el plan",
              cmd_exportar_patrimonio)
    opciones_cartera(p)
    p.add_argument("--con-posiciones", action="store_true", help="el reparto de la aportación tiene en cuenta tus posiciones")
    p.add_argument("ruta", help="ruta del Excel de patrimonio original (no se modifica)")
    p.add_argument("--salida", help="Excel de salida (por defecto informes/<nombre>_AAAA-MM-DD.xlsx)")
    p.add_argument("--importe", type=_num("importe"), help="importe en euros de la aportación (opcional)")
    return ap


def main(argv=None) -> int:
    args = construir_parser().parse_args(argv)
    try:
        return args.func(args)
    except ErrorConfig as e:
        print(f"Error de configuración: {e}", file=sys.stderr)
        return 1
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
