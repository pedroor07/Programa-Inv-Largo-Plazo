# Proyecto: Plan de inversión a largo plazo multi-broker

## Objetivo
Programa en Python que genera y sigue una estrategia de inversión a largo plazo (horizonte 5+ años)
con ETFs, acciones, materias primas (oro, petróleo…) y criptomonedas, según:
- el riesgo que el usuario quiere asumir (perfil 1-5),
- una beta objetivo de la cartera,
- unas exposiciones objetivo a factores (HML, SMB y otros),
- los alphas de los activos,
- rentabilidades históricas Y previsiones de fuentes fiables.

Es una herramienta de análisis personal: NO ejecuta órdenes ni da asesoramiento financiero.

## Requisitos del usuario (obligatorios)
1. **Broker seleccionable.** Broker actual: Trade Republic. El usuario elige el broker al ejecutar
   (`--broker trade_republic`) y el plan solo usa productos disponibles en ese broker.
   Añadir un broker nuevo = añadir un fichero en `config/brokers/`, sin tocar código.
2. **Estrategia según riesgo.** Perfiles 1 (conservador) a 5 (muy agresivo) en `config/perfiles.yaml`.
   Cada perfil define valores por defecto (aversión al riesgo, beta objetivo, límites por bloque);
   el usuario puede sobrescribir cualquiera.
3. **Salida en porcentajes, no en euros.** La aportación varía cada mes, así que el resultado principal es:
   - el **peso objetivo** de cada activo en la cartera total (%), y
   - el **reparto de la aportación de este mes** (%), que puede diferir del peso objetivo porque
     se usa para corregir desviaciones (rebalanceo con aportaciones).
   Si el usuario introduce un importe (`--importe 800`), se muestra además en euros.
4. **Cripto máximo 15 %** del total invertido (límite duro, configurable a la baja por perfil).
5. **Máximo 15 activos** en la cartera (restricción de cardinalidad).
6. **Materias primas permitidas** (oro, plata, petróleo…) vía ETC/ETP. Tipo de activo propio: `materia_prima`.
   Advertir en el informe que los ETC de petróleo replican futuros y sufren coste de *roll* (contango);
   el oro físico (p. ej. ETC respaldado por oro) no lo sufre.
7. **Beta objetivo seleccionable** (`--beta 1.0`), con tolerancia configurable (p. ej. ±0,05).
8. **Exposición a factores seleccionable**: SMB (tamaño), HML (valor) y factores adicionales
   configurables (RMW rentabilidad, CMA inversión, WML momentum). El usuario fija la carga objetivo
   de cada factor (p. ej. HML = 0,2) con tolerancia.
9. **Alphas**: estimar el alpha de cada activo y usarlo en el rendimiento esperado (ver Metodología).
10. **No solo pasado**: combinar rentabilidades históricas con previsiones a largo plazo de fuentes fiables.

## Restricciones de broker
- Trade Republic no tiene API oficial: el programa NO se conecta al broker ni ejecuta órdenes.
- No usar librerías no oficiales que pidan credenciales. Nunca guardar contraseñas ni PIN.
- Posiciones actuales: `data/posiciones.csv` (columnas: broker, ISIN, nombre, participaciones,
  precio_medio, fecha_compra), rellenado a mano o convertido desde los extractos del broker.
  Solo necesario para seguimiento, rebalanceo y fiscalidad (no para generar el plan inicial).
- El rebalanceo prioriza ajustar el reparto de las aportaciones / planes de ahorro antes que vender,
  para no generar plusvalías tributables. Solo propone ventas si la desviación supera un umbral.

## Configuración
- `config/brokers/trade_republic.yaml`: productos disponibles. Por producto: ISIN, nombre,
  ticker de Yahoo (bolsa europea, en EUR), tipo (etf / accion / materia_prima / cripto),
  bloque (nucleo / satelite / especulativo), TER, acumulación sí/no, disponible en plan de ahorro sí/no.
  El usuario confirma la disponibilidad en la app; no inventar ISINs.
- `config/perfiles.yaml`: perfiles 1-5.
- `config/plan.yaml`: horizonte, objetivo, broker por defecto, beta y factores objetivo, límites.
- `config/previsiones.yaml`: previsiones a largo plazo por clase de activo, cada una con fuente,
  fecha de publicación y horizonte (ver Metodología).
- `config/fiscal.yaml`: tramos de la base del ahorro (España), actualizables cada año.

## Metodología
1. **Datos**: precios mensuales (yfinance) de 5-10 años; factores de Fama-French (Kenneth French
   Data Library, series "Developed" o "Europe", mensuales) y tipo libre de riesgo. Caché en `data/`.
   Convertir todo a EUR.
