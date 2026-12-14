export const meta = {
  name: 'buscar-mejoras',
  description: 'Busca lo más nuevo y mejor para la plataforma de bots, verifica cada candidato y ordena qué adoptar',
  whenToUse: 'Para encontrar mejoras externas (GitHub, documentación, artículos) que encajen con las reglas del proyecto',
  phases: [
    { title: 'Buscar', detail: 'cinco áreas en paralelo, cada agente con un tope de llamadas', model: 'sonnet' },
    { title: 'Verificar', detail: 'un escéptico por candidato, como mucho tres por área', model: 'sonnet' },
    { title: 'Ordenar', detail: 'un juez lo ordena todo junto' },
  ],
}

// Uso: Workflow({scriptPath: 'trading_system/.claude/workflows/buscar-mejoras.js', args: {today: 'DD-MM-AAAA'}})
// ponytail: búsqueda y verificación con Sonnet porque el plan Pro del usuario se agotó tres veces con Opus; el juez,
// con el modelo de la sesión. Techo: cada área verifica sus 3 primeros candidatos; el resto llega al juez sin verificar.
const HOY = (args && args.today) || 'sin fecha'
const CTX = `Proyecto en trading_system/ (Python 3.14; el usuario lo usa en Windows 10). Lee trading_system/CLAUDE.md
(reglas y mapa) y, de trading_system/ESTADO.md, "En una pantalla", "Ya probado: no repetir" y "Pendientes" antes de
proponer nada: lo ya probado no se propone otra vez.
Qué es: seis bots analizan y un jefe determinista decide y ejecuta en papel; app Streamlit (dashboard.py); cuenta de
fondeo simulada en vivo en el PC del usuario; backtest con examen fuera de muestra; datos de CCXT, Alpaca, Yahoo y
fuentes públicas (SEC, Reserva Federal, BLS, Kadoa).
Pedido del usuario (${HOY}): "averigua todo lo nuevo y mejor que hay para optimizar la plataforma de gestión de bots".
Solo encaja lo que respete las reglas: ningún LLM decide tamaños, stops ni órdenes; nada de dinero real ni de órdenes a
brokers nuevos; sin claves en el código; TopstepX solo en el PC del usuario y sin VPS; el mínimo código que funcione,
sin dependencias pesadas que nadie pidió; no ejecutes código de repositorios externos (solo léelo). Prefiere lo
publicado o actualizado en 2025-2026 y comprueba que existe, su licencia y que está mantenido.
Límite de uso: el plan del usuario se agota pronto y tres intentos anteriores murieron sin resultado. Haz como mucho
30 llamadas a herramientas y devuelve lo que tengas al llegar al tope.`

const AREAS = [
  { key: 'operacion', foco: `Que la plataforma no se caiga y avise: mantener el motor vivo en Windows sin VPS
(Programador de tareas al iniciar sesión, reinicio si se cae, recuperar el estado tras un reinicio de Windows Update),
avisos al móvil (ntfy, Telegram, correo) y lo nuevo de Streamlit que sirva aquí (st.fragment con run_every,
st.navigation...).` },
  { key: 'plataformas', foco: `Qué copiar de otras plataformas de bots de código abierto, sin sustituir la nuestra:
freqtrade (lookahead-analysis, recursive-analysis, protecciones StoplossGuard, CooldownPeriod, MaxDrawdown),
NautilusTrader (modelos de llenado, motor de riesgo), Jesse, Hummingbot, Lean, vectorbt; y los marcos de agentes con
LLM para trading (TradingAgents, ai-hedge-fund, FinRobot y lo más nuevo): qué ideas suyas caben sin que un LLM decida
tamaños, stops ni órdenes.` },
  { key: 'datos', foco: `Datos con historia larga para exámenes de un año o más (hoy Yahoo da 60 días de velas de 5
minutos): Massive (antes Polygon; plan gratuito con 2 años de velas de 1 minuto a 5 peticiones por minuto, con clave),
Alpaca, Tiingo, Alpha Vantage (tiene servidor MCP oficial), binance-public-data (data.binance.vision: ¿responde 451
desde la nube?), Dukascopy para divisas (condiciones de uso), IEX HIST; y precios en tiempo real por WebSocket.
Condiciones, límites y si exigen cuenta.` },
  { key: 'metodo', foco: `Cómo validar sin engañarse y cuánto arriesgar: detectar que se mira al futuro o que un
indicador cambia al recortar los datos (como los análisis de freqtrade), Deflated Sharpe Ratio, probabilidad de
sobreajuste (PBO/CSCV), Monte Carlo del orden de las operaciones, walk-forward, modelos de costes y de llenado, tamaño
por volatilidad, filtros de régimen, y cómo evitar que la selección natural de bots del proyecto se sobreajuste.
Bibliotecas en Python y sus licencias.` },
  { key: 'estrategias', foco: `Estrategias publicadas con réplicas independientes que se puedan examinar con los datos
disponibles según el protocolo de CLAUDE.md (un año de examen y 100 operaciones como mínimo): momento intradía (Gao,
Han, Li y Zhou 2018), "noise area" de Zarattini, Aziz y Barbon (2024), reversión de fin de día (Baltussen, Da y
Soebhag), fixings de divisas (Krohn, Mueller y Whelan 2024), estacionalidad horaria y pagos de financiación en cripto.
Réplicas vistas antes: PazSheimy/spy-intraday-momentum-oos, VigorTas/beat-the-market-replication,
giovannibrusco/zarattini-2024-momentum-spy. Di si el efecto se ha debilitado desde que se publicó.` },
]

