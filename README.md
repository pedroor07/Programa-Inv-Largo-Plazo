# Plan de inversión a largo plazo (multi-broker)

## Qué es

Herramienta de **análisis personal** para ayudarte a pensar una estrategia de inversión a largo plazo (5 años o más) con ETFs, acciones, materias primas y criptomonedas.

- **No ejecuta órdenes** en ningún broker.
- **No es asesoramiento financiero.** Es una ayuda para analizar; las decisiones son tuyas.

## Instalación

Necesitas Python 3.11 o superior (probado con 3.13). Desde la carpeta del proyecto, en una terminal:

```
python -m venv .venv
```

Activar el entorno virtual:

- Linux / Mac: `source .venv/bin/activate`
- Windows: `.venv\Scripts\activate`

Instalar las librerías:

```
pip install -r requirements.txt
```

## Empieza aquí

1. Una sola vez (y cada vez que quieras cambiar tus objetivos): `python main.py objetivos`. Es un asistente que te hace preguntas
   sencillas (broker, riesgo, beta, volatilidad máxima, factores, límites, horizonte). Pulsa Enter para dejar el valor que sale entre
   corchetes. Antes de pedirte la volatilidad te enseña la mínima posible y cuánta rentabilidad esperada ganas al aceptar más riesgo.
2. Al terminar calcula tu plan y, si dices que sí, guarda tus objetivos en `config/mis_objetivos.yaml` (se puede editar a mano).
3. Cada mes: `python main.py aportacion`. Te dice **qué porcentaje** de lo que inviertas ese mes va a cada activo. Con `--importe 800`
   añade también los euros.
4. Tus posiciones actuales **no se tienen en cuenta**: las ajustas tú. Si algún día quieres que se usen para corregir desviaciones,
   añade `--con-posiciones`.
5. `--detalle` muestra además beta, cargas de factores, alpha y rentabilidad esperada de cada activo.

## Uso previsto

```
python main.py objetivos                       # asistente: elige y guarda tus objetivos
python main.py plan --perfil 4 --beta 1.1 --vol-max 15%
python main.py plan --perfil 4 --beta 1.1 --vol-max 15% --hml 0.2 --smb 0.1   # con factores
python main.py simulacion [--aportacion-media 800] [--anios 5]
python main.py seguimiento [--posiciones ruta.csv]
python main.py aportacion --broker trade_republic [--importe 800]
python main.py rebalanceo [--importe 800] [--otras-ganancias 0]
python main.py fiscal [--posiciones ruta.csv] [--otras-ganancias 0]
python main.py informe [--importe 800] [--aportacion-media 800] [--salida carpeta]
python main.py productos
python main.py datos
python main.py factores
```

## Qué hace cada orden

- `plan`: elige tu **beta** (`--beta`) y la **volatilidad máxima** que aceptas (`--vol-max 15%`; si no la pones, usa la de tu perfil, ver `vol_max` en `config/perfiles.yaml`) y devuelve la cartera de **máxima rentabilidad esperada** dentro de esos límites, respetando todas las restricciones (cripto ≤ 15 %, ≤ 15 activos, máximos por activo y bloque, factores...). Si no hay solución, explica qué falla (por ejemplo, la volatilidad mínima posible con esa beta).
  - `--frontera` añade una tabla con la máxima rentabilidad para distintas volatilidades máximas, para que veas cuánta rentabilidad ganas al aceptar más riesgo.
  - `--modo media-varianza` usa el método anterior (equilibra rentabilidad y riesgo según `--aversion`); por defecto es `--modo max-rentabilidad`.
  - Genera el plan (pesos objetivo) y lo guarda en `data/plan_actual.json`. Las demás órdenes parten de ese plan.
