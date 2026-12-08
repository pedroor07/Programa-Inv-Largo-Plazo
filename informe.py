"""Fase 8: informe HTML (plotly) y Excel (openpyxl) del plan.

El HTML es autocontenido (plotly incrustado, funciona sin internet). El Excel usa un mapeo de columnas
configurable en config/excel.yaml para poder adaptarlo a tu hoja de patrimonio sin tocar código.
"""
from __future__ import annotations

import html
import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd
import yaml

from .config import DIR_CONFIG, FACTORES

NOTA = "Simulación basada en datos históricos y previsiones de terceros; no es asesoramiento financiero."
AVISO_ROLL = ("Materias primas: los ETC de petróleo replican futuros y sufren coste de 'roll' (contango) a largo plazo; "
              "el oro físico (p. ej. un ETC respaldado por oro) no lo sufre.")
LIMITE_HTML = 5_000_000
CLAVES_FACTOR = FACTORES


@dataclass
class DatosInforme:
    plan_g: dict
    broker: object
    productos: dict                       # ticker -> Producto
    mc: object | None = None              # ResultadoMC
    texto_mc: str = ""                    # descripción de las hipótesis de aportación
    cartera: object | None = None
    seguimiento: pd.DataFrame | None = None
    latente: pd.DataFrame | None = None
    prop: object | None = None
    importe: float | None = None
    previsiones: dict = field(default_factory=dict)
    avisos_previsiones: list[str] = field(default_factory=list)
    extra_avisos: list[str] = field(default_factory=list)
    fecha: str = field(default_factory=lambda: date.today().isoformat())

    # ---- derivados
    @property
    def par(self) -> dict:
        return self.plan_g["parametros"]

    @property
    def pesos(self) -> dict[str, float]:
        return {t: w for t, w in sorted(self.plan_g["pesos"].items(), key=lambda x: -x[1])}

    @property
    def reparto(self) -> dict[str, float]:
        return self.prop.reparto if self.prop is not None else self.pesos

    def filas_plan(self) -> list[dict]:
        det = self.plan_g.get("detalle") or {}
        mu = self.plan_g.get("rendimiento_esperado") or {}
        filas = []
        for t, w in self.pesos.items():
            p = self.productos.get(t)
            d = det.get(t, {})
            f = {"activo": p.nombre if p else t, "ticker": t, "isin": (p.isin if p else "") or "", "tipo": p.tipo if p else "",
                 "bloque": p.bloque if p else "", "peso_objetivo": w, "aportacion_mes": self.reparto.get(t, 0.0),
                 "beta": d.get("beta"), "alpha": d.get("alpha"), "rend": d.get("rend", mu.get(t))}
            for fac in FACTORES:
                f[fac] = d.get(fac)
            if self.importe:
                f["euros"] = (self.prop.importes.get(t, 0.0) if self.prop is not None else w * self.importe)
            filas.append(f)
        return filas

    def exposiciones(self) -> list[dict]:
        m, par = self.plan_g["metricas"], self.par
        tolb, tolf = par["beta_tolerancia"], par["factores_tolerancia"]
        filas = [{"concepto": "Beta de mercado", "cartera": m["beta"], "objetivo": par["beta_objetivo"],
                  "tolerancia": tolb, "dentro": abs(m["beta"] - par["beta_objetivo"]) <= tolb + 1e-6, "pct": False}]
        for f in FACTORES:
            obj = par["factores_objetivo"].get(f)
            filas.append({"concepto": f"Factor {f}", "cartera": m["cargas"][f], "objetivo": obj,
                          "tolerancia": tolf if obj is not None else None,
                          "dentro": None if obj is None else abs(m["cargas"][f] - obj) <= tolf + 1e-6, "pct": False})
        filas.append({"concepto": "Cripto (máximo)", "cartera": m["cripto"], "objetivo": par["cripto_max"], "tolerancia": None,
                      "dentro": m["cripto"] <= par["cripto_max"] + 1e-6, "pct": True})
        filas.append({"concepto": "Materias primas (máximo)", "cartera": m["materias_primas"],
                      "objetivo": par["materias_primas_max"], "tolerancia": None,
                      "dentro": m["materias_primas"] <= par["materias_primas_max"] + 1e-6, "pct": True})
        return filas

    def avisos(self) -> list[str]:
        out = [AVISO_ROLL]
        out += [a for a in self.plan_g.get("avisos", []) if "roll" not in a]
        if not self.plan_g.get("detalle"):
            out.append("El plan guardado no incluye el detalle por activo (beta, cargas, alpha): vuelve a ejecutar 'plan'.")
        if self.cartera is not None:
            out += self.cartera.avisos
        if self.prop is not None:
            out += self.prop.avisos
        out += self.avisos_previsiones + self.extra_avisos
        vistos, res = set(), []
        for a in out:
            if a not in vistos:
                vistos.add(a)
                res.append(a)
        return res

    def filas_simulacion(self) -> list[dict]:
        if self.mc is None:
            return []
        aport = self.mc.aportado_mensual_medio
        return [{"anio": a, "p10": v[10], "p50": v[50], "p90": v[90],
                 "aportado": aport[min(int(round(a * 12)), len(aport)) - 1] if aport else None}
                for a, v in self.mc.percentiles_anuales.items()]


