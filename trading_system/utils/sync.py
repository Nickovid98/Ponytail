"""Memoria de los bots entre ordenadores: copia de su base de datos en una carpeta sincronizada (OneDrive).

La base de datos viva se queda en el disco de cada PC: SQLite no aguanta que OneDrive la suba a medio escribir.
El motor deja en SYNC_DIR una copia coherente cada 10 minutos y otra al apagarse, y el lanzador, antes de abrir la
app, trae esa copia si va más adelantada que la del PC. Un archivo de latido dice en qué PC están encendidos los
bots, para no llevar la misma cuenta en dos PCs a la vez, y una copia nunca pisa a otra más nueva que no conoce.

    python -m utils.sync traer [--forzar]     (lo usa el lanzador; código 2 o 3 = preguntar antes de arrancar)
    python -m utils.sync guardar              (copia a mano, por ejemplo antes de apagar un PC)
"""
# ponytail: un solo PC a la vez, con un candado de latido que llega con el retraso de OneDrive. Techo: dos PCs que
# arrancan en el mismo minuto se cuelan; entonces el que guarde después no sube nada (sync:conflict, la app lo avisa)
# y quedan las copias diarias de la carpeta y "<nombre>.antes-de-traer.db" en el PC que trae otra memoria.
import datetime as dt
import json
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

import config

SAVE_EVERY_S = 600  # copia en la carpeta sincronizada
BEAT_EVERY_S = 120  # latido del candado
STALE_S = 600  # un latido más viejo es de un PC que se apagó sin avisar
DAILY_KEEP = 7  # copias diarias en <carpeta>/copias
PC = os.environ.get("COMPUTERNAME") or platform.node()


def _where(db_path=None, sync_dir=None):
    """(base de datos de este PC, su copia en la carpeta, el latido); las dos últimas None sin carpeta."""
    db_path = Path(db_path or config.DB_PATH)
    sync_dir = config.SYNC_DIR if sync_dir is None else sync_dir
    if not sync_dir:
        return db_path, None, None
    folder = Path(sync_dir)
    return db_path, folder / db_path.name, folder / f"{db_path.stem}.en_marcha.json"


def _get(con, key):
    row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _progress(path) -> dict:
    """Hasta dónde llega una copia: su última copia guardada y el último latido del motor que la usó.
    sqlite3.DatabaseError si el archivo no es una base de datos sana."""
    con = sqlite3.connect(path, timeout=10)
    try:
        if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("base de datos dañada")
        return {"mark": _get(con, "sync:saved"), "engine": (_get(con, "engine") or {}).get("ts", 0)}
    finally:
        con.close()


def _mark(snap: Path) -> dict:
    """La marca sync:saved de la copia de la carpeta: {} si no hay copia o está dañada. OSError si existe pero no se
    puede leer (OneDrive no la baja): entonces no se sabe si es más nueva y no se pisa."""
    if not snap.exists():
        return {}
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / snap.name
        shutil.copyfile(snap, copy)
        con = sqlite3.connect(copy)
        try:
            return _get(con, "sync:saved") or {}
        except sqlite3.DatabaseError:
            return {}
        finally:
            con.close()


def _replace(tmp: Path, dest: Path) -> None:
    for wait in (1, 2, 3, 4):
        try:
            return os.replace(tmp, dest)
        except PermissionError:  # OneDrive puede tener el archivo abierto mientras lo sube
            time.sleep(wait)
    os.replace(tmp, dest)


