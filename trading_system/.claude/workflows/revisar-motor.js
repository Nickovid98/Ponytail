export const meta = {
  name: 'revisar-motor',
  description: 'Busca fallos reales en el motor de la cuenta de fondeo y verifica cada uno con un escéptico',
  whenToUse: 'Tras cambiar el motor en vivo, el jefe, el riesgo o la cuenta de fondeo simulada',
  phases: [
    { title: 'Buscar', detail: 'cuatro frentes, cada agente con un tope de llamadas' },
    { title: 'Verificar', detail: 'un escéptico por hallazgo, como mucho tres por frente' },
  ],
}

// Uso: Workflow({scriptPath: 'trading_system/.claude/workflows/revisar-motor.js', args: {today: 'DD-MM-AAAA'}})
// ponytail: el tope de llamadas va en el texto, no lo impone el motor. Techo: un agente que lo ignore gasta más.
const HOY = (args && args.today) || 'sin fecha'
const CTX = `Proyecto en trading_system/ (Python). Antes de nada lee trading_system/CLAUDE.md (reglas y mapa) y la
cabecera de trading_system/ESTADO.md. Salta a las funciones con grep -n "def nombre"; no leas archivos enteros.
Qué es: mesa de trading simulada. El motor (main.py --child) corre en el PC con Windows del usuario con la cuenta de
fondeo simulada: 50.000, riesgo 0,4 % por operación, límite diario 1.000 con kill switch al 75 %, la cuenta se pierde
2.000 por debajo de su mejor cierre diario (suelo = min(pico - 2000, CAPITAL)) y nace otra con una lección (relevo).
Cripto por binanceusdm, acciones y divisas por Yahoo. Todo en papel.
Cambios recientes que hay que mirar con lupa (git log -3 -p -- trading_system): la cuenta sin nada abierto y con
menos hasta el suelo que el riesgo de una operación se da por perdida ("spent", agents/boss_agent.py tick y
_relevo); ENGINE_AUTOSTART (dashboard.py engine_switch); KEEP_AWAKE (main.py stay_awake); la comprobación de
codificación de selfcheck.py.
Hoy es ${HOY}. Reglas: no edites archivos del repositorio (si necesitas romper algo para probarlo, copia el proyecto
a /tmp); no conectes a api.topstepx.com ni a Binance (451 desde la nube); sin claves. Un hallazgo solo vale con el
escenario concreto (entradas y estado) que da un resultado erróneo y la línea exacta: nada de estilo ni de "podría".
Límite de uso: el plan del usuario se agota pronto y tres intentos anteriores murieron sin resultado. Haz como mucho
30 llamadas a herramientas y devuelve lo que tengas al llegar al tope.`

const FRENTES = [
  { key: 'datos-sesiones', foco: `Datos y sesiones: utils/risk_manager.py (nyse_session, nyse_open_since, fx_session,
fx_quoted, trading_day, is_stock, is_fx, on_yahoo), utils/exchange.py (Market.ohlcv, yahoo_chart, PaperBroker), velas
viejas o incompletas, horarios y cambio de hora, fines de semana y fallos de red (en vivo hubo un gaierror), y qué
hace el jefe con cada caso.` },
  { key: 'cuentas-riesgo', foco: `Cuentas y riesgo: agents/boss_agent.py (tick, _fund, _floor, _relevo, _maybe_trade,
el margen _room, _open_risk, _flatten), kill switch, suelo, la regla nueva "spent", costes netos, PnL y la lección de
cada relevo. Dato en vivo: la cuenta 2 (umbral 0,30) no abrió nada en cuatro días porque las reglas aprendidas restan
de 15 a 30 puntos a las señales, y cada relevo sube el umbral. Mira si la cadena de relevos acaba sin operar nunca y
si eso es un fallo de diseño o lo esperado.` },
  { key: 'motor-app-pruebas', foco: `Motor, app y pruebas: dashboard.py (engine_switch, spawn, procs, latido), main.py
(main, alive_loop, stay_awake, ctl:engine) y si selfcheck.py cubre de verdad los cambios recientes (una comprobación
solo vale si falla al romper la regla). Lo que es solo de Windows (KEEP_AWAKE, el .bat) no se puede ejecutar aquí:
razónalo y dilo.` },
  { key: 'topstepx', foco: `TopstepX: utils/topstepx.py (TopstepClient, TopstepBroker.open, la verificación de stop y
objetivo tras cada orden, flatten_all) contra la documentación pública de ProjectX (gateway.docs.projectx.com,
help.topstep.com; solo leer, nunca conectar a la API). Pista de una búsqueda anterior: la documentación dice que los
ticks del stop van en negativo al comprar ("Ticks should be less than zero when longing") y projectx-rs 9.0 documenta
el signo y el Auto OCO. Mira PROP_BRACKET_SIGNED, si la API falsa de selfcheck.py reproduce esa regla, y los cierres o
cancelaciones rechazados dentro de flatten_all.` },
]