# ====================================================================== HTML
def _e(x) -> str:
    return html.escape(str(x))


def _pct(v, d=1) -> str:
    return "-" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v * 100:.{d}f} %"


def _num(v, d=2) -> str:
    return "-" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{d}f}"


def _eur(v, d=0) -> str:
    return "-" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:,.{d}f}".replace(",", ".") + " €"


def _tabla(cabeceras: list[str], filas: list[list], num_desde: int = 0) -> str:
    def cl(i):
        return ' class="n"' if i >= num_desde else ""
    th = "".join(f"<th{cl(i)}>{_e(c)}</th>" for i, c in enumerate(cabeceras))
    trs = ""
    for f in filas:
        trs += "<tr>" + "".join(f"<td{cl(i)}>{_e(x)}</td>" for i, x in enumerate(f)) + "</tr>"
    return f'<div class="tabla"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'


PALETA = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#7A7A7A", "#F0E442", "#332288",
          "#88CCEE", "#117733", "#AA4499", "#882255", "#44AA99", "#999933"]


def _figuras(d: DatosInforme) -> list[tuple[str, object]]:
    import plotly.graph_objects as go
    base = dict(font=dict(family="Segoe UI, Arial, sans-serif", size=13, color="#1f2933"), paper_bgcolor="white",
                plot_bgcolor="white", margin=dict(l=50, r=20, t=40, b=40))
    figs = []
    pesos = d.pesos
    nombres = [d.productos[t].nombre if t in d.productos else t for t in pesos]
    # reparto por activo (donut)
    f = go.Figure(go.Pie(labels=nombres, values=[v * 100 for v in pesos.values()], hole=0.5, sort=False,
                         marker=dict(colors=PALETA[: len(pesos)], line=dict(color="white", width=2)),
                         texttemplate="%{percent:.1%}", hovertemplate="%{label}: %{value:.1f} %<extra></extra>"))
    f.update_layout(title="Peso objetivo por activo", legend=dict(font=dict(size=11)), height=460, **base)
    figs.append(("donut", f))
    # por bloque y por tipo
    por_bloque, por_tipo = {}, {}
    for t, w in pesos.items():
        p = d.productos.get(t)
        por_bloque[p.bloque if p else "?"] = por_bloque.get(p.bloque if p else "?", 0) + w
        por_tipo[p.tipo if p else "?"] = por_tipo.get(p.tipo if p else "?", 0) + w
    f = go.Figure()
    f.add_bar(x=list(por_bloque), y=[v * 100 for v in por_bloque.values()], name="Por bloque", marker_color="#0072B2",
              text=[f"{v*100:.1f} %" for v in por_bloque.values()], textposition="outside")
    f.add_bar(x=list(por_tipo), y=[v * 100 for v in por_tipo.values()], name="Por tipo de activo", marker_color="#E69F00",
              text=[f"{v*100:.1f} %" for v in por_tipo.values()], textposition="outside")
    f.update_layout(title="Peso por bloque y por tipo", yaxis_title="% de la cartera", barmode="group", height=460, **base)
    figs.append(("bloques", f))
    # aportación del mes vs peso objetivo
    f = go.Figure()
    f.add_bar(x=nombres, y=[v * 100 for v in pesos.values()], name="Peso objetivo", marker_color="#0072B2")
    f.add_bar(x=nombres, y=[d.reparto.get(t, 0) * 100 for t in pesos], name="Aportación del mes", marker_color="#E69F00")
    f.update_layout(title="Peso objetivo y reparto de la aportación (%)", barmode="group", height=460,
                    yaxis_title="%", xaxis=dict(tickangle=-35), **{**base, "margin": dict(l=50, r=20, t=40, b=170)})
    figs.append(("aportacion", f))
    # exposiciones
    ex = d.exposiciones()
    for clave, titulo, items in (("beta", "Beta de la cartera frente al objetivo", [e for e in ex if e["concepto"].startswith("Beta")]),
                                 ("factores", "Cargas factoriales frente al objetivo (banda = tolerancia)",
                                  [e for e in ex if e["concepto"].startswith("Factor")])):
        f = go.Figure()
        x = [e["concepto"] for e in items]
        f.add_bar(x=x, y=[e["cartera"] for e in items], name="Cartera", marker_color="#0072B2",
                  text=[f"{e['cartera']:.2f}" for e in items], textposition="outside")
        con = [e for e in items if e["objetivo"] is not None]
        if con:
            f.add_scatter(x=[e["concepto"] for e in con], y=[e["objetivo"] for e in con], mode="markers", name="Objetivo ± tolerancia",
                          marker=dict(symbol="diamond", size=12, color="#D55E00", line=dict(color="white", width=1)),
                          error_y=dict(type="data", array=[e["tolerancia"] for e in con], color="#D55E00", thickness=2, width=8))
        f.update_layout(title=titulo, height=300 if clave == "beta" else 380, yaxis_title="carga", bargap=0.5 if clave == "beta" else 0.2, **base)
        figs.append((clave, f))
    # Monte Carlo
    if d.mc is not None and d.mc.percentiles_mensuales:
        m = d.mc
        meses = list(m.percentiles_mensuales)
        x = [mm / 12 for mm in meses]
        f = go.Figure()
        f.add_scatter(x=x, y=[m.percentiles_mensuales[k][90] for k in meses], mode="lines", name="Optimista (p90)",
                      line=dict(color="#009E73", width=1))
        f.add_scatter(x=x, y=[m.percentiles_mensuales[k][10] for k in meses], mode="lines", name="Pesimista (p10)",
                      line=dict(color="#D55E00", width=1), fill="tonexty", fillcolor="rgba(0,114,178,0.12)")
        f.add_scatter(x=x, y=[m.percentiles_mensuales[k][50] for k in meses], mode="lines", name="Mediana (p50)",
                      line=dict(color="#0072B2", width=3))
        f.add_scatter(x=x, y=m.aportado_mensual_medio, mode="lines", name="Aportado acumulado (medio, con capital inicial)",
                      line=dict(color="#555555", width=2, dash="dash"))
        f.update_layout(title="Patrimonio simulado (€, antes de impuestos)", xaxis_title="años", yaxis_title="€",
                        yaxis_tickformat=",.0f", height=520, hovermode="x unified",
                        legend=dict(orientation="h", y=-0.18), **base)
        figs.append(("montecarlo", f))
    return figs


