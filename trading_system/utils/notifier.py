"""Alertas por Telegram, Discord y/o ntfy, y el latido para healthchecks.io. Nunca bloquean ni tumban el motor."""
import asyncio
import logging
import time

import requests

import config

log = logging.getLogger("notifier")
_tasks: set = set()
_last_ping = 0.0


def _why(e: Exception) -> str:
    """El tipo de error y el código HTTP (429: cupo agotado; 401 o 404: clave o dirección mal), nunca el mensaje: el de
    requests incluye la URL, y la URL lleva el token del bot, el secreto del webhook o la clave del latido."""
    code = getattr(getattr(e, "response", None), "status_code", None)
    return f"{type(e).__name__} {code}" if code else type(e).__name__


def _post(text: str) -> None:
    targets = []
    if config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID:
        targets.append(("Telegram", f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                        {"chat_id": config.TELEGRAM_CHAT_ID, "text": text[:4000]}))
    if config.DISCORD_WEBHOOK_URL:
        targets.append(("Discord", config.DISCORD_WEBHOOK_URL, {"content": text[:1900]}))
    if config.NTFY_TOPIC:  # gratis y sin cuenta: la app ntfy del móvil, suscrita a ese canal, recibe el aviso
        targets.append(("ntfy", "https://ntfy.sh", {"topic": config.NTFY_TOPIC, "message": text[:2000]}))
    for name, url, body in targets:
        try:
            requests.post(url, json=body, timeout=10).raise_for_status()
        except Exception as e:
            log.warning("Aviso por %s no entregado (%s)", name, _why(e))


def _background(fn, *args) -> None:
    try:
        task = asyncio.get_running_loop().create_task(asyncio.to_thread(fn, *args))
        _tasks.add(task)  # sin esta referencia el recolector puede cancelar la tarea
        task.add_done_callback(_tasks.discard)
    except RuntimeError:  # llamado fuera del bucle asíncrono
        fn(*args)


def send(text: str) -> None:
    """Envía sin esperar. Sin destinos configurados no hace nada."""
    if (config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID) or config.DISCORD_WEBHOOK_URL or config.NTFY_TOPIC:
        _background(_post, text)


def _ping() -> None:
    try:
        r = requests.get(config.HEALTHCHECK_URL, timeout=10)
        r.raise_for_status()
        if "not found" in r.text:  # healthchecks.io contesta 200 "OK (not found)" a una dirección que no existe
            log.warning("healthchecks.io no reconoce la dirección de HEALTHCHECK_URL: cópiala otra vez de su web")
    except Exception as e:
        log.warning("Latido para healthchecks.io no entregado (%s)", _why(e))


def alive(every: float = 300) -> None:
    """Latido tras cada ciclo bueno del jefe, como mucho cada 5 minutos. Si deja de llegar (motor caído, jefe atascado,
    PC apagado o sin internet), es healthchecks.io quien avisa: el propio PC no puede avisar de que está apagado."""
    # ponytail: un solo HEALTHCHECK_URL por carpeta. Techo: con las dos apps abiertas a la vez (comparten .env), el
    # latido de una tapa la caída de la otra; arreglo: una variable por app.
    global _last_ping
    if config.HEALTHCHECK_URL and time.time() - _last_ping >= every:
        _last_ping = time.time()
        _background(_ping)
