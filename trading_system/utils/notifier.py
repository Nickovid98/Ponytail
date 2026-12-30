"""Alertas por Telegram, Discord y ntfy (al móvil, gratis y sin cuenta). Nunca bloquean ni tumban el motor."""
import asyncio
import datetime as dt
import logging
import secrets
import threading
import time

import requests

import config
from utils import db

log = logging.getLogger("notifier")
_tasks: set = set()
# ntfy: el aviso de «sin señales» es un mensaje programado que ntfy solo entrega si el motor deja de renovarlo (PC
# apagado, sin internet, motor colgado). En ntfy.sh otro mensaje con el mismo id NO sustituye a uno programado (probado
# el 27-12: llegan los dos), y anularlo con DELETE sí: cada latido anula el anterior y programa otro. Sin cuenta da 250
# mensajes al día por conexión y la anulación cuenta: un latido cada 30 minutos gasta 96.
LIFE_EVERY_S = 1800
LIFE_DELAY, LIFE_DELAY_S = "45m", 2700  # 15 minutos de margen: un latido fallido se reintenta cada minuto
URGENT = ("🛑", "💀", "💥", "⚠️", "⏹️")  # con más prioridad en el móvil
_life = threading.Lock()  # un latido a medias y la anulación al apagarse no se cruzan


def new_topic() -> str:
    """Canal de ntfy al azar (60 bits). En ntfy.sh el nombre es la llave: quien lo sabe lee y publica."""
    abc = "abcdefghijkmnpqrstuvwxyz23456789"  # sin 0/o ni 1/l, que se confunden al teclearlo en el móvil
    return "mesa-" + "-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(3))


def channel() -> str | None:
    """Dirección del canal de ntfy activado en la app (Ajustes), o None. Vive en la base de datos, no en .env."""
    try:
        ch = db.get_state("notify:ntfy")
    except Exception:  # una base de datos ocupada no tumba un aviso
        return None
    return f"{config.NTFY_SERVER}/{ch['topic']}" if ch else None


def _ntfy_post(url: str, text: str, extra: dict | None = None, timeout=10) -> None:
    headers = {"Title": "Mesa de bots", "Priority": "4" if text.startswith(URGENT) else "3", **(extra or {})}
    requests.post(url, data=text.encode("utf-8"), headers=headers, timeout=timeout).raise_for_status()


def _post(text: str, ntfy: bool = True, timeout=10) -> None:
    targets = []
    if config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID:
        targets.append(("Telegram", f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                        {"chat_id": config.TELEGRAM_CHAT_ID, "text": text[:4000]}))
    if config.DISCORD_WEBHOOK_URL:
        targets.append(("Discord", config.DISCORD_WEBHOOK_URL, {"content": text[:1900]}))
    for name, url, body in targets:
        try:
            requests.post(url, json=body, timeout=timeout).raise_for_status()
        except Exception as e:
            # Solo el tipo de error: el mensaje de requests incluye la URL, y
            # la URL lleva el token del bot o el secreto del webhook.
            log.warning("Aviso por %s no entregado (%s)", name, type(e).__name__)
    url = channel() if ntfy else None
    if url:
        try:
            _ntfy_post(url, text, timeout=timeout)
        except Exception as e:  # la URL lleva el canal, que es la llave: al log solo el tipo de error
            log.warning("Aviso por ntfy no entregado (%s)", type(e).__name__)


def send(text: str) -> None:
    """Envía sin esperar. Sin destinos configurados no hace nada."""
    if not (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID) and not config.DISCORD_WEBHOOK_URL and not channel():
        return
    try:
        task = asyncio.get_running_loop().create_task(asyncio.to_thread(_post, text))
        _tasks.add(task)  # sin esta referencia el recolector puede cancelar la tarea
        task.add_done_callback(_tasks.discard)
    except RuntimeError:  # llamado fuera del bucle asíncrono
        _post(text)


def alive(pc: str) -> None:
    """El latido al móvil: anula el aviso de «sin señales» programado y programa otro a LIFE_DELAY. Si el anterior ya
    llegó (los bots estuvieron sin señales), avisa de que vuelven. Sin canal no hace nada; un fallo sale como error."""
    url = channel()
    if not url:
        return
    with _life:
        before = (db.get_state("notify:beat") or {}).get("ts")
        requests.delete(f"{url}/vida", timeout=10).raise_for_status()
        _ntfy_post(url, f"⚠️ Los bots no dan señales desde las {dt.datetime.now():%H:%M} (PC {pc}): ¿se apagó el PC "
                        "o se quedó sin internet?", {"X-Sequence-ID": "vida", "X-Delay": LIFE_DELAY, "Tags": "warning"})
        if before and time.time() - before > LIFE_DELAY_S:
            _ntfy_post(url, f"✅ Los bots vuelven a dar señales en el PC {pc}. No las daban desde las "
                            f"{dt.datetime.fromtimestamp(before):%H:%M del %d-%m}.")
        db.set_state("notify:beat", {"ts": time.time(), "pc": pc})


def stopped(pc: str) -> None:
    """Al apagarse el motor en orden: avisa y, solo si el aviso llegó, anula el de «sin señales» (si no, ese llega a
    los 45 minutos). Con tiempos cortos: puede ser Windows apagándose."""
    text = f"⏹️ Bots apagados en el PC {pc}."
    _post(text, ntfy=False, timeout=(3, 5))
    url = channel()
    if not url:
        return
    try:
        _ntfy_post(url, text, timeout=(3, 5))
    except Exception as e:
        log.warning("Aviso de apagado por ntfy no entregado (%s)", type(e).__name__)
        return
    if quiet():
        db.del_state("notify:beat")  # apagados a propósito: al volver a encenderlos no hubo «sin señales»


def crashed(pc: str, error: str) -> None:
    """El motor se cae por un error: avisa sin anular el de «sin señales», que llega igual si este no llega."""
    _post(f"💥 El motor se cayó en el PC {pc} ({error}) y no vuelve a arrancar solo: cierra la ventana de los bots y "
          "ábrela otra vez.", timeout=(3, 5))


def quiet() -> bool:
    """Anula el aviso programado de «sin señales» (al apagarse el motor o al desactivar los avisos). False si ntfy no
    lo confirma: entonces ese aviso llegará igual."""
    url = channel()
    if not url:
        return True
    with _life:
        try:
            requests.delete(f"{url}/vida", timeout=(3, 5)).raise_for_status()
            return True
        except Exception:
            return False


def test() -> bool:
    """El botón «Probar» de la app: un aviso ahora y, al minuto, uno programado como el de «sin señales». Antes programa
    otro con ❌ y lo anula, como hace cada latido: si el ❌ llega al móvil, anular no funciona."""
    url = channel()
    if not url:
        return False
    try:
        _ntfy_post(url, "✅ Prueba: los avisos de la mesa de bots llegan a este móvil.")
        _ntfy_post(url, "❌ Si te llega este aviso, anular un aviso programado no funciona: díselo a Claude.",
                   {"X-Sequence-ID": "prueba-anulada", "X-Delay": "1m"})
        requests.delete(f"{url}/prueba-anulada", timeout=10).raise_for_status()
        _ntfy_post(url, "⚠️ Prueba: así te llegará el aviso si los bots dejan de dar señales (PC apagado o sin "
                        "internet).", {"X-Sequence-ID": "prueba", "X-Delay": "1m", "Tags": "warning"})
        return True
    except Exception as e:
        log.warning("Prueba de ntfy no entregada (%s)", type(e).__name__)
        return False
