#!/usr/bin/env python3
"""Vigila la estantería de Calibre-Web y lanza las pasadas de traducción.

- En cuanto aparece un libro nuevo en «Libros pendientes de traducir» lanza una pasada,
  sin esperar a la noche. Los libros que ya estaban (p. ej. uno que falló porque solo
  está en PDF) no la vuelven a lanzar; se reintentan en la pasada diaria.
- Una vez al día, a TRADUCTOR_HORA, lanza la pasada diaria (continúa lo que se cortó y
  reintenta lo que falló). Con TRADUCTOR_HORA=calibre-web se usa la hora de inicio de
  Calibre-Web (Administración → Tareas programadas), así que se cambia desde allí.

Formas de lanzar la pasada:
  vigilar.py --unidad traductor.service   arranca la unidad de systemd (sin esperar) y no
                                          hace nada mientras esté activa (necesita root)
  vigilar.py --ejecutar 'programador ahora'  ejecuta el comando y espera a que termine (Docker)
"""
import argparse
import datetime as dt
import os
import shlex
import sqlite3
import subprocess
import sys
import time

APP_DB = os.environ.get('TRADUCTOR_APP_DB', '/var/lib/calibre-web/app.db')
SHELF = os.environ.get('TRADUCTOR_SHELF', 'Libros pendientes de traducir')
CALIBRE_WEB = 'calibre-web'


def log(*a):
    print(*a, flush=True)


def _conectar(app_db):
    # solo lectura: nunca se bloquea ni se modifica la base de datos de Calibre-Web
    return sqlite3.connect('file:%s?mode=ro' % app_db, uri=True, timeout=30)


def libros_estanteria(app_db, shelf=SHELF):
    c = _conectar(app_db)
    try:
        return {r[0] for r in c.execute(
            'SELECT l.book_id FROM book_shelf_link l JOIN shelf s ON s.id = l.shelf '
            'WHERE s.name = ?', (shelf,))}
    finally:
        c.close()


def hora_calibre_web(app_db):
    """Hora de inicio de las tareas programadas de Calibre-Web (en punto)."""
    c = _conectar(app_db)
    try:
        row = c.execute('SELECT schedule_start_time FROM settings').fetchone()
    finally:
        c.close()
    if not row or row[0] is None or not 0 <= int(row[0]) <= 23:
        raise ValueError('Calibre-Web no tiene hora de inicio de tareas programadas')
    return dt.time(int(row[0]), 0)


def leer_hora(texto):
    """'HH:MM' -> datetime.time (None si no es válida)."""
    try:
        h, m = texto.strip().split(':')
        return dt.time(int(h), int(m))
    except (ValueError, AttributeError):
        return None


def toca_pasada(antes, ahora, hora):
    """True si la hora diaria cae en (antes, ahora]: se lanza una sola vez al cruzarla
    y no se recupera la de un día en que el vigilante no estaba en marcha."""
    for dia in {antes.date(), ahora.date()}:
        if antes < dt.datetime.combine(dia, hora) <= ahora:
            return True
    return False