def save(db_path=None, sync_dir=None) -> Path | None:
    """Deja en la carpeta una copia coherente de la base de datos, aunque el motor esté escribiendo. No pisa una copia
    más nueva que esta base de datos no conoce (la guardó otro PC): marca sync:conflict y devuelve None."""
    db_path, snap, _ = _where(db_path, sync_dir)
    if snap is None or not db_path.exists():
        return None
    snap.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    try:
        known = _get(src, "sync:saved")
        there = _mark(snap)
        # La marca viaja tal cual dentro de la copia: distinta de la que conoce esta memoria = la guardó otro PC
        # después. Se compara la marca entera, no qué hora es mayor: los relojes de dos PCs no coinciden.
        if there and there != known:
            src.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", ("sync:conflict", json.dumps(there)))
            return None
        src.execute("DELETE FROM kv WHERE key='sync:conflict'")
        src.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", ("sync:saved", json.dumps({"ts": time.time(), "pc": PC})))
        tmp = snap.with_name(snap.name + ".guardando")
        tmp.unlink(missing_ok=True)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
            dst.execute("DELETE FROM kv WHERE key='engine'")  # el latido es de este PC: en otro, el motor está apagado
            dst.commit()
            dst.execute("PRAGMA journal_mode=DELETE")  # un solo archivo: sin -wal ni -shm que OneDrive suba aparte
        finally:
            dst.close()
        try:
            _replace(tmp, snap)
        except OSError:  # la copia no llegó: esta memoria no puede decir que la conoce
            src.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", ("sync:saved", json.dumps(known)))
            raise
    finally:
        src.close()
    daily = snap.parent / "copias"  # una al día, las 7 últimas: deshacen lo que una sobrescritura se llevara
    daily.mkdir(exist_ok=True)
    today = daily / f"{snap.stem}.{dt.date.today():%Y-%m-%d}.db"
    if not today.exists():
        shutil.copyfile(snap, today)
    for old in sorted(daily.glob(f"{snap.stem}.????-??-??.db"))[:-DAILY_KEEP]:
        old.unlink()
    return snap


def beat(state: str = "encendido", db_path=None, sync_dir=None) -> None:
    """Latido del candado: en qué PC están encendidos (o se apagaron) los bots de esta base de datos."""
    _, _, lock = _where(db_path, sync_dir)
    if lock is None:
        return
    if state != "encendido" and holder(db_path, sync_dir):
        return  # otro PC ya tiene los bots (arrancó después): al apagarse, este no le quita el candado
    lock.parent.mkdir(parents=True, exist_ok=True)
    tmp = lock.with_name(lock.name + ".guardando")
    tmp.write_text(json.dumps({"pc": PC, "estado": state, "ts": time.time(), "pid": os.getpid()}), encoding="utf-8")
    _replace(tmp, lock)


def holder(db_path=None, sync_dir=None) -> dict | None:
    """El otro PC que tiene los bots encendidos, si su latido es reciente; si no, None."""
    _, _, lock = _where(db_path, sync_dir)
    try:
        h = json.loads(lock.read_text(encoding="utf-8")) if lock else {}
    except (OSError, ValueError):
        return None
    age = time.time() - h.get("ts", 0)
    if h.get("estado") == "encendido" and h.get("pc") != PC and age < STALE_S:
        return {**h, "age": age}
    return None


def stale(db_path=None, sync_dir=None) -> dict | None:
    """La marca de la copia de la carpeta si la guardó otro PC después de la última que conoce esta memoria (OneDrive
    la bajó tarde): el motor se apaga para no operar ni subir una memoria vieja. OSError si no se puede leer."""
    db_path, snap, _ = _where(db_path, sync_dir)
    if snap is None or not db_path.exists():
        return None
    con = sqlite3.connect(db_path, timeout=10)
    try:
        known = _get(con, "sync:saved")
    finally:
        con.close()
    there = _mark(snap)
    return there if there and known and there != known else None