CSS = """
body{font-family:'Segoe UI',Arial,sans-serif;color:#1f2933;background:#f4f6f8;margin:0;line-height:1.5}
main{max-width:1100px;margin:0 auto;padding:16px 20px 40px}
h1{font-size:1.8em;margin:.4em 0 .1em} h2{font-size:1.3em;margin-top:1.8em;border-bottom:2px solid #0072B2;padding-bottom:4px}
section{background:white;border-radius:8px;padding:4px 20px 16px;margin:16px 0;box-shadow:0 1px 3px rgba(0,0,0,.08)}
.nota{background:#fff4d6;border-left:5px solid #b07a00;padding:10px 14px;margin:12px 0;border-radius:4px;font-weight:600}
.tabla{overflow-x:auto} table{border-collapse:collapse;width:100%;font-size:.92em}
th,td{padding:6px 9px;border-bottom:1px solid #dde3e8;text-align:left;white-space:nowrap}
th{background:#e8eef3} td.n,th.n{text-align:right} tbody tr:nth-child(even){background:#f8fafb}
.ok{color:#00704a;font-weight:600}.mal{color:#b3361b;font-weight:600}
ul.avisos li{margin:6px 0} .peq{color:#52606d;font-size:.9em}
.cuadricula{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.dato{background:#f0f4f7;border-radius:6px;padding:8px 12px}.dato b{display:block;font-size:1.25em}
"""


