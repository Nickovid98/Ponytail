"""Orquestador asíncrono: un bucle por agente, el bucle del jefe y el optimizador semanal.

    python main.py          # arranca el motor
    python main.py --once   # un solo ciclo completo y sale (para comprobar la instalación)
"""
import asyncio
import itertools
import logging
import logging.handlers
import os
import sys
import threading
import time

import ccxt

import config
import optimizer
from agents import macro_agent
from agents.boss_agent import BossAgent
from agents.evolution_manager import EvolutionManager
from agents.historian_agent import HistorianAgent
from agents.orb_agent import ORBAgent
from agents.scenario_agent import ScenarioAgent
from agents.macro_agent import MacroAgent
from agents.sentiment_agent import SentimentAgent
from agents.smc_agent import SMCAgent
from agents.wyckoff_agent import WyckoffAgent
from utils import db, notifier, sync, token_budget, trade_logger
from utils.exchange import CcxtBroker, Market, PaperBroker

log = logging.getLogger("main")
# Fallos del exchange o de la red, no del agente: no son motivo de muerte.
TRANSIENT = (ccxt.NetworkError, asyncio.TimeoutError, TimeoutError, ConnectionError)
# Segundos entre intentos de arrancar sin red: al encender el PC el motor puede arrancar antes que el wifi, y sin esto
# se apagaba en el primer error y la app no lo volvía a encender. Después de estos sigue cada minuto, sin límite.
START_WAITS = (5, 10, 20, 30, 60)


class Stop(Exception):
    """Parada ordenada pedida desde la app."""


async def run_agent(agent, symbol: str, market, evo: EvolutionManager) -> None:
    key = f"{agent.name}:{symbol}"
    if not evo.alive(agent.name):  # muerto y a la espera de su sucesor: no vota
        db.set_state(f"status:{key}", {"state": "muerto", "ts": time.time()})
        return
    if agent.name in db.get_state("ctl:bench", []):  # el operador lo mandó al banquillo: ni analiza ni vota
        db.del_state(f"signal:{key}")
        db.set_state(f"status:{key}", {"state": "banquillo", "ts": time.time()})
        return
    db.set_state(f"status:{key}", {"state": "analizando", "ts": time.time()})
    try:
        sig = evo.apply(await agent.run(symbol, market))
        prev = db.get_state(f"signal:{key}")
        if not prev or token_budget.unpack(prev).direction != sig.direction:  # cambió de opinión: a la bitácora
            trade_logger.log_event("signal", agent.name, f"{sig.direction} {sig.confidence} · {sig.rationale}",
                                   symbol, sig.confidence)
        db.set_state(f"signal:{key}", token_budget.pack(sig))  # lo que lee el jefe: JSON minificado
        state, error = "descanso", None
    except TRANSIENT as e:
        # La señal anterior se queda y caduca sola: el agente deja de votar.
        log.warning("Agente %s sin datos en %s: %s", agent.name, symbol, type(e).__name__)
        state, error = "error", f"{type(e).__name__}: {e}"[:200]
    except Exception as e:
        log.exception("Agente %s falló en %s", agent.name, symbol)
        state, error = "error", f"{type(e).__name__}: {e}"[:200]
        evo.on_error(agent.name, e)
    db.set_state(f"status:{key}", {"state": state, "error": error, "ts": time.time(),
                                   "next": time.time() + agent.interval})


async def agent_loop(agent, market, evo) -> None:
    while True:
        for symbol in config.SYMBOLS:
            await run_agent(agent, symbol, market, evo)
        await asyncio.sleep(agent.interval)


async def boss_loop(boss: BossAgent) -> None:
    while True:
        try:
            await boss.tick()
            db.del_state("boss:error")
        except Exception as e:
            log.exception("Ciclo del jefe fallido; se reintenta")
            db.set_state("boss:error", {"ts": time.time(), "error": type(e).__name__})  # la app lo enseña
        for _ in range(max(1, int(config.BOSS_INTERVAL))):  # la parada llega entre ciclos, nunca a mitad de una orden
            if db.get_state("ctl:engine") == "stop":
                raise Stop
            await asyncio.sleep(1)


async def alive_loop() -> None:
    """Latido: la app sabe que el motor está encendido y un segundo motor se niega a arrancar."""
    while True:
        db.set_state("engine", {"pid": os.getpid(), "ts": time.time()})
        await asyncio.sleep(3)


async def sync_loop() -> None:
    """Memoria compartida entre PCs (SYNC_DIR): latido del candado cada 2 minutos y copia cada 10."""
    last = time.time()
    while True:
        await asyncio.sleep(sync.BEAT_EVERY_S)
        try:
            other = await asyncio.to_thread(sync.stale)
            if other:  # otro PC guardó después (OneDrive la bajó tarde): ni operar con esta memoria ni subirla
                db.set_state("sync:conflict", other)
                db.set_state("ctl:engine", "stop")
                log.warning("El PC «%s» guardó una memoria más nueva: el motor se apaga para no pisarla.", other.get("pc"))
                return
            await asyncio.to_thread(sync.beat)
            if time.time() - last >= sync.SAVE_EVERY_S:
                last = time.time()
                if await asyncio.to_thread(sync.save) is None and db.get_state("sync:conflict"):
                    log.warning("Otro PC guardó en %s una memoria más nueva: esta no se sube.", config.SYNC_DIR)
        except Exception:
            log.warning("No se pudo guardar la memoria en %s; se reintenta", config.SYNC_DIR, exc_info=True)