const FINDINGS = { type: 'object', required: ['findings'], properties: {
  findings: { type: 'array', items: { type: 'object', required: ['title', 'file', 'severity', 'scenario', 'evidence'],
    properties: {
      title: { type: 'string' }, file: { type: 'string' }, line: { type: 'integer' },
      severity: { type: 'string', enum: ['alta', 'media', 'baja'] },
      scenario: { type: 'string', description: 'entradas y estado concretos que dan un resultado erróneo' },
      evidence: { type: 'string', description: 'código citado o reproducción' },
      fix: { type: 'string' } } } },
  notes: { type: 'string', description: 'lo que no llegaste a mirar' } } }
const VERDICT = { type: 'object', required: ['real', 'why'], properties: {
  real: { type: 'boolean' }, why: { type: 'string' }, repro: { type: 'string', description: 'cómo se reproduce' } } }
const ORDEN = { alta: 0, media: 1, baja: 2 }

const res = await pipeline(FRENTES,
  f => agent(`${CTX}\n\nFrente: ${f.foco}\nBusca fallos reales en este frente y devuélvelos con su escenario y su línea.`,
    { label: `buscar:${f.key}`, phase: 'Buscar', schema: FINDINGS }),
  (r, f) => {
    if (!r) return null  // el agente murió: cuenta como caído, no como vacío
    const all = (r && r.findings) || []
    const top = [...all].sort((a, b) => ORDEN[a.severity] - ORDEN[b.severity]).slice(0, 3)
    if (all.length > top.length) log(`${f.key}: ${all.length - top.length} hallazgos menores quedan sin verificar`)
    return parallel(top.map(h => () => agent(
      `${CTX}\n\nIntenta REFUTAR este hallazgo leyendo el código y, si hace falta, reproduciéndolo en una copia en /tmp.` +
      ` Como mucho 15 llamadas. Si dudas, real=false.\n${JSON.stringify(h)}`,
      { label: `verificar:${f.key}`, phase: 'Verificar', schema: VERDICT }).then(v => ({ ...h, frente: f.key, verdict: v }))))
      .then(vs => ({ frente: f.key, checked: vs.filter(Boolean), rest: all.filter(h => !top.includes(h)), notes: r && r.notes }))
  })

const ok = res.filter(Boolean)
const caidos = FRENTES.filter((f, i) => !res[i]).map(f => f.key)
if (caidos.length) log(`Frentes sin resultado: ${caidos.join(', ')}`)
return {
  confirmados: ok.flatMap(r => r.checked.filter(h => h.verdict && h.verdict.real)),
  refutados: ok.flatMap(r => r.checked.filter(h => h.verdict && !h.verdict.real)
    .map(h => ({ frente: r.frente, title: h.title, file: h.file, why: h.verdict.why }))),
  sinVerificar: ok.flatMap(r => r.rest.concat(r.checked.filter(h => !h.verdict))
    .map(h => ({ frente: r.frente, title: h.title, file: h.file, severity: h.severity }))),
  notas: ok.map(r => ({ frente: r.frente, notes: r.notes })),
  frentesCaidos: caidos,
}