def generar_html(d: DatosInforme, js: str = "inline") -> str:
    """HTML completo. js='inline' incrusta plotly (sin internet); js='cdn' lo carga de internet."""
    par, m = d.par, d.plan_g["metricas"]
    figs = _figuras(d)
    div = {}
    for k, f in figs:
        div[k] = f.to_html(full_html=False, include_plotlyjs=False, config={"displayModeBar": False, "responsive": True})
    if js == "inline":
        from plotly.offline import get_plotlyjs
        script = f"<script>{get_plotlyjs()}</script>"
    else:
        script = '<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>'
    fo = ", ".join(f"{k} {v:.2f}" for k, v in par["factores_objetivo"].items()) or "ninguno"
    datos = [("Perfil", f"{par['perfil']} ({par['nombre']})"), ("Broker", d.broker.nombre),
             ("Beta objetivo", f"{par['beta_objetivo']:.2f} ± {par['beta_tolerancia']:.2f}"),
             ("Factores objetivo", f"{fo} (± {par['factores_tolerancia']:.2f})"),
             (("Volatilidad máxima", f"{_pct(par['vol_max'])} / año") if par.get("modo") == "max-rentabilidad" and par.get("vol_max")
              else ("Aversión al riesgo", f"{par['aversion_riesgo']}")), ("Cripto máx.", _pct(par["cripto_max"], 0)),
             ("Materias primas máx.", _pct(par["materias_primas_max"], 0)), ("Máx. por activo", _pct(par["max_posicion"], 0)),
             ("Nº de activos", f"{m['n_activos']} (máx. {par['max_activos']})"),
             ("Rendimiento esperado", f"{_pct(m['rendimiento'])} / año"), ("Volatilidad esperada", f"{_pct(m['volatilidad'])} / año"),
             ("Plan generado", d.plan_g["fecha"][:10])]
    p = [f"<h1>Plan de inversión a largo plazo</h1><p class=\"peq\">Informe del {_e(d.fecha)}</p>",
         f"<div class=\"nota\">{_e(NOTA)}</div>",
         "<section><h2>Parámetros del plan</h2><div class=\"cuadricula\">"
         + "".join(f"<div class=\"dato\">{_e(k)}<b>{_e(v)}</b></div>" for k, v in datos) + "</div></section>"]

    con_pos = d.prop is not None      # solo si se pidió tener en cuenta las posiciones el reparto puede diferir del peso objetivo
    cab = ["Activo", "ISIN", "Tipo", "% de tu aportación mensual"]
    if d.importe:
        cab.append("€ este mes")
    filas = []
    for f in sorted(d.filas_plan(), key=lambda f: -f["aportacion_mes"]):
        fila = [f["activo"], f["isin"] or "-", f["tipo"], _pct(f["aportacion_mes"]).replace(" %", "")]
        if d.importe:
            fila.append(_eur(f["euros"]))
        filas.append(fila)
    texto = ("Este reparto tiene en cuenta tus posiciones actuales: corrige desviaciones con el dinero nuevo." if con_pos else
             "Tus posiciones actuales no se tienen en cuenta: este reparto es para el dinero nuevo de cada mes "
             "(es igual al peso objetivo de cada activo en la cartera).")
    p.append("<section><h2>% de tu aportación mensual</h2>"
             f"<p class=\"peq\">{_e(texto)}</p>" + _tabla(cab, filas, 3) + "</section>")

    cab = ["Activo", "Peso objetivo %", "Beta"] + FACTORES + ["Alpha %", "Rend. esp. %"]
    filas = []
    for f in d.filas_plan():
        filas.append([f["activo"], _pct(f["peso_objetivo"]).replace(" %", ""), _num(f["beta"])] + [_num(f[x]) for x in FACTORES]
                     + [_pct(f["alpha"]).replace(" %", ""), _pct(f["rend"]).replace(" %", "")])
    p.append("<section><h2>Detalle por activo, pesos y bloques</h2>" + _tabla(cab, filas, 1)
             + div["donut"] + div["bloques"] + div["aportacion"] + "</section>")

    ex = d.exposiciones()
    for clave, titulo, items in (("beta", "Beta de la cartera frente al objetivo", [e for e in ex if e["concepto"].startswith("Beta")]),
                                 ("factores", "Cargas factoriales frente al objetivo (banda = tolerancia)",
                                  [e for e in ex if e["concepto"].startswith("Factor")])):
        f = go.Figure()
        x = [e["concepto"] for e in items]
        f.add_bar(x=x, y=[e["cartera"] for e in items], name="Cartera", marker_color="#0072B2",
                  text=[f"{e['cartera']:.2f}" for e in items], textposition="outside")
        con = [e for e in items if e["objetivo"] is not None]
        if con:
            f.add_scatter(x=[e["concepto"] for e in con], y=[e["objetivo"] for e in con], mode="markers", name="Objetivo ± tolerancia",
                          marker=dict(symbol="diamond", size=12, color="#D55E00", line=dict(color="white", width=1)),
                          error_y=dict(type="data", array=[e["tolerancia"] for e in con], color="#D55E00", thickness=2, width=8))
        f.update_layout(title=titulo, height=300 if clave == "beta" else 380, yaxis_title="carga", bargap=0.5 if clave == "beta" else 0.2, **base)
        figs.append((clave, f))
    # Monte Carlo
    if d.mc is not None and d.mc.percentiles_mensuales:
        m = d.mc
        meses = list(m.percentiles_mensuales)
        x = [mm / 12 for mm in meses]
        f = go.Figure()
        f.add_scatter(x=x, y=[m.percentiles_mensuales[k][90] for k in meses], mode="lines", name="Optimista (p90)",
                      line=dict(color="#009E73", width=1))
        f.add_scatter(x=x, y=[m.percentiles_mensuales[k][10] for k in meses], mode="lines", name="Pesimista (p10)",
                      line=dict(color="#D55E00", width=1), fill="tonexty", fillcolor="rgba(0,114,178,0.12)")
        f.add_scatter(x=x, y=[m.percentiles_mensuales[k][50] for k in meses], mode="lines", name="Mediana (p50)",
                      line=dict(color="#0072B2", width=3))
        f.add_scatter(x=x, y=m.aportado_mensual_medio, mode="lines", name="Aportado acumulado (medio, con capital inicial)",
                      line=dict(color="#555555", width=2, dash="dash"))
        f.update_layout(title="Patrimonio simulado (€, antes de impuestos)", xaxis_title="años", yaxis_title="€",
                        yaxis_tickformat=",.0f", height=520, hovermode="x unified",
                        legend=dict(orientation="h", y=-0.18), **base)
        figs.append(("montecarlo", f))
    return figs