async def life_loop() -> None:
    """Aviso al móvil si los bots dejan de dar señales (PC apagado, sin internet, motor colgado): cada
    notifier.LIFE_EVERY_S, y al momento si se acaba de activar el canal en la app, anula el aviso programado y programa
    otro (notifier.alive). Un latido fallido se reintenta cada minuto. Sin canal activado no hace nada."""
    last, where = 0.0, None
    while True:
        try:
            url = notifier.channel()
            if url and (url != where or time.time() - last >= notifier.LIFE_EVERY_S):
                await asyncio.to_thread(notifier.alive, sync.PC)
                last, where = time.time(), url
        except Exception as e:
            log.warning("No se pudo renovar el aviso de «sin señales» (%s); se reintenta en un minuto", type(e).__name__)
            try:  # la app lo enseña en Ajustes
                db.set_state("notify:beat", {**(db.get_state("notify:beat") or {}), "error": type(e).__name__})
            except Exception:
                pass
        await asyncio.sleep(60)


async def optimizer_loop() -> None:
    if db.get_state("optimizer:last_run") is None:
        db.set_state("optimizer:last_run", time.time())  # la primera semana empieza hoy
    while True:
        if time.time() - db.get_state("optimizer:last_run", 0) >= 7 * 86400:
            rep = optimizer.run()
            log.info("Optimizador semanal: %s", rep["metrics"])
        await asyncio.sleep(3600)


def stay_awake() -> bool:
    """KEEP_AWAKE en Windows: pide que el equipo no se suspenda por inactividad mientras viva este hilo (el del
    motor). No cambia la configuración de energía, se anula sola al cerrarse el motor y la pantalla sí se apaga."""
    # ponytail: techo, no evita apagar ni reiniciar (Windows Update), ni suspender a mano o al cerrar la tapa.
    if not config.KEEP_AWAKE or sys.platform != "win32":
        return False
    import ctypes
    return bool(ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001))  # CONTINUOUS | SYSTEM_REQUIRED


async def start_market(market, waits=None) -> None:
    """Conecta con el mercado. Un fallo de red se reintenta hasta que vuelva la red (`waits=None`: START_WAITS y luego
    cada minuto), con el latido vivo para que la app lo vea encendido y no lance otro, con el aviso en la app y
    atendiendo la orden de apagado; un error de configuración sale al momento."""
    for wait in itertools.chain(START_WAITS, itertools.repeat(60)) if waits is None else waits:
        try:
            return await market.start()
        except TRANSIENT as e:
            log.warning("Sin conexión con el mercado al arrancar (%s): nuevo intento en %d s", type(e).__name__, wait)
            db.set_state("boss:error", {"ts": time.time(), "error": f"sin conexión con el mercado ({type(e).__name__})"})
        for _ in range(wait):
            db.set_state("engine", {"pid": os.getpid(), "ts": time.time()})
            if db.get_state("ctl:engine") == "stop":
                raise Stop
            await asyncio.sleep(1)
    await market.start()  # con esperas finitas (--once), el último intento: si falla, el error sale