const CANDS = { type: 'object', required: ['candidates'], properties: {
  candidates: { type: 'array', items: { type: 'object', required: ['name', 'url', 'what', 'benefit', 'fit', 'effort'],
    properties: {
      name: { type: 'string' }, url: { type: 'string' }, what: { type: 'string' },
      benefit: { type: 'string', description: 'qué mejora en esta plataforma, en concreto' },
      fit: { type: 'string', description: 'dónde entra (archivo, función) y con qué regla podría chocar' },
      effort: { type: 'string', enum: ['bajo', 'medio', 'alto'] },
      needsUser: { type: 'string', description: 'cuenta, clave, pago u otra cosa que solo puede hacer el usuario' },
      evidence: { type: 'string', description: 'última versión, licencia, resultados publicados' } } } },
  notes: { type: 'string' } } }
const CHECK = { type: 'object', required: ['holds', 'why'], properties: {
  holds: { type: 'boolean' }, why: { type: 'string' }, license: { type: 'string' }, lastRelease: { type: 'string' } } }
const ITEM = (req, props) => ({ type: 'array', items: { type: 'object', required: req, properties: props } })
const S = { type: 'string' }
const PLAN = { type: 'object', required: ['adoptar', 'pedirAlUsuario', 'probarConProtocolo', 'descartar'], properties: {
  adoptar: ITEM(['name', 'how', 'why'], { name: S, how: S, why: S, files: S }),
  pedirAlUsuario: ITEM(['name', 'ask'], { name: S, ask: S }),
  probarConProtocolo: ITEM(['name', 'hypothesis', 'criterion', 'data'], { name: S, hypothesis: S, criterion: S, data: S }),
  descartar: ITEM(['name', 'why'], { name: S, why: S }) } }

const porArea = await pipeline(AREAS,
  a => agent(`${CTX}\n\nÁrea: ${a.foco}\nDevuelve los mejores candidatos (como mucho 6), con pruebas de que existen.`,
    { label: `buscar:${a.key}`, phase: 'Buscar', schema: CANDS, model: 'sonnet' }),
  (r, a) => {
    if (!r) return null  // el agente murió: cuenta como caído, no como vacío
    const all = (r && r.candidates) || []
    if (all.length > 3) log(`${a.key}: ${all.length - 3} candidatos llegan al juez sin verificar`)
    return parallel(all.slice(0, 3).map(c => () => agent(
      `${CTX}\n\nComprueba con escepticismo este candidato: ¿existe, está mantenido, qué licencia tiene y aporta de verdad` +
      ` lo que dice a ESTA plataforma sin romper sus reglas? Como mucho 12 llamadas. Si dudas, holds=false.\n${JSON.stringify(c)}`,
      { label: `verificar:${a.key}`, phase: 'Verificar', schema: CHECK, model: 'sonnet' }).then(v => ({ ...c, area: a.key, check: v }))))
      .then(vs => ({ area: a.key, checked: vs.filter(Boolean), unchecked: all.slice(3), notes: r && r.notes }))
  })

const ok = porArea.filter(Boolean)
const caidas = AREAS.filter((a, i) => !porArea[i]).map(a => a.key)
if (caidas.length) log(`Áreas sin resultado: ${caidas.join(', ')}`)
phase('Ordenar')
const plan = await agent(`${CTX}\n\nEres el juez. Abajo están los candidatos de todas las áreas, con su verificación
(check.holds) o sin verificar. Ordénalos para ESTA plataforma: qué adoptar ya (bajo riesgo, encaja en las reglas, mejora
clara; di cómo y en qué archivos), qué necesita al usuario (cuenta, clave, pago), qué estrategias preinscribir y
examinar según el protocolo (hipótesis, criterio de aprobado fijado antes y si los datos alcanzan) y qué descartar y
por qué. Nada con check.holds=false ni sin verificar va a "adoptar".\n${JSON.stringify(ok)}`,
  { label: 'juez', phase: 'Ordenar', schema: PLAN })
return { plan, candidatos: ok, areasCaidas: caidas }