CSS = """
body{font-family:'Segoe UI',Arial,sans-serif;color:#1f2933;background:#f4f6f8;margin:0;line-height:1.5}
main{max-width:1100px;margin:0 auto;padding:16px 20px 40px}
h1{font-size:1.8em;margin:.4em 0 .1em} h2{font-size:1.3em;margin-top:1.8em;border-bottom:2px solid #0072B2;padding-bottom:4px}
section{background:white;border-radius:8px;padding:4px 20px 16px;margin:16px 0;box-shadow:0 1px 3px rgba(0,0,0,.08)}
.nota{background:#fff4d6;border-left:5px solid #b07a00;padding:10px 14px;margin:12px 0;border-radius:4px;font-weight:600}
.tabla{overflow-x:auto} table{border-collapse:collapse;width:100%;font-size:.92em}
th,td{padding:6px 9px;border-bottom:1px solid #dde3e8;text-align:left;white-space:nowrap}
th{background:#e8eef3} td.n,th.n{text-align:right} tbody tr:nth-child(even){background:#f8fafb}
.ok{color:#00704a;font-weight:600}.mal{color:#b3361b;font-weight:600}
ul.avisos li{margin:6px 0} .peq{color:#52606d;font-size:.9em}
.cuadricula{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.dato{background:#f0f4f7;border-radius:6px;padding:8px 12px}.dato b{display:block;font-size:1.25em}
"""