class Vigilante:
    def __init__(self, app_db, hora, lanzar, ocupado=lambda: False, shelf=SHELF,
                 reloj=dt.datetime.now):
        self.app_db, self.hora_conf, self.shelf = app_db, hora, shelf
        self.lanzar, self.ocupado, self.reloj = lanzar, ocupado, reloj
        self.vistos = None      # libros de la estantería en la última comprobación
        self.hora = None        # hora diaria en uso
        self.antes = None       # momento de la última comprobación

    def hora_diaria(self):
        if self.hora_conf != CALIBRE_WEB:
            return leer_hora(self.hora_conf)
        try:
            hora = hora_calibre_web(self.app_db)
        except (sqlite3.Error, ValueError) as e:
            if self.hora is None:
                log('no se pudo leer la hora de Calibre-Web (%s)' % e)
            return self.hora    # se mantiene la última que se leyó
        if hora != self.hora:
            log('pasada diaria a las %s (hora de las tareas programadas de Calibre-Web)'
                % hora.strftime('%H:%M'))
        return hora

    def comprobar(self):
        """Una comprobación. Devuelve el motivo si lanza una pasada, si no None."""
        ahora = self.reloj()
        antes, self.antes = self.antes or ahora, ahora
        self.hora = self.hora_diaria()
        try:
            actuales = libros_estanteria(self.app_db, self.shelf)
        except sqlite3.Error as e:
            log('no se pudo leer la estantería «%s»: %s' % (self.shelf, e))
            return None
        if self.vistos is None:     # al arrancar, lo que ya hay no cuenta como nuevo
            self.vistos = actuales
        diaria = self.hora is not None and toca_pasada(antes, ahora, self.hora)
        if self.ocupado():
            # una pasada en marcha: lo que se añada ahora se verá al terminar
            if diaria:
                log('pasada diaria omitida: ya hay una en marcha')
            return None
        nuevos = sorted(actuales - self.vistos)
        self.vistos = actuales
        if nuevos:
            motivo = 'libro%s nuevo%s en la estantería: %s' % (
                's' if len(nuevos) > 1 else '', 's' if len(nuevos) > 1 else '',
                ', '.join(map(str, nuevos)))
        elif diaria:
            motivo = 'pasada diaria de las %s' % self.hora.strftime('%H:%M')
        else:
            return None
        log('%s: lanzando la traducción' % motivo)
        if diaria and nuevos:
            log('(cubre también la pasada diaria de las %s)' % self.hora.strftime('%H:%M'))
        self.lanzar()
        # con --ejecutar la pasada acaba de terminar: si la hora diaria cayó mientras
        # tanto, no se lanza otra; lo que se añadió mientras, se ve en la siguiente
        self.antes = max(ahora, self.reloj())
        return motivo


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    modo = ap.add_mutually_exclusive_group(required=True)
    modo.add_argument('--unidad', help='unidad de systemd que hace la pasada')
    modo.add_argument('--ejecutar', help='comando que hace la pasada')
    ap.add_argument('--cada', type=int, default=int(os.environ.get('TRADUCTOR_VIGILAR', '30')),
                    help='segundos entre comprobaciones (TRADUCTOR_VIGILAR, 30 por defecto)')
    ap.add_argument('--hora', default=os.environ.get('TRADUCTOR_HORA', '22:00'),
                    help='HH:MM de la pasada diaria, o calibre-web para usar la de sus '
                         'tareas programadas (TRADUCTOR_HORA)')
    ap.add_argument('--app-db', default=APP_DB)
    a = ap.parse_args()

    if a.hora != CALIBRE_WEB and leer_hora(a.hora) is None:
        log("TRADUCTOR_HORA no válida: '%s' (HH:MM o calibre-web)" % a.hora)
        return 2
    if a.cada < 5:
        log('TRADUCTOR_VIGILAR no válido: %d (mínimo 5 segundos)' % a.cada)
        return 2

    if a.unidad:
        def lanzar():
            subprocess.run(['systemctl', 'start', '--no-block', a.unidad], check=False)

        def ocupado():
            r = subprocess.run(['systemctl', 'is-active', '--quiet', a.unidad], check=False)
            return r.returncode == 0
    else:
        cmd = shlex.split(a.ejecutar)

        def lanzar():
            rc = subprocess.run(cmd, check=False).returncode
            log('=== fin de la pasada (código %d) ===' % rc)

        def ocupado():
            return False

    v = Vigilante(a.app_db, a.hora, lanzar, ocupado)
    log('vigilando la estantería «%s» cada %d s' % (SHELF, a.cada))
    if a.hora != CALIBRE_WEB:
        log('pasada diaria a las %s' % a.hora)
    while True:
        v.comprobar()
        time.sleep(a.cada)


if __name__ == '__main__':
    sys.exit(main())
