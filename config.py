"""Carga y validación de la configuración (brokers, perfiles y plan).

Todo lo que el usuario puede cambiar vive en la carpeta config/ en ficheros YAML.
Este módulo los lee, comprueba que tienen sentido y devuelve avisos legibles.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parent.parent
DIR_CONFIG = RAIZ / "config"
DIR_BROKERS = DIR_CONFIG / "brokers"

TIPOS = {"etf", "accion", "materia_prima", "cripto"}
BLOQUES = {"nucleo", "satelite", "especulativo"}
FACTORES = ["SMB", "HML", "RMW", "CMA", "WML"]
CRIPTO_MAX_ABSOLUTO = 0.15  # requisito del usuario: nunca más de un 15 % en cripto


class ErrorConfig(ValueError):
    """Error en un fichero de configuración, con mensaje en español."""


@dataclass
class Producto:
    nombre: str
    ticker: str
    tipo: str
    bloque: str
    clase: str
    isin: str = ""
    ter: float | None = None
    acumulacion: bool = True
    plan_ahorro: bool = False
    futuros: bool = False
    confirmado: bool = False
    candidato: bool = True      # False = se reconoce y se sigue, pero el optimizador no le da peso


@dataclass
class Broker:
    id: str
    nombre: str
    divisa: str
    productos: list[Producto]
    avisos: list[str] = field(default_factory=list)

    def por_ticker(self) -> dict[str, Producto]:
        return {p.ticker: p for p in self.productos}

    def candidatos(self) -> list[Producto]:
        return [p for p in self.productos if p.candidato]


def _leer_yaml(ruta: Path) -> dict:
    if not ruta.exists():
        raise ErrorConfig(f"No encuentro el fichero {ruta}")
    with open(ruta, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# ---------------------------------------------------------------- ISIN
def isin_valido(isin: str) -> bool:
    """Comprueba formato y dígito de control de un ISIN (algoritmo de Luhn).

    Sirve para detectar erratas al copiar un ISIN; no garantiza que el producto exista.
    """
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin or ""):
        return False
    digitos = "".join(str(int(c, 36)) for c in isin)
    total = 0
    for i, d in enumerate(reversed(digitos)):
        n = int(d)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


# ---------------------------------------------------------------- Brokers
def listar_brokers() -> list[str]:
    return sorted(p.stem for p in DIR_BROKERS.glob("*.yaml"))


def cargar_broker(nombre: str, directorio: Path = DIR_BROKERS) -> Broker:
    ruta = directorio / f"{nombre}.yaml"
    if not ruta.exists():
        disponibles = ", ".join(sorted(p.stem for p in directorio.glob("*.yaml"))) or "ninguno"
        raise ErrorConfig(f"No existe el broker '{nombre}'. Brokers configurados: {disponibles}")
    datos = _leer_yaml(ruta)
    info = datos.get("broker", {})
    errores: list[str] = []
    avisos: list[str] = []
    productos: list[Producto] = []
    vistos: set[str] = set()

    for i, p in enumerate(datos.get("productos") or [], start=1):
        etiqueta = p.get("nombre") or f"producto nº {i}"
        for campo in ("nombre", "ticker", "tipo", "bloque", "clase"):
            if not p.get(campo):
                errores.append(f"{etiqueta}: falta el campo '{campo}'")
        if p.get("tipo") and p["tipo"] not in TIPOS:
            errores.append(f"{etiqueta}: tipo '{p['tipo']}' no válido (usa {sorted(TIPOS)})")
        if p.get("bloque") and p["bloque"] not in BLOQUES:
            errores.append(f"{etiqueta}: bloque '{p['bloque']}' no válido (usa {sorted(BLOQUES)})")
        ticker = p.get("ticker")
        if ticker in vistos:
            errores.append(f"{etiqueta}: el ticker {ticker} está repetido")
        vistos.add(ticker)

        isin = (p.get("isin") or "").strip().upper()
        if p.get("tipo") != "cripto":
            if not isin:
                avisos.append(f"{etiqueta} ({ticker}): falta el ISIN; cópialo desde la app del broker")
            elif not isin_valido(isin):
                errores.append(f"{etiqueta}: el ISIN {isin} no es válido (¿errata?)")
        if not p.get("confirmado", False):
            avisos.append(f"{etiqueta} ({ticker}): sin confirmar en la app del broker")
        if p.get("clase") == "apalancado" and (p.get("confirmado") or p.get("candidato", True)):
            avisos.append(
                f"{etiqueta}: ETF apalancado con reajuste diario; sufre 'volatility decay' y no es apto para "
                "mantener a largo plazo; su histórico exagera la rentabilidad"
            )
        if p.get("tipo") == "materia_prima" and p.get("futuros"):
            avisos.append(
                f"{etiqueta}: replica futuros; sufre coste de 'roll' (contango) a largo plazo"
            )
        if not errores or all(not e.startswith(etiqueta) for e in errores):
            productos.append(
                Producto(
                    nombre=p["nombre"], ticker=ticker, tipo=p["tipo"], bloque=p["bloque"],
                    clase=p["clase"], isin=isin, ter=p.get("ter"),
                    acumulacion=bool(p.get("acumulacion", True)),
                    plan_ahorro=bool(p.get("plan_ahorro", False)),
                    futuros=bool(p.get("futuros", False)),
                    confirmado=bool(p.get("confirmado", False)),
                    candidato=bool(p.get("candidato", True)),
                )
            )

    if errores:
        raise ErrorConfig(f"Errores en {ruta.name}:\n  - " + "\n  - ".join(errores))
    if not productos:
        raise ErrorConfig(f"{ruta.name} no tiene productos")
    return Broker(
        id=info.get("id", nombre), nombre=info.get("nombre", nombre),
        divisa=info.get("divisa", "EUR"), productos=productos, avisos=avisos,
    )


# ---------------------------------------------------------------- Perfiles
def cargar_perfiles(ruta: Path = DIR_CONFIG / "perfiles.yaml") -> dict[int, dict]:
    perfiles = {int(k): v for k, v in (_leer_yaml(ruta).get("perfiles") or {}).items()}
    errores = []
    if sorted(perfiles) != [1, 2, 3, 4, 5]:
        errores.append("deben existir exactamente los perfiles 1, 2, 3, 4 y 5")
    for n, p in perfiles.items():
        for campo in ("aversion_riesgo", "beta_objetivo", "cripto_max", "max_posicion", "bloques"):
            if campo not in p:
                errores.append(f"perfil {n}: falta '{campo}'")
        if p.get("cripto_max", 0) > CRIPTO_MAX_ABSOLUTO:
            errores.append(f"perfil {n}: cripto_max {p['cripto_max']:.0%} supera el límite del 15 %")
        for b, lim in (p.get("bloques") or {}).items():
            if b not in BLOQUES:
                errores.append(f"perfil {n}: bloque desconocido '{b}'")
            elif lim["min"] > lim["max"]:
                errores.append(f"perfil {n}: en el bloque {b} el mínimo supera al máximo")
        mins = sum(l["min"] for l in (p.get("bloques") or {}).values())
        if mins > 1:
            errores.append(f"perfil {n}: los mínimos de los bloques suman más del 100 %")
    if errores:
        raise ErrorConfig("Errores en perfiles.yaml:\n  - " + "\n  - ".join(errores))
    return perfiles


# ---------------------------------------------------------------- Plan
def cargar_plan(ruta: Path = DIR_CONFIG / "plan.yaml") -> dict:
    plan = _leer_yaml(ruta)
    lim = plan.setdefault("limites", {})
    if lim.get("cripto_max_absoluto", CRIPTO_MAX_ABSOLUTO) > CRIPTO_MAX_ABSOLUTO:
        raise ErrorConfig("plan.yaml: cripto_max_absoluto no puede superar 0.15")
    lim.setdefault("cripto_max_absoluto", CRIPTO_MAX_ABSOLUTO)
    if lim.setdefault("max_activos", 15) > 15:
        raise ErrorConfig("plan.yaml: max_activos no puede superar 15")
    region = plan.get("factores", {}).get("region", "Developed")
    if region not in ("Developed", "Europe"):
        raise ErrorConfig("plan.yaml: factores.region debe ser 'Developed' o 'Europe'")
    alpha = plan.setdefault("alpha", {}) or {}
    plan["alpha"] = alpha
    alpha.setdefault("k_shrink", 4)
    alpha.setdefault("k_shrink_acciones", 16)
    lim.setdefault("max_accion_individual", 0.05)
    return plan


RUTA_OBJETIVOS = DIR_CONFIG / "mis_objetivos.yaml"
CLAVES_OBJETIVOS = ("perfil", "beta", "vol_max", "factores", "cripto_max", "max_posicion", "max_activos",
                    "broker", "horizonte_anios", "objetivo_eur")


def _numero(obj: dict, clave: str, minimo: float, maximo: float, abierto_inf: bool = False) -> None:
    v = obj.get(clave)
    if v is None:
        return
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ErrorConfig(f"mis_objetivos.yaml: '{clave}' debe ser un número (has puesto {v!r})")
    if v > maximo or v < minimo or (abierto_inf and v <= minimo):
        raise ErrorConfig(f"mis_objetivos.yaml: '{clave}' debe estar entre {minimo} y {maximo} (has puesto {v})")


def validar_objetivos(obj: dict) -> dict:
    """Comprueba que los objetivos guardados tienen sentido (rangos y límites duros)."""
    desconocidas = [k for k in obj if k not in CLAVES_OBJETIVOS]
    if desconocidas:
        raise ErrorConfig("mis_objetivos.yaml: claves desconocidas: " + ", ".join(map(str, desconocidas)))
    if obj.get("perfil") is not None and obj["perfil"] not in (1, 2, 3, 4, 5):
        raise ErrorConfig(f"mis_objetivos.yaml: el perfil debe ser 1-5 (has puesto {obj['perfil']!r})")
    _numero(obj, "beta", 0, 2)
    _numero(obj, "vol_max", 0, 1.5, abierto_inf=True)
    _numero(obj, "cripto_max", 0, CRIPTO_MAX_ABSOLUTO)
    _numero(obj, "max_posicion", 0, 1, abierto_inf=True)
    _numero(obj, "max_activos", 1, 15)
    _numero(obj, "horizonte_anios", 0, 100, abierto_inf=True)
    _numero(obj, "objetivo_eur", 0, 1e12, abierto_inf=True)
    fac = obj.get("factores")
    if fac is not None:
        if not isinstance(fac, dict):
            raise ErrorConfig("mis_objetivos.yaml: 'factores' debe ser una lista de factor: valor")
        for f, v in fac.items():
            if f not in FACTORES:
                raise ErrorConfig(f"mis_objetivos.yaml: factor desconocido '{f}' (usa {FACTORES})")
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not -3 <= v <= 3):
                raise ErrorConfig(f"mis_objetivos.yaml: la carga de {f} debe ser un número entre -3 y 3 o null")
    return obj


def cargar_objetivos(ruta: Path | str | None = None) -> dict:
    """Lee config/mis_objetivos.yaml. Si no existe devuelve {} (todo funciona como antes)."""
    ruta = Path(ruta) if ruta is not None else RUTA_OBJETIVOS
    if not ruta.exists():
        return {}
    return validar_objetivos(_leer_yaml(ruta))


def texto_objetivos(obj: dict) -> str:
    """Texto del fichero mis_objetivos.yaml (con comentarios en español) para los objetivos dados."""
    def v(x):
        return "null" if x is None else (f"{x:g}" if isinstance(x, (int, float)) else str(x))
    fac = obj.get("factores") or {}

    def l(clave, comentario):
        return f"{clave}: {v(obj.get(clave))}".ljust(26) + "# " + comentario
    lineas = [
        "# Mis objetivos de inversión. Lo crea y lo actualiza el asistente: python main.py objetivos",
        "# También puedes editarlo a mano. Prioridad: opciones de la línea de comandos > este fichero > plan.yaml > perfil.",
        "# Porcentajes en tanto por uno (0.15 = 15 %). null = sin valor / libre.",
        "",
        l("broker", "broker (fichero de config/brokers/)"),
        l("perfil", "riesgo de 1 (conservador) a 5 (muy agresivo)"),
        l("beta", "1 = se mueve como el mercado mundial; menos de 1 = más defensiva"),
        l("vol_max", "volatilidad anual máxima que aceptas (0.15 = 15 %)"),
        "",
        "# Exposición a factores (carga objetivo). null = libre, el programa no impone nada.",
        "#   SMB empresas pequeñas, HML empresas baratas (valor), RMW empresas rentables,",
        "#   CMA empresas que invierten poco, WML momentum (lo que ha subido últimamente).",
        "factores:",
    ] + [f"  {f}: {v(fac.get(f))}" for f in FACTORES] + [
        "",
        l("cripto_max", "máximo en cripto (nunca más de 0.15)"),
        l("max_posicion", "máximo en un solo activo"),
        l("max_activos", "número máximo de activos (tope 15)"),
        l("horizonte_anios", "años de inversión (para la simulación)"),
        l("objetivo_eur", "patrimonio que quieres alcanzar (opcional, null = ninguno)"),
        "",
    ]
    return "\n".join(lineas)


def guardar_objetivos(obj: dict, ruta: Path | str | None = None) -> Path:
    validar_objetivos(obj)
    ruta = Path(ruta) if ruta is not None else RUTA_OBJETIVOS
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(texto_objetivos(obj), encoding="utf-8")
    return ruta


def plan_efectivo(plan: dict, obj: dict | None) -> dict:
    """plan.yaml con las claves generales (broker, perfil, horizonte, objetivo) sobrescritas por mis_objetivos.yaml."""
    plan = copy.deepcopy(plan)
    for clave, destino in (("broker", "broker_por_defecto"), ("perfil", "perfil_por_defecto"),
                           ("horizonte_anios", "horizonte_anios"), ("objetivo_eur", "objetivo_eur")):
        if (obj or {}).get(clave) is not None:
            plan[destino] = obj[clave]
    return plan


def cargar_plan_efectivo() -> dict:
    return plan_efectivo(cargar_plan(), cargar_objetivos())


def parametros(perfil: int, plan: dict, perfiles: dict[int, dict], objetivos: dict | None = None, **cambios) -> dict:
    """Combina perfil + plan + mis_objetivos + opciones del usuario en un único diccionario de parámetros.

    Prioridad: opción del usuario (CLI) > mis_objetivos.yaml > plan.yaml > perfil.
    Los límites duros (cripto <= 15 %, <= 15 activos) siempre se respetan.
    """
    if perfil not in perfiles:
        raise ErrorConfig(f"El perfil debe ser 1-5 (has puesto {perfil})")
    obj = validar_objetivos(dict(objetivos)) if objetivos else {}
    cambios = dict(cambios)
    if obj:
        plan = copy.deepcopy(plan)
        for clave in ("beta", "vol_max", "cripto_max", "max_posicion", "max_activos"):
            if cambios.get(clave) is None and obj.get(clave) is not None:
                cambios[clave] = obj[clave]
        for f, v in (obj.get("factores") or {}).items():
            plan.setdefault("factores", {}).setdefault("objetivos", {})
            plan["factores"]["objetivos"] = dict(plan["factores"].get("objetivos") or {})
            plan["factores"]["objetivos"][f] = v          # null = libre, también frente a plan.yaml
    p = copy.deepcopy(perfiles[perfil])
    p["perfil"] = perfil
    p["beta_objetivo"] = (
        cambios.get("beta") if cambios.get("beta") is not None
        else plan.get("beta", {}).get("objetivo") or p["beta_objetivo"]
    )
    p["beta_tolerancia"] = plan.get("beta", {}).get("tolerancia", 0.05)
    objetivos = dict(plan.get("factores", {}).get("objetivos") or {})
    for f in FACTORES:
        if cambios.get(f.lower()) is not None:
            objetivos[f] = cambios[f.lower()]
    p["factores_objetivo"] = {f: v for f, v in objetivos.items() if v is not None}
    p["factores_tolerancia"] = plan.get("factores", {}).get("tolerancia", 0.05)
    modo = cambios.get("modo") or "max-rentabilidad"
    if modo not in ("max-rentabilidad", "media-varianza"):
        raise ErrorConfig(f"El modo debe ser 'max-rentabilidad' o 'media-varianza' (has puesto '{modo}')")
    p["modo"] = modo
    for clave in ("aversion_riesgo", "cripto_max", "max_posicion", "vol_max"):
        if cambios.get(clave) is not None:
            p[clave] = cambios[clave]
    if modo == "max-rentabilidad":
        if p.get("vol_max") is None:
            raise ErrorConfig("Falta la volatilidad máxima: añade 'vol_max' al perfil o usa --vol-max 15%")
        if not 0 < p["vol_max"] <= 1.5:
            raise ErrorConfig(f"La volatilidad máxima debe estar entre 0 y 150 % (has puesto {p['vol_max']})")
    tope = plan["limites"]["cripto_max_absoluto"]
    if p["cripto_max"] > tope:
        raise ErrorConfig(f"El máximo en cripto ({p['cripto_max']:.0%}) no puede superar {tope:.0%}")
    p["max_accion_individual"] = float(plan.get("limites", {}).get("max_accion_individual", 0.05))
    p["max_activos"] = min(cambios.get("max_activos") or 15, plan["limites"]["max_activos"])
    return p