def generar_html(d: DatosInforme, js: str = "inline") -> str:
    """HTML completo. js='inline' incrusta plotly (sin internet); js='cdn' lo carga de internet."""
    par, m = d.par, d.plan_g["metricas"]
    figs = _figuras(d)
    div = {}
    for k, f in figs:
        div[k] = f.to_html(full_html=False, include_plotlyjs=False, config={"displayModeBar": False, "responsive": True})
    if js == "inline":
        from plotly.offline import get_plotlyjs
        script = f"<script>{get_plotlyjs()}</script>"
    else:
        script = '<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>'
    fo = ", ".join(f"{k} {v:.2f}" for k, v in par["factores_objetivo"].items()) or "ninguno"
    datos = [("Perfil", f"{par['perfil']} ({par['nombre']})"), ("Broker", d.broker.nombre),
             ("Beta objetivo", f"{par['beta_objetivo']:.2f} ± {par['beta_tolerancia']:.2f}"),
             ("Factores objetivo", f"{fo} (± {par['factores_tolerancia']:.2f})"),
             (("Volatilidad máxima", f"{_pct(par['vol_max'])} / año") if par.get("modo") == "max-rentabilidad" and par.get("vol_max")
              else ("Aversión al riesgo", f"{par['aversion_riesgo']}")), ("Cripto máx.", _pct(par["cripto_max"], 0)),
             ("Materias primas máx.", _pct(par["materias_primas_max"], 0)), ("Máx. por activo", _pct(par["max_posicion"], 0)),
             ("Nº de activos", f"{m['n_activos']} (máx. {par['max_activos']})"),
             ("Rendimiento esperado", f"{_pct(m['rendimiento'])} / año"), ("Volatilidad esperada", f"{_pct(m['volatilidad'])} / año"),
             ("Plan generado", d.plan_g["fecha"][:10])]
    p = [f"<h1>Plan de inversión a largo plazo</h1><p class=\"peq\">Informe del {_e(d.fecha)}</p>",
         f"<div class=\"nota\">{_e(NOTA)}</div>",
         "<section><h2>Parámetros del plan</h2><div class=\"cuadricula\">"
         + "".join(f"<div class=\"dato\">{_e(k)}<b>{_e(v)}</b></div>" for k, v in datos) + "</div></section>"]

    cab = ["Activo", "ISIN", "Tipo", "Peso %", "Aportación mes %", "Beta"] + FACTORES + ["Alpha %", "Rend. esp. %"]
    if d.importe:
        cab.append("€ este mes")
    filas = []
    for f in d.filas_plan():
        fila = [f["activo"], f["isin"] or "-", f["tipo"], _pct(f["peso_objetivo"]).replace(" %", ""),
                _pct(f["aportacion_mes"]).replace(" %", ""), _num(f["beta"])] + [_num(f[x]) for x in FACTORES] + \
               [_pct(f["alpha"]).replace(" %", ""), _pct(f["rend"]).replace(" %", "")]
        if d.importe:
            fila.append(_eur(f["euros"]))
        filas.append(fila)
    p.append("<section><h2>Pesos objetivo y reparto de la aportación</h2>"
             "<p class=\"peq\">El peso objetivo es el % de cada activo en la cartera total. La aportación del mes puede diferir "
             "del peso objetivo porque se usa para corregir desviaciones (sin vender).</p>"
             + _tabla(cab, filas, 3) + div["donut"] + div["bloques"] + div["aportacion"] + "</section>")

    ex = d.exposiciones()
    filas = []
    for e in ex:
        fmt = (lambda v: _pct(v)) if e["pct"] else (lambda v: _num(v))
        estado = "-" if e["dentro"] is None else ("dentro" if e["dentro"] else "FUERA")
        filas.append([e["concepto"], fmt(e["cartera"]), "-" if e["objetivo"] is None else fmt(e["objetivo"]),
                      "-" if e["tolerancia"] is None else f"± {e['tolerancia']:.2f}", estado])
    p.append("<section><h2>Exposiciones de la cartera</h2>" + _tabla(["Concepto", "Cartera", "Objetivo / máximo", "Tolerancia", "Estado"], filas, 1)
             + div["beta"] + div["factores"] + "</section>")

    s = "<section><h2>Simulación Monte Carlo</h2>"
    if d.mc is not None:
        mc = d.mc
        s += f"<p>{_e(d.texto_mc)}</p>"
        s += _tabla(["Año", "Pesimista (p10)", "Mediana (p50)", "Optimista (p90)", "Aportado (medio, con capital inicial)"],
                    [[r["anio"], _eur(r["p10"]), _eur(r["p50"]), _eur(r["p90"]), _eur(r["aportado"])] for r in d.filas_simulacion()], 1)
        s += ("<p>" + (f"Probabilidad de alcanzar {_eur(mc.objetivo)}: {_pct(mc.prob_objetivo)}. " if mc.prob_objetivo is not None
                       else "No se calcula la probabilidad de alcanzar el objetivo porque objetivo_eur está vacío en plan.yaml. ")
              + f"Caída máxima esperada (pico a valle): mediana {_pct(mc.drawdown_mediana)}, percentil 90 {_pct(mc.drawdown_p90)}.</p>")
        s += div["montecarlo"] + "<p class=\"peq\">Las rentabilidades normales infravaloran las caídas extremas, sobre todo en cripto.</p>"
    else:
        s += "<p>No hay datos para simular (el plan guardado no incluye rendimientos y covarianzas).</p>"
    p.append(s + "</section>")

    if d.seguimiento is not None and len(d.seguimiento):
        sg = d.seguimiento.sort_values("valor", ascending=False)
        filas = [[r["nombre"], f"{r['participaciones']:.4g}", _eur(r["coste"]), _eur(r["valor"]), _eur(r["plusvalia"]),
                  _pct(r["peso"]), _pct(r["objetivo"]), f"{r['desviacion'] * 100:+.1f} pp"] for _, r in sg.iterrows()]
        sec = ("<section><h2>Seguimiento de tus posiciones</h2>"
               f"<p class=\"peq\">Valorado al último cierre mensual de la caché ({_e(d.cartera.fecha_precio)}); no son precios en directo.</p>"
               + _tabla(["Activo", "Particip.", "Coste", "Valor", "Plusvalía latente", "Peso", "Objetivo", "Desviación"], filas, 1))
        sec += f"<p>Valor total: <b>{_eur(d.cartera.total)}</b>.</p></section>"
        p.append(sec)
    elif d.cartera is not None:
        p.append("<section><h2>Seguimiento de tus posiciones</h2><p>No hay posiciones: el reparto de la aportación es igual al peso objetivo.</p></section>")

    s = "<section><h2>Fuentes de las previsiones</h2>"
    if d.previsiones:
        filas = [[clase, _pct(v.get("rentabilidad_anual")), v.get("fuente", ""), v.get("fecha_publicacion", ""), v.get("horizonte", "")]
                 for clase, v in d.previsiones.items()]
        s += _tabla(["Clase de activo", "Rentabilidad anual", "Fuente", "Publicada", "Horizonte"], filas, 5)
        s += "<p class=\"peq\">Para acciones individuales y cripto no hay previsiones fiables: solo se usa el modelo factorial.</p>"
    else:
        s += ("<p><b>No hay ninguna previsión válida (con cifra, fuente y confirmada): todas las cifras se basan en el histórico.</b></p>"
              "<p class=\"peq\">Rellena y confirma las previsiones en config/previsiones.yaml (una vez al año).</p>")
    p.append(s + "</section>")

    p.append("<section><h2>Avisos</h2><ul class=\"avisos\">" + "".join(f"<li>{_e(a)}</li>" for a in d.avisos()) + "</ul></section>")
    p.append(f"<div class=\"nota\">{_e(NOTA)}</div>")
    return (f"<!DOCTYPE html><html lang=\"es\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>Plan de inversión {_e(d.fecha)}</title><style>{CSS}</style>{script}</head><body><main>" + "\n".join(p) + "</main></body></html>")


