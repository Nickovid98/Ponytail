"""Alertas por Telegram, Discord y ntfy (al móvil, gratis y sin cuenta). Nunca bloquean ni tumban el motor."""
import asyncio
import datetime as dt
import logging
import secrets

import requests

import config
from utils import db

log = logging.getLogger("notifier")
_tasks: set = set()
# ntfy: el latido reprograma un aviso a 25 minutos con el mismo id, que sustituye al anterior, así que solo llega si el
# motor deja de latir (PC apagado, sin internet, motor colgado). 2,5 latidos de margen para que un fallo de red suelto
# no dé una falsa alarma, y 144 mensajes al día, por debajo del tope de ntfy.sh sin cuenta.
LIFE_EVERY_S = 600
LIFE_DELAY = "25m"
URGENT = ("🛑", "💀", "⚠️", "⏹️")  # con más prioridad en el móvil


def new_topic() -> str:
    """Canal de ntfy al azar (60 bits). En ntfy.sh el nombre es la llave: quien lo sabe lee y publica."""
    abc = "abcdefghijkmnpqrstuvwxyz23456789"  # sin 0/o ni 1/l, que se confunden al teclearlo en el móvil
    return "mesa-" + "-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(3))


def _ntfy() -> str | None:
    """Dirección del canal de ntfy activado en la app (Ajustes), o None. Vive en la base de datos, no en .env."""
    try:
        ch = db.get_state("notify:ntfy")
    except Exception:  # una base de datos ocupada no tumba un aviso
        return None
    return f"{config.NTFY_SERVER}/{ch['topic']}" if ch else None


def _ntfy_post(url: str, text: str, extra: dict | None = None) -> None:
    headers = {"Title": "Mesa de bots", "Priority": "4" if text.startswith(URGENT) else "3", **(extra or {})}
    requests.post(url, data=text.encode("utf-8"), headers=headers, timeout=10).raise_for_status()


def _post(text: str, ntfy: bool = True) -> None:
    targets = []
    if config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID:
        targets.append(("Telegram", f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                        {"chat_id": config.TELEGRAM_CHAT_ID, "text": text[:4000]}))
    if config.DISCORD_WEBHOOK_URL:
        targets.append(("Discord", config.DISCORD_WEBHOOK_URL, {"content": text[:1900]}))
    for name, url, body in targets:
        try:
            requests.post(url, json=body, timeout=10).raise_for_status()
        except Exception as e:
            # Solo el tipo de error: el mensaje de requests incluye la URL, y
            # la URL lleva el token del bot o el secreto del webhook.
            log.warning("Aviso por %s no entregado (%s)", name, type(e).__name__)
    url = _ntfy() if ntfy else None
    if url:
        try:
            _ntfy_post(url, text)
        except Exception as e:  # la URL lleva el canal, que es la llave: al log solo el tipo de error
            log.warning("Aviso por ntfy no entregado (%s)", type(e).__name__)


def send(text: str) -> None:
    """Envía sin esperar. Sin destinos configurados no hace nada."""
    if not (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID) and not config.DISCORD_WEBHOOK_URL and not _ntfy():
        return
    try:
        task = asyncio.get_running_loop().create_task(asyncio.to_thread(_post, text))
        _tasks.add(task)  # sin esta referencia el recolector puede cancelar la tarea
        task.add_done_callback(_tasks.discard)
    except RuntimeError:  # llamado fuera del bucle asíncrono
        _post(text)


def alive(pc: str) -> None:
    """El latido al móvil (cada LIFE_EVERY_S): reprograma el aviso de «sin señales». Sin canal no hace nada."""
    url = _ntfy()
    if url:
        _ntfy_post(url, f"⚠️ Los bots no dan señales desde las {dt.datetime.now():%H:%M} (PC {pc}): ¿se apagó el PC "
                        "o se quedó sin internet?", {"X-Sequence-ID": "vida", "X-Delay": LIFE_DELAY, "Tags": "warning"})


def stopped(pc: str) -> None:
    """Al apagarse el motor: avisa y, solo si el aviso llegó, anula el de «sin señales» (si no, ese llega a los 25
    minutos). Espera unos segundos como mucho: puede ser Windows apagándose."""
    text = f"⏹️ Bots apagados en el PC {pc}."
    _post(text, ntfy=False)
    url = _ntfy()
    if not url:
        return
    try:
        _ntfy_post(url, text)
    except Exception as e:
        log.warning("Aviso de apagado por ntfy no entregado (%s)", type(e).__name__)
        return
    quiet()


def quiet() -> None:
    """Anula el aviso programado de «sin señales» (al apagarse el motor o al desactivar los avisos en la app)."""
    url = _ntfy()
    if url:
        try:
            requests.delete(f"{url}/vida", timeout=5)
        except Exception:
            pass  # sin anular, el de «sin señales» llega igual: un aviso de más, no de menos


def test() -> bool:
    """El botón «Probar» de la app: un aviso ahora y otro programado al minuto, como llegaría el de «sin señales».
    El programado se publica dos veces con el mismo id: si al minuto llegan los dos, sustituir no funciona."""
    url = _ntfy()
    if not url:
        return False
    try:
        _ntfy_post(url, "✅ Prueba: los avisos de la mesa de bots llegan a este móvil.")
        for text in ("❌ Si te llega este aviso, el de «sin señales» no funciona bien: díselo a Claude.",
                     "⚠️ Prueba: así te llegará el aviso si los bots dejan de dar señales (PC apagado o sin internet)."):
            _ntfy_post(url, text, {"X-Sequence-ID": "prueba", "X-Delay": "1m", "Tags": "warning"})
        return True
    except Exception as e:
        log.warning("Prueba de ntfy no entregada (%s)", type(e).__name__)
        return False