def restore(db_path=None, sync_dir=None, force: bool = False) -> tuple[int, str]:
    """Antes de abrir la app: trae la copia de la carpeta si va más adelantada que la memoria de este PC.
    (código, mensaje): 0 seguir; 2 los bots están encendidos en otro PC; 3 no hay memoria en ningún sitio.
    Con force, 2 y 3 no paran: trae igualmente o empieza una cuenta nueva."""
    db_path, snap, _ = _where(db_path, sync_dir)
    if snap is None:
        return 0, "Sin carpeta sincronizada (SYNC_DIR): los bots usan la memoria de este PC."
    other = holder(db_path, sync_dir)
    if other and not force:
        return 2, (f"Los bots están encendidos en el PC «{other['pc']}» (su último aviso, hace "
                   f"{other['age'] / 60:.0f} min). Apágalos allí antes de arrancarlos aquí: si no, cada PC llevará "
                   f"su propia cuenta. Si ese PC ya está apagado, espera {STALE_S // 60} minutos o arranca igualmente.")
    local = None
    if db_path.exists():
        try:
            local = _progress(db_path)
        except sqlite3.DatabaseError:
            local = None  # dañada: si hay una copia sana, se trae
        if local and time.time() - local["engine"] < 20:
            return 0, "El motor ya está encendido en este PC: no se toca su memoria."
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / snap.name
        try:
            shutil.copyfile(snap, copy)  # también la baja si OneDrive solo la tenía en la nube
            there = _progress(copy)
        except FileNotFoundError:
            there = None
            problem = f"No hay ninguna copia en {snap.parent}"
        except (OSError, sqlite3.DatabaseError) as e:
            there = None
            problem = f"La copia de {snap.parent} no se puede leer ({type(e).__name__})"
        if there is None:
            if local:
                return 0, f"{problem}: los bots usan la memoria de este PC y la guardarán allí."
            if force:
                return 0, f"{problem}: los bots empiezan con una cuenta nueva."
            return 3, (f"{problem} y en este PC tampoco hay memoria de los bots. Si es la primera vez en este PC, "
                       f"abre OneDrive con tu cuenta y espera a que sincronice esa carpeta (las copias de días "
                       f"anteriores están en su subcarpeta «copias»). Si quieres empezar con una cuenta nueva, "
                       f"arranca igualmente.")
        if local and (not there["mark"] or there["mark"] == local["mark"]):
            return 0, "La memoria de este PC está al día."
        if local and not local["mark"] and not force:
            return 3, (f"Este PC tiene una memoria de los bots que nunca se guardó en {snap.parent}, y allí hay otra. "
                       "Si arrancas igualmente, se trae la de la carpeta y la de este PC se guarda aparte "
                       f"({db_path.stem}.antes-de-traer.<fecha>.db).")
        if db_path.exists():  # lo que se sustituye no se pierde: cada vez en un archivo con su fecha
            keep = db_path.with_name(f"{db_path.stem}.antes-de-traer.{dt.datetime.now():%Y%m%d-%H%M%S}.db")
            old, k = sqlite3.connect(db_path, timeout=10), sqlite3.connect(keep)
            try:
                old.backup(k)
            except sqlite3.DatabaseError:
                k.close()
                shutil.copyfile(db_path, keep)
            finally:
                old.close()
                k.close()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        src, dst = sqlite3.connect(copy), sqlite3.connect(db_path, timeout=10)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
    mark = there["mark"]
    when = (f"guardada por «{mark.get('pc', '?')}» el {dt.datetime.fromtimestamp(mark['ts']):%d-%m a las %H:%M}"
            if mark else "copia hecha a mano")
    return 0, f"Memoria de los bots traída de {snap.parent} ({when})."


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if sys.argv[1:2] == ["guardar"]:
        try:
            path = save()
        except OSError as e:
            raise SystemExit(f"No se pudo guardar en la carpeta sincronizada: {e}")
        print(f"Memoria guardada en {path}." if path else
              "Nada guardado: sin carpeta sincronizada, sin base de datos o porque otro PC guardó una más nueva.")
        sys.exit(0)
    if sys.platform == "win32" and "--forzar" not in sys.argv:  # recién encendido: que OneDrive baje lo nuevo antes
        import ctypes
        ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
        up = ctypes.windll.kernel32.GetTickCount64() / 1000
        if up < 180:
            print(f"Windows acaba de arrancar: espero {180 - up:.0f} s a que OneDrive se ponga al día...", flush=True)
            time.sleep(180 - up)
    try:
        code, msg = restore(force="--forzar" in sys.argv)
    except Exception as e:  # un fallo de la sincronización no impide arrancar con la memoria de este PC
        code, msg = 0, f"No se pudo comprobar la memoria compartida ({type(e).__name__}: {e}); se usa la de este PC."
    print(msg)
    sys.exit(code)