- `simulacion`: simulación Monte Carlo del patrimonio (percentiles 10/50/90, probabilidad de llegar al objetivo, caída máxima).
- `seguimiento`: compara tus posiciones actuales con el plan (peso actual, objetivo, desviación, plusvalía).
- `aportacion`: reparto (%) de tu aportación mensual = peso objetivo de cada activo (ignora `data/posiciones.csv`; con `--con-posiciones` los usa para corregir desviaciones, sin vender).
- `objetivos` (alias `asistente`): asistente interactivo que guarda `config/mis_objetivos.yaml` y el plan.
- `rebalanceo`: como `aportacion`, pero propone vender lo que se desvía más del umbral; muestra la ganancia FIFO de cada venta.
- `fiscal`: plusvalía latente de cada lote y simulación FIFO de las ventas del rebalanceo. El impuesto solo se estima si
  `config/fiscal.yaml` está relleno con fuente oficial y `confirmado: true`; si no, avisa y sigue.
- `informe`: crea en `/home/user/informes/` un HTML (`informe_AAAA-MM-DD.html`, funciona sin internet) y un Excel
  (`plan_AAAA-MM-DD.xlsx`). Los nombres de hojas y columnas del Excel se cambian en `config/excel.yaml`, sin tocar código.

Lo que devuelve el plan son **porcentajes**: el peso objetivo de cada activo y el reparto de la aportación de este mes. Si indicas `--importe`, también se muestra en euros.

## Ficheros de configuración (`config/`)

Se editan con un editor de texto sencillo. No hace falta saber programar.

| Fichero | Para qué sirve |
|---|---|
| `config/brokers/trade_republic.yaml` | Productos disponibles en el broker (ISIN, nombre, tipo, etc.). |
| `config/perfiles.yaml` | Perfiles de riesgo del 1 (conservador) al 5 (muy agresivo). |
| `config/mis_objetivos.yaml` | Tus objetivos (los escribe el asistente `objetivos`). Prioridad: opciones de la línea de comandos > este fichero > `plan.yaml` > perfil. Si no existe, todo funciona igual. |
| `config/plan.yaml` | Horizonte, objetivo, broker por defecto, beta y factores. |
| `config/previsiones.yaml` | Previsiones a largo plazo por clase de activo. Cada cifra debe tener fuente y estar confirmada por ti. |
| `config/excel.yaml` | Nombres de hojas y columnas del Excel (para adaptarlo a tu hoja de patrimonio). |
| `config/fiscal.yaml` | Tramos de la base del ahorro (España). Actualizar cada año con fuente oficial. |

## Añadir un broker nuevo

1. Copia `config/brokers/trade_republic.yaml` en la misma carpeta con el nombre del nuevo broker, por ejemplo `config/brokers/mi_broker.yaml`.
2. Cambia los productos por los que tenga ese broker (ISIN, nombre, etc.).
3. Usa `--broker mi_broker` al ejecutar.

No hace falta tocar el código.

## Posiciones actuales: `data/posiciones.csv`

Es una tabla con tus inversiones actuales. Sirve solo para seguimiento, rebalanceo e información fiscal; no hace falta para generar el plan inicial.

Columnas: `broker,ISIN,nombre,participaciones,precio_medio,fecha_compra`

- Se rellena a mano, copiando los datos de tus extractos.
- Las fechas en formato `AAAA-MM-DD`, decimales con punto (por ejemplo `12.50`).
- `data/posiciones_ejemplo.csv` muestra el formato con filas ficticias.

## Nota

Simulación basada en datos históricos y previsiones de terceros; no es asesoramiento financiero.

## Versión web (Streamlit + Supabase)

`streamlit_app.py` es la versión web: pide iniciar sesión y guarda tus objetivos, el plan y tus
posiciones en Supabase (tabla creada con `sql/supabase_esquema.sql`). Tiene cuatro pestañas:
objetivos y plan, aportación del mes, mis posiciones (con seguimiento) y simulación.
Las claves de Supabase van en los *Secrets* de Streamlit (ver `.streamlit/secrets.toml.ejemplo`), nunca en GitHub.
El rebalanceo con ventas, la fiscalidad, el informe HTML y el Excel siguen disponibles en la terminal (`main.py`).

Probarla en tu ordenador: `streamlit run streamlit_app.py`
