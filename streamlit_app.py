"""Versión web del plan de inversión (Streamlit + Supabase).

Para probarla en tu ordenador:   streamlit run streamlit_app.py
Necesita las claves de Supabase en .streamlit/secrets.toml (en tu ordenador) o en "Secrets" (en Streamlit Cloud):

    [supabase]
    url = "https://xxxx.supabase.co"
    key = "tu clave pública (anon / publishable)"
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from inversion import almacen, config, web
from inversion.config import ErrorConfig
from inversion.optimizador import InfactibleError

st.set_page_config(page_title="Plan de inversión", page_icon="📈", layout="wide")


# ---------------------------------------------------------------- Supabase e inicio de sesión
def _cliente():
    from supabase import create_client
    if "cliente" not in st.session_state:
        try:
            s = st.secrets["supabase"]
            st.session_state.cliente = create_client(s["url"], s["key"])
        except (KeyError, FileNotFoundError):
            st.error("Faltan las claves de Supabase. Añádelas en Settings → Secrets de Streamlit "
                     "(o en .streamlit/secrets.toml si lo pruebas en tu ordenador).")
            st.stop()
    return st.session_state.cliente


def _login() -> None:
    st.title("📈 Plan de inversión a largo plazo")
    with st.form("form_login"):
        email = st.text_input("Email")
        clave = st.text_input("Contraseña", type="password")
        entrar = st.form_submit_button("Entrar")
    if entrar:
        try:
            r = _cliente().auth.sign_in_with_password({"email": email.strip(), "password": clave})
        except Exception:
            st.error("Email o contraseña incorrectos.")
            return
        st.session_state.usuario = {"id": r.user.id, "email": r.user.email}
        st.rerun()


def _almacen() -> almacen.Almacen:
    return almacen.Almacen(_cliente(), st.session_state.usuario["id"])


def _leer(clave):
    k = f"datos_{clave}"
    if k not in st.session_state:
        st.session_state[k] = _almacen().leer(clave)
    return st.session_state[k]


def _guardar(clave, valor):
    _almacen().guardar(clave, valor)
    st.session_state[f"datos_{clave}"] = valor


@st.cache_resource(ttl=12 * 3600, show_spinner=False)
def _mercado(nombre_broker: str):
    return web.preparar_mercado(nombre_broker)


def _pie():
    st.caption(web.NOTA)


# ---------------------------------------------------------------- pestañas
def pestana_objetivos():
    guardados = _leer("objetivos") or {}
    perfiles = config.cargar_perfiles()
    brokers = config.listar_brokers()
    base = web.objetivos_por_defecto(guardados.get("perfil") or 3)
    o = {**base, **{k: v for k, v in guardados.items() if v is not None}}
    fac = {**base["factores"], **(guardados.get("factores") or {})}

    st.subheader("Tus objetivos")
    with st.form("form_objetivos"):
        c1, c2, c3 = st.columns(3)
        broker = c1.selectbox("Broker", brokers, index=brokers.index(o["broker"]) if o["broker"] in brokers else 0)
        perfil = c2.selectbox("Perfil de riesgo", [1, 2, 3, 4, 5], index=o["perfil"] - 1,
                              format_func=lambda p: f"{p} · {perfiles[p]['nombre']}")
        beta = c3.number_input("Beta objetivo (1 = como el mercado)", 0.0, 2.0, float(o["beta"]), 0.05)
        vol = c1.number_input("Volatilidad máxima (% al año)", 1.0, 150.0, float(o["vol_max"]) * 100, 0.5)
        cripto = c2.number_input("Máximo en cripto (%)", 0.0, 15.0, float(o["cripto_max"]) * 100, 1.0)
        max_pos = c3.number_input("Máximo en un solo activo (%)", 1.0, 100.0, float(o["max_posicion"]) * 100, 1.0)
        max_act = c1.number_input("Número máximo de activos", 1, 15, int(o["max_activos"]))
        horizonte = c2.number_input("Años de inversión", 1, 60, int(o["horizonte_anios"]))
        objetivo = c3.number_input("Patrimonio objetivo (€, 0 = ninguno)", 0, 100_000_000, int(o["objetivo_eur"] or 0), 1000)

        st.markdown("**Exposición a factores** (déjalo en *libre* si no quieres imponer nada)")
        nombres = {"SMB": "SMB · empresas pequeñas", "HML": "HML · empresas baratas (valor)",
                   "RMW": "RMW · empresas rentables", "CMA": "CMA · invierten poco", "WML": "WML · momentum"}
        cols = st.columns(5)
        nuevos_fac = {}
        for col, f in zip(cols, config.FACTORES):
            libre = col.checkbox(f"{f} libre", value=fac.get(f) is None, key=f"libre_{f}")
            v = col.number_input(nombres[f], -3.0, 3.0, float(fac.get(f) or 0.0), 0.05, key=f"fac_{f}")
            nuevos_fac[f] = None if libre else round(v, 4)
        calcular = st.form_submit_button("Calcular plan", type="primary")

    if calcular:
        nuevos = {"broker": broker, "perfil": perfil, "beta": round(beta, 4), "vol_max": round(vol / 100, 4),
                  "factores": nuevos_fac, "cripto_max": round(cripto / 100, 4),
                  "max_posicion": round(max_pos / 100, 4), "max_activos": int(max_act),
                  "horizonte_anios": int(horizonte), "objetivo_eur": float(objetivo) or None}
        try:
            with st.spinner("Descargando datos de mercado y calculando (la primera vez tarda 1-2 minutos)..."):
                plan_g = web.calcular_plan(nuevos, _mercado(broker))
        except (InfactibleError, ErrorConfig) as e:
            st.error(f"No se ha podido generar el plan:\n\n{e}")
            return
        st.session_state.propuesta = (nuevos, plan_g)

    if "propuesta" in st.session_state:
        nuevos, plan_g = st.session_state.propuesta
        st.subheader("Plan propuesto")
        _mostrar_plan(plan_g)
        if st.button("Guardar estos objetivos y este plan", type="primary"):
            _guardar("objetivos", nuevos)
            _guardar("plan", plan_g)
            del st.session_state.propuesta
            st.success("Guardado. Ya lo tienes en las pestañas «Aportación del mes» y «Simulación».")
    _pie()


def _mostrar_plan(plan_g, importe=None, detalle=False):
    st.dataframe(web.tabla_aportacion(plan_g, importe, detalle), width="stretch")
    cols = st.columns(5)
    for i, (k, v) in enumerate(web.totales(plan_g)):
        cols[i % 5].metric(k, v)
    avisos = plan_g.get("avisos") or []
    if avisos:
        with st.expander(f"Avisos ({len(avisos)})"):
            for a in avisos:
                st.markdown(f"- {a}")


def _plan_o_aviso():
    plan_g = _leer("plan")
    if not plan_g:
        st.info("Todavía no tienes un plan guardado. Ve a la pestaña «Objetivos y plan».")
    return plan_g


def pestana_aportacion():
    plan_g = _plan_o_aviso()
    if not plan_g:
        return
    par = plan_g["parametros"]
    st.subheader("Reparto de tu aportación mensual")
    st.caption(f"Plan del {plan_g['fecha'][:10]}, perfil {par['perfil']} ({par['nombre']}). "
               "Este reparto es para el dinero nuevo de cada mes; no tiene en cuenta tus posiciones.")
    c1, c2 = st.columns([1, 3])
    importe = c1.number_input("¿Cuánto inviertes este mes? (€)", 0.0, 1_000_000.0, 0.0, 50.0)
    detalle = c2.toggle("Ver detalle (beta, factores, alpha)")
    _mostrar_plan(plan_g, importe or None, detalle)
    _pie()


def pestana_posiciones():
    plan_g = _plan_o_aviso()
    st.subheader("Mis posiciones")
    st.caption("Una fila por compra (lote). Las fechas en formato AAAA-MM-DD y los decimales con punto. "
               "Puedes añadir filas abajo de la tabla o subir tu posiciones.csv.")
    subido = st.file_uploader("Subir posiciones.csv", type="csv")
    if subido is not None and st.button("Usar este fichero"):
        try:
            _guardar("posiciones", almacen.csv_a_posiciones(subido.getvalue().decode("utf-8-sig")))
            st.success("Posiciones cargadas y guardadas.")
        except ValueError as e:
            st.error(str(e))
    df = almacen.posiciones_a_df(_leer("posiciones"))
    editado = st.data_editor(df, num_rows="dynamic", width="stretch", key="editor_pos")
    if st.button("Guardar posiciones", type="primary"):
        _guardar("posiciones", almacen.df_a_posiciones(editado))
        st.success("Posiciones guardadas.")
    if plan_g:
        st.subheader("Seguimiento frente al plan")
        try:
            with st.spinner("Cargando precios..."):
                _mercado(plan_g["broker"])          # asegura que la caché de precios existe
                tabla, c = web.tabla_seguimiento(plan_g, _leer("posiciones"))
        except ValueError as e:
            st.error(str(e))
            return
        if tabla is None:
            st.info("No hay posiciones todavía.")
        else:
            st.caption(f"Precios: último cierre mensual ({c.fecha_precio}); no son precios en directo.")
            st.dataframe(tabla, width="stretch")
            coste, valor = tabla["coste €"].sum(), tabla["valor €"].sum()
            k1, k2, k3 = st.columns(3)
            k1.metric("Coste", f"{coste:,.0f} €".replace(",", "."))
            k2.metric("Valor", f"{valor:,.0f} €".replace(",", "."))
            k3.metric("Plusvalía latente", f"{valor - coste:+,.0f} €".replace(",", "."))
        if c.avisos:
            with st.expander(f"Avisos ({len(c.avisos)})"):
                for a in c.avisos:
                    st.markdown(f"- {a}")
    _pie()


def pestana_simulacion():
    plan_g = _plan_o_aviso()
    if not plan_g:
        return
    obj = _leer("objetivos") or {}
    st.subheader("Simulación Monte Carlo")
    c1, c2, c3, c4 = st.columns(4)
    capital = c1.number_input("Capital inicial (€)", 0.0, 100_000_000.0, 0.0, 500.0)
    aport = c2.number_input("Aportación media al mes (€)", 0.0, 1_000_000.0, 300.0, 50.0)
    anios = c3.number_input("Años", 1, 60, int(obj.get("horizonte_anios") or 5))
    objetivo = c4.number_input("Objetivo (€, 0 = ninguno)", 0.0, 100_000_000.0, float(obj.get("objetivo_eur") or 0), 1000.0)
    if st.button("Simular", type="primary"):
        r = web.simular(plan_g, capital, aport, anios, objetivo or None)
        t = web.tabla_simulacion(r)
        st.line_chart(t)
        st.dataframe(t, width="stretch")
        f = r.percentiles_final
        k1, k2, k3 = st.columns(3)
        k1.metric("Pesimista (p10)", f"{f[10]:,.0f} €".replace(",", "."))
        k2.metric("Mediana", f"{f[50]:,.0f} €".replace(",", "."))
        k3.metric("Optimista (p90)", f"{f[90]:,.0f} €".replace(",", "."))
        st.write(f"Total aportado de media: {r.total_aportado_medio:,.0f} € más el capital inicial. "
                 f"Caída máxima esperada: mediana {r.drawdown_mediana*100:.1f} %, "
                 f"en el peor 10 % de casos {r.drawdown_p90*100:.1f} %.".replace(",", "."))
        if r.prob_objetivo is not None:
            st.write(f"Probabilidad de alcanzar {r.objetivo:,.0f} €: **{r.prob_objetivo*100:.1f} %**".replace(",", "."))
    _pie()


def _entrar_automatico() -> bool:
    """Si en Secrets hay email y password, entra sola sin pedir nada (la app debe ser privada en Streamlit)."""
    s = st.secrets.get("supabase", {})
    if not (s.get("email") and s.get("password")):
        return False
    try:
        r = _cliente().auth.sign_in_with_password({"email": s["email"], "password": s["password"]})
    except Exception:
        st.error("No se ha podido entrar con el email y la contraseña de Secrets. Revísalos en Settings → Secrets.")
        st.stop()
    st.session_state.usuario = {"id": r.user.id, "email": r.user.email}
    st.session_state.automatico = True
    return True


# ---------------------------------------------------------------- página
if "usuario" not in st.session_state and not _entrar_automatico():
    _login()
    st.stop()

with st.sidebar:
    st.write(f"Sesión: {st.session_state.usuario['email']}")
    if not st.session_state.get("automatico") and st.button("Cerrar sesión"):
        try:
            _cliente().auth.sign_out()
        finally:
            st.session_state.clear()
            st.rerun()

st.title("📈 Plan de inversión a largo plazo")
t1, t2, t3, t4 = st.tabs(["Objetivos y plan", "Aportación del mes", "Mis posiciones", "Simulación"])
with t1:
    pestana_objetivos()
with t2:
    pestana_aportacion()
with t3:
    pestana_posiciones()
with t4:
    pestana_simulacion()