# ====================================================================== Excel
FMT_PCT, FMT_EUR, FMT_NUM = "0.0%", '#,##0.00 "€"', "0.00"
DEFECTO = {
    "plan": ("Plan", {"activo": "Activo", "ticker": "Ticker", "isin": "ISIN", "tipo": "Tipo", "bloque": "Bloque",
                      "peso_objetivo": "Peso objetivo", "aportacion_mes": "% de tu aportación mensual", "euros": "Importe del mes (€)"}),
    "exposiciones": ("Exposiciones", {"concepto": "Concepto", "cartera": "Cartera", "objetivo": "Objetivo",
                                      "tolerancia": "Tolerancia", "dentro": "Dentro de la banda"}),
    "simulacion": ("Simulación", {"anio": "Año", "p10": "Pesimista (p10)", "p50": "Mediana (p50)", "p90": "Optimista (p90)",
                                  "aportado": "Aportado acumulado (medio, con capital inicial)"}),
    "posiciones": ("Posiciones", {"ticker": "Ticker", "nombre": "Nombre", "fecha_compra": "Fecha de compra",
                                  "participaciones": "Participaciones", "precio_medio": "Precio medio de compra", "coste": "Coste",
                                  "precio": "Precio actual", "valor": "Valor actual", "plusvalia": "Plusvalía latente"}),
    "avisos": ("Avisos", {"aviso": "Aviso"}),
}
FORMATOS = {"peso_objetivo": FMT_PCT, "aportacion_mes": FMT_PCT, "euros": FMT_EUR, "p10": FMT_EUR, "p50": FMT_EUR, "p90": FMT_EUR,
            "aportado": FMT_EUR, "precio_medio": FMT_EUR, "coste": FMT_EUR, "precio": FMT_EUR, "valor": FMT_EUR, "plusvalia": FMT_EUR,
            "participaciones": "0.0000", "cartera": FMT_NUM, "objetivo": FMT_NUM, "tolerancia": FMT_NUM, "anio": "0"}