2. **Betas, cargas factoriales y alpha**: regresión de los excesos de rentabilidad de cada activo
   sobre los factores (mercado + SMB + HML + los seleccionados). El intercepto es el alpha.
   Guardar alpha, su estadístico t y el R². Beta de mercado frente a MSCI World en EUR.
   Para cripto y materias primas la regresión explica poco: marcar R² bajo y no fiarse de su alpha.
3. **Alphas con prudencia**: los alphas históricos son poco fiables. Reducirlos hacia cero
   (shrinkage) en función de su significación estadística; alpha con t < 2 se reduce mucho.
4. **Rendimiento esperado** = combinación ponderada (peso configurable, por defecto 50/50) de:
   - histórico ajustado (prima de mercado × beta + primas factoriales × cargas + alpha reducido), y
   - previsiones a largo plazo de fuentes fiables: Capital Market Assumptions publicadas por
     gestoras e instituciones (p. ej. Vanguard, J.P. Morgan Long-Term Capital Market Assumptions,
     BlackRock, Research Affiliates, AQR). Se aplican por clase de activo
     (renta variable EE. UU./Europa/emergentes, bonos, oro, materias primas).
   Implementación tipo Black-Litterman: el histórico es el punto de partida y las previsiones
   son "vistas" con su nivel de confianza.
   Para acciones individuales y cripto no hay previsiones fiables: usar solo el modelo factorial,
   con más incertidumbre. No inventar previsiones: si falta la fuente, avisar.
   Las previsiones se actualizan una vez al año; Claude Code puede ayudar a buscarlas en la web,
   pero el usuario confirma cada cifra antes de guardarla.
5. **Optimización** (cvxpy): maximizar rendimiento esperado − aversión × varianza, sujeto a:
   pesos ≥ 0 y suman 100 %; cripto ≤ 15 %; máximo por posición; límites por bloque del perfil;
   beta de cartera = objetivo ± tolerancia; cargas factoriales = objetivo ± tolerancia;
   máximo 15 activos. Para la cardinalidad: resolver sin ella, quedarse con los 15 de mayor peso
   y volver a resolver (o un solver de enteros si está disponible). Si las restricciones son
   incompatibles (p. ej. beta muy baja con mucha cripto), explicar cuál falla en lugar de fallar en silencio.
   Matriz de covarianzas con shrinkage (Ledoit-Wolf).
6. **Simulación Monte Carlo** a 5 años (horizonte configurable) con aportación mensual variable:
   percentiles 10/50/90, probabilidad de alcanzar el objetivo y caída máxima esperada.
7. **Rebalanceo**: pesos actuales vs objetivo → reparto (%) de la próxima aportación.
8. **Fiscalidad**: plusvalías por FIFO (criterio español) y estimación de la base del ahorro.

## Salidas
- Consola: tabla con activo, ISIN, tipo, peso objetivo %, % de la aportación del mes, beta,
  cargas factoriales, alpha y rendimiento esperado; y totales de cartera (beta, factores, % cripto,
  nº de activos, volatilidad esperada).
- Informe HTML (plotly) con reparto, exposiciones, escenarios Monte Carlo y fuentes de las previsiones.
- Exportación a Excel (openpyxl) compatible con la hoja de patrimonio del usuario.
- Todos los informes llevan la nota: "Simulación basada en datos históricos y previsiones de terceros;
  no es asesoramiento financiero."

## Uso previsto
`python main.py plan --broker trade_republic --perfil 4 --beta 1.1 --hml 0.2 --smb 0.1`
`python main.py aportacion --broker trade_republic [--importe 800]`
`python main.py seguimiento` / `rebalanceo` / `informe`

## Stack
Python 3.11+, pandas, numpy, scipy, statsmodels, cvxpy, scikit-learn (Ledoit-Wolf), yfinance,
pandas-datareader (factores de French), plotly, openpyxl, pyyaml, pytest. Entorno virtual en `.venv`.

## Forma de trabajar
- Construir por fases y probar cada una antes de seguir:
  1) estructura, config de brokers/perfiles y descarga de precios y factores;
  2) betas, cargas factoriales y alphas;
  3) previsiones y rendimiento esperado combinado;
  4) optimizador con todas las restricciones;
  5) Monte Carlo;
  6) seguimiento con `posiciones.csv` y reparto de la aportación mensual;
  7) fiscalidad;
  8) informes y Excel.
- Explicar cada paso en español y en lenguaje sencillo; el usuario no es programador.
- Tests con pytest: pesos suman 100 %, cripto ≤ 15 %, ≤ 15 activos, beta y factores dentro de tolerancia, FIFO correcto.
- Si falta un ticker, un dato o una previsión, avisar; nunca inventar precios, ISINs ni previsiones.