async def main(once: bool = False) -> None:
    engine = db.get_state("engine")
    if engine and time.time() - engine["ts"] < 20:
        # ponytail: el candado es el latido. Techo: dos arranques en el mismo instante se cuelan. Mejora: bloqueo de archivo.
        raise SystemExit("Ya hay un motor en marcha. Apágalo desde la app, o espera 20 segundos si se cerró mal.")
    if config.SYNC_DIR and not once:
        try:
            other = sync.stale()
        except Exception:
            other = None  # OneDrive no deja leer la copia: se arranca con la memoria de este PC
        if other:
            raise SystemExit(f"El PC «{other.get('pc')}» guardó en {config.SYNC_DIR} una memoria más nueva que la de "
                             "este PC. Cierra la ventana de los bots y vuelve a abrir el lanzador para traerla.")
    db.set_state("engine", {"pid": os.getpid(), "ts": time.time()})
    db.del_state("ctl:engine")  # una orden de parada vieja no apaga un motor nuevo
    if not once and stay_awake():
        log.info("Windows no se suspenderá por inactividad mientras el motor esté encendido (KEEP_AWAKE).")
    shared = config.SYNC_DIR and not once
    if shared:
        try:
            sync.beat()
            log.info("Memoria compartida en %s: copia cada %d min y al apagarse.", config.SYNC_DIR,
                     sync.SAVE_EVERY_S // 60)
        except OSError:
            log.warning("No se puede escribir en %s: la memoria no se comparte", config.SYNC_DIR, exc_info=True)
    # El candado y las copias desde el primer momento, también mientras espera al mercado sin red: si no, a los 10
    # minutos sin latido otro PC arrancaría los bots sin preguntar.
    shared_loop = asyncio.create_task(sync_loop()) if shared else None
    life = None
    if not once:  # al móvil, con el aviso de «sin señales» armado desde el primer momento, también sin mercado
        notifier.send(f"🟢 Bots encendidos en el PC {sync.PC}.")
        life = asyncio.create_task(life_loop())
    crash = None
    try:
        await _main(once)
    except (Stop, KeyboardInterrupt, asyncio.CancelledError):
        raise
    except BaseException as e:  # una caída, no una parada: la app no lo vuelve a encender
        crash = type(e).__name__
        raise
    finally:
        for task in (shared_loop, life):
            if task:
                task.cancel()
        try:  # antes de soltar el candado y con tiempos cortos
            if not once and crash:
                notifier.crashed(sync.PC, crash)  # sin anular el de «sin señales», que llega igual si este no llega
            elif not once:
                notifier.stopped(sync.PC)
        except Exception:
            log.warning("No se pudo avisar al móvil del apagado", exc_info=True)
        db.del_state("engine")
        if shared:  # la última copia, y el aviso de que este PC ya no tiene los bots
            try:
                sync.save()
                sync.beat("apagado")
            except Exception:
                log.warning("No se pudo dejar la última copia en %s", config.SYNC_DIR, exc_info=True)


async def _main(once: bool) -> None:
    if config.BROKER == "topstepx":
        from utils.topstepx import TopstepBroker, TopstepMarket, TopstepPaperBroker
        market = TopstepMarket()
        make_broker = TopstepPaperBroker if config.PAPER_TRADING else TopstepBroker
    else:
        market = Market()
        make_broker = PaperBroker if config.PAPER_TRADING else CcxtBroker
    try:
        await start_market(market, () if once else None)  # --once comprueba la instalación: sin esperas
        # Carga de SQLite la versión más alta de cada agente, con sus reglas.
        evo = EvolutionManager(notify=notifier.send, base_prompts={"macro": macro_agent.SYSTEM})
        broker = make_broker(market)
        if config.STRATEGY == "orb":
            agents = [ORBAgent()]
        else:
            agents = [HistorianAgent(), MacroAgent(system=lambda: evo.instructions("macro")), SMCAgent(),
                      WyckoffAgent(), SentimentAgent(), ScenarioAgent()]
        boss = BossAgent(market, broker, {a.name: 3 * a.interval + 60 for a in agents}, evo, notifier.send)
        log.info("%s en %s · %s · riesgo %.1f%%/op · comisión %.3f%% + deslizamiento %.3f%% por lado · Claude %s",
                 {"paper": "PAPER TRADING", "sandbox": "SANDBOX", "live": "REAL TRADING"}[config.EXECUTION_MODE],
                 "TopstepX" if config.BROKER == "topstepx" else config.EXCHANGE_ID + (
                     f" y Yahoo ({' y '.join(k for k, v in (('acciones', config.STOCKS), ('divisas', config.FOREX)) if v)})"
                     if config.STOCKS or config.FOREX else ""),
                 ", ".join(config.SYMBOLS), config.RISK_PER_TRADE_PCT, config.FEE_PCT,
                 config.SLIPPAGE_PCT,
                 config.CLAUDE_MODEL if config.USE_CLAUDE else "desactivado (sin ANTHROPIC_API_KEY)")
        log.info("Generaciones activas: %s", ", ".join(g["name"] for g in evo.active.values()))
        if once:
            for agent in agents:
                for symbol in config.SYMBOLS:
                    await run_agent(agent, symbol, market, evo)
            await boss.tick()
            await evo.drain()
            for symbol in config.SYMBOLS:
                b = db.get_state(f"boss:{symbol}")
                print(f"\n{symbol}: {b['action']} (score {b['score']:+.2f}) · {b['reason']} · {b['status']}")
                for v in b["votes"].values():
                    print(f"  {v['version']:<22} {v['direction']:<8} {v['confidence']:>3}  {v['rationale']}")
            return
        await asyncio.gather(*(agent_loop(a, market, evo) for a in agents), boss_loop(boss), optimizer_loop(),
                             alive_loop())
    finally:
        await market.close()


if __name__ == "__main__":
    # En Windows, con la salida a un archivo, Python usa cp1252 y un "σ" de un bot tumbaba el --once.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(),  # auditoría: consola y trading.log
                                  logging.handlers.RotatingFileHandler(
                                      config.LOG_FILE, maxBytes=20_000_000, backupCount=10, encoding="utf-8")])
    if "--child" in sys.argv:
        # Arrancado por la app, que le deja una tubería abierta: si la app se cierra, la tubería
        # se cierra y el motor se apaga en orden en vez de seguir operando sin que nadie lo vea.
        threading.Thread(target=lambda: (sys.stdin.read(), db.set_state("ctl:engine", "stop")), daemon=True).start()
    try:
        asyncio.run(main(once="--once" in sys.argv))
    except KeyboardInterrupt:
        print("\nMotor detenido. Las posiciones abiertas siguen con su SL/TP.")
    except Stop:
        log.info("Motor apagado desde la app.")