def cargar_mapeo_excel(ruta: Path | str | None = None) -> dict:
    """Mapeo {hoja: (nombre_hoja, {clave: nombre_columna})}: valores por defecto + lo que diga config/excel.yaml."""
    mapeo = {k: (n, dict(c)) for k, (n, c) in DEFECTO.items()}
    ruta = Path(ruta) if ruta else DIR_CONFIG / "excel.yaml"
    if ruta.exists():
        crudo = (yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}).get("hojas") or {}
        for k, cfg in crudo.items():
            if k in mapeo and isinstance(cfg, dict):
                nombre = cfg.get("nombre_hoja") or mapeo[k][0]
                cols = cfg.get("columnas")
                mapeo[k] = (str(nombre)[:31], {c: n for c, n in cols.items() if n} if isinstance(cols, dict) else mapeo[k][1])
    return mapeo


def _limpio(v):
    if isinstance(v, float) and math.isnan(v):
        return None
    if hasattr(v, "item"):
        return v.item()
    return v


def _hoja(wb, mapeo, clave: str, filas: list[dict], fmt_fila: dict | None = None):
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    nombre, cols = mapeo[clave]
    ws = wb.create_sheet(nombre)
    usadas = [c for c in cols if any(c in f for f in filas)] or list(cols)
    ws.append([cols[c] for c in usadas])
    for celda in ws[1]:
        celda.font = Font(bold=True)
        celda.alignment = Alignment(wrap_text=True, vertical="center")
    for f in filas:
        ws.append([_limpio(f.get(c)) for c in usadas])
        for j, c in enumerate(usadas, 1):
            fmt = (f.get("_fmt") or {}).get(c) or FORMATOS.get(c)
            if fmt and isinstance(ws.cell(ws.max_row, j).value, (int, float)):
                ws.cell(ws.max_row, j).number_format = fmt
    for j, c in enumerate(usadas, 1):
        largo = max([len(str(cols[c]))] + [len(f"{ws.cell(r, j).value:,.2f}" if isinstance(ws.cell(r, j).value, float)
                                               else str(ws.cell(r, j).value or "")) for r in range(2, ws.max_row + 1)])
        ws.column_dimensions[get_column_letter(j)].width = min(max(10, largo + 3), 60)
    ws.freeze_panes = "A2"
    return ws


def generar_excel(d: DatosInforme, ruta: Path | str, mapeo: dict | None = None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment
    mapeo = mapeo or cargar_mapeo_excel()
    wb = Workbook()
    wb.remove(wb.active)
    _hoja(wb, mapeo, "plan", d.filas_plan())
    ex = [{**e, "dentro": "-" if e["dentro"] is None else ("Sí" if e["dentro"] else "No"),
           "_fmt": {"cartera": FMT_PCT, "objetivo": FMT_PCT} if e["pct"] else None} for e in d.exposiciones()]
    _hoja(wb, mapeo, "exposiciones", ex)
    if d.mc is not None:
        _hoja(wb, mapeo, "simulacion", d.filas_simulacion())
    if d.latente is not None and len(d.latente):
        _hoja(wb, mapeo, "posiciones", d.latente.to_dict("records"))
    ws = _hoja(wb, mapeo, "avisos", [{"aviso": NOTA}] + [{"aviso": a} for a in d.avisos()])
    ancho = 120
    ws.column_dimensions["A"].width = ancho
    for fila in ws.iter_rows(min_row=2):
        fila[0].alignment = Alignment(wrap_text=True, vertical="top")
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    wb.save(ruta)
    return ruta


def generar(d: DatosInforme, carpeta: Path | str) -> tuple[Path, Path, list[str]]:
    """Escribe informe_AAAA-MM-DD.html y plan_AAAA-MM-DD.xlsx. Devuelve (html, xlsx, avisos del proceso)."""
    carpeta = Path(carpeta)
    carpeta.mkdir(parents=True, exist_ok=True)
    av = []
    texto = generar_html(d, "inline")
    if len(texto.encode("utf-8")) > LIMITE_HTML:
        texto = generar_html(d, "cdn")
        av.append("El HTML con plotly incrustado superaba 5 MB: se ha usado plotly desde internet (CDN); "
                  "los gráficos necesitan conexión para verse.")
    ruta_html = carpeta / f"informe_{d.fecha}.html"
    ruta_html.write_text(texto, encoding="utf-8")
    ruta_xlsx = generar_excel(d, carpeta / f"plan_{d.fecha}.xlsx")
    return ruta_html, ruta_xlsx, av
