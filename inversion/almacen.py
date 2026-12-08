"""Guardar tus datos en Supabase (para la versión web).

En la web no se pueden usar ficheros (Streamlit Cloud los borra al reiniciar), así que tus objetivos,
el plan y tus posiciones se guardan en una tabla de Supabase llamada `datos_usuario`:
una fila por usuario y por tipo de dato ("objetivos", "plan", "posiciones"), con el contenido en JSON.

La tabla se crea con el script sql/supabase_esquema.sql. Supabase solo deja a cada usuario leer y
escribir sus propias filas (Row Level Security), así que la clave pública no da acceso a tus datos.
"""
from __future__ import annotations

import io
from datetime import datetime, timezone

import pandas as pd

TABLA = "datos_usuario"
CLAVES = ("objetivos", "plan", "posiciones")
COLUMNAS_POSICIONES = ["broker", "ISIN", "nombre", "participaciones", "precio_medio", "fecha_compra"]


class Almacen:
    """Lee y escribe los datos de un usuario. `cliente` es un cliente de supabase con la sesión iniciada."""

    def __init__(self, cliente, user_id: str):
        self.cliente = cliente
        self.user_id = user_id

    def leer(self, clave: str):
        if clave not in CLAVES:
            raise ValueError(f"Clave desconocida: {clave}")
        r = (self.cliente.table(TABLA).select("contenido")
             .eq("user_id", self.user_id).eq("clave", clave).execute())
        return r.data[0]["contenido"] if r.data else None

    def guardar(self, clave: str, contenido) -> None:
        if clave not in CLAVES:
            raise ValueError(f"Clave desconocida: {clave}")
        fila = {"user_id": self.user_id, "clave": clave, "contenido": contenido,
                "actualizado": datetime.now(timezone.utc).isoformat()}
        self.cliente.table(TABLA).upsert(fila, on_conflict="user_id,clave").execute()


# ---------------------------------------------------------------- posiciones <-> tabla
def posiciones_a_df(filas: list[dict] | None) -> pd.DataFrame:
    """Lista de filas guardada en Supabase -> tabla con las columnas de posiciones.csv."""
    df = pd.DataFrame(filas or [], columns=COLUMNAS_POSICIONES)
    return df.astype({c: "string" for c in COLUMNAS_POSICIONES}).fillna("")


def df_a_posiciones(df: pd.DataFrame) -> list[dict]:
    """Tabla editada en la web -> lista de filas (como texto, igual que en el CSV). Quita filas vacías."""
    df = df.reindex(columns=COLUMNAS_POSICIONES).fillna("").astype(str)
    df = df.apply(lambda c: c.str.strip())
    df = df[(df != "").any(axis=1)]
    return df.to_dict(orient="records")


def posiciones_a_csv(filas: list[dict] | None) -> str:
    """Texto CSV con el mismo formato que data/posiciones.csv (para reutilizar cartera.cargar_cartera)."""
    buf = io.StringIO()
    posiciones_a_df(filas).to_csv(buf, index=False)
    return buf.getvalue()


def csv_a_posiciones(texto: str) -> list[dict]:
    """CSV subido por el usuario (mismo formato que posiciones.csv) -> lista de filas."""
    df = pd.read_csv(io.StringIO(texto), dtype=str, keep_default_na=False)
    faltan = [c for c in COLUMNAS_POSICIONES if c not in df.columns]
    if faltan:
        raise ValueError("Al CSV le faltan columnas: " + ", ".join(faltan))
    return df_a_posiciones(df)
