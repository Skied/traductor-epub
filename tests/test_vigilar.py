"""Pruebas del vigilante de la estantería (vigilar.py).

    python3 -m unittest discover -s tests -v
"""
import datetime as dt
import io
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))
import vigilar  # noqa: E402

SHELF = 'Libros pendientes de traducir'


class Reloj:
    def __init__(self, inicio):
        self.t = inicio

    def __call__(self):
        return self.t

    def avanza(self, **kw):
        self.t += dt.timedelta(**kw)


class TestVigilante(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / 'app.db')
        c = sqlite3.connect(self.db)
        c.executescript('''
            CREATE TABLE shelf (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE book_shelf_link (id INTEGER PRIMARY KEY, book_id INTEGER, shelf INTEGER,
                                          "order" INTEGER);
            CREATE TABLE settings (schedule_start_time INTEGER);
            INSERT INTO shelf VALUES (1, 'Libros pendientes de traducir'), (2, 'Otra');
            INSERT INTO settings VALUES (4);
        ''')
        c.commit()
        c.close()
        self.lanzadas = 0
        self.activa = False
        self.reloj = Reloj(dt.datetime(2026, 12, 13, 15, 0))

    def tearDown(self):
        self.tmp.cleanup()

    def sql(self, q, *args):
        c = sqlite3.connect(self.db)
        c.execute(q, args)
        c.commit()
        c.close()

    def poner(self, book_id, shelf=1):
        self.sql('INSERT INTO book_shelf_link (book_id, shelf) VALUES (?, ?)', book_id, shelf)

    def quitar(self, book_id):
        self.sql('DELETE FROM book_shelf_link WHERE book_id = ?', book_id)

    def vigilante(self, hora='calibre-web'):
        def lanzar():
            self.lanzadas += 1
        return vigilar.Vigilante(self.db, hora, lanzar, lambda: self.activa, SHELF, self.reloj)

    def comprobar(self, v, **avance):
        self.reloj.avanza(**(avance or {'seconds': 30}))
        with redirect_stdout(io.StringIO()):
            return v.comprobar()

    def test_libro_nuevo_lanza_la_pasada(self):
        self.poner(100)                      # ya estaba al arrancar (p. ej. solo en PDF)
        v = self.vigilante()
        self.assertIsNone(self.comprobar(v))
        self.poner(7)
        self.assertIn('7', self.comprobar(v))
        self.assertEqual(self.lanzadas, 1)
        self.assertIsNone(self.comprobar(v))  # sigue ahí (falló o se cortó): no se repite
        self.assertEqual(self.lanzadas, 1)

    def test_otra_estanteria_no_cuenta(self):
        v = self.vigilante()
        self.comprobar(v)
        self.poner(7, shelf=2)
        self.assertIsNone(self.comprobar(v))

    def test_volver_a_ponerlo_lo_lanza_otra_vez(self):
        v = self.vigilante()
        self.comprobar(v)
        self.poner(7)
        self.comprobar(v)
        self.quitar(7)
        self.comprobar(v)
        self.poner(7)
        self.assertIsNotNone(self.comprobar(v))
        self.assertEqual(self.lanzadas, 2)

    def test_lo_que_se_anade_durante_una_pasada_se_lanza_al_terminar(self):
        v = self.vigilante()
        self.comprobar(v)
        self.activa = True
        self.poner(7)
        self.assertIsNone(self.comprobar(v))
        self.activa = False
        self.assertIsNotNone(self.comprobar(v))
        self.assertEqual(self.lanzadas, 1)

    def test_pasada_diaria_con_la_hora_de_calibre_web(self):
        self.reloj.t = dt.datetime(2026, 12, 13, 3, 59)
        v = self.vigilante()
        self.assertIsNone(self.comprobar(v, seconds=30))
        self.assertIn('04:00', self.comprobar(v, seconds=30))   # cruza las 04:00
        self.assertIsNone(self.comprobar(v, seconds=30))        # una sola vez
        self.assertEqual(self.lanzadas, 1)

    def test_cambiar_la_hora_en_calibre_web(self):
        self.reloj.t = dt.datetime(2026, 12, 13, 4, 30)
        v = self.vigilante()
        self.comprobar(v)
        self.sql('UPDATE settings SET schedule_start_time = 5')
        self.assertIn('05:00', self.comprobar(v, minutes=31))
        self.assertEqual(self.lanzadas, 1)

    def test_al_arrancar_no_recupera_la_pasada_del_dia(self):
        self.reloj.t = dt.datetime(2026, 12, 13, 10, 0)   # las 04:00 ya pasaron
        self.poner(100)
        v = self.vigilante()
        self.assertIsNone(self.comprobar(v))
        self.assertEqual(self.lanzadas, 0)

    def test_hora_fija(self):
        self.reloj.t = dt.datetime(2026, 12, 13, 21, 59, 50)
        v = self.vigilante('22:00')
        self.comprobar(v, seconds=1)
        self.assertIn('22:00', self.comprobar(v, seconds=30))

    def test_cruza_medianoche(self):
        self.sql('UPDATE settings SET schedule_start_time = 0')
        self.reloj.t = dt.datetime(2026, 12, 13, 23, 59, 50)
        v = self.vigilante()
        self.comprobar(v, seconds=1)
        self.assertIn('00:00', self.comprobar(v, seconds=30))

    def test_diaria_ocupada_se_omite(self):
        self.reloj.t = dt.datetime(2026, 12, 13, 3, 59, 50)
        v = self.vigilante()
        self.comprobar(v, seconds=1)
        self.activa = True
        self.assertIsNone(self.comprobar(v, seconds=30))
        self.activa = False
        self.assertIsNone(self.comprobar(v, seconds=30))
        self.assertEqual(self.lanzadas, 0)

    def test_pasada_larga_no_dispara_la_diaria_al_terminar(self):
        # con --ejecutar la pasada bloquea: si la hora diaria cae mientras, no se repite
        self.reloj.t = dt.datetime(2026, 12, 13, 2, 0)
        v = self.vigilante()
        self.comprobar(v)
        self.poner(7)

        def lanzar_larga():
            self.lanzadas += 1
            self.reloj.avanza(hours=3)        # termina a las 05:00
        v.lanzar = lanzar_larga
        self.comprobar(v)
        self.assertIsNone(self.comprobar(v))
        self.assertEqual(self.lanzadas, 1)

    def test_leer_hora(self):
        self.assertEqual(vigilar.leer_hora('22:00'), dt.time(22, 0))
        self.assertEqual(vigilar.leer_hora(' 7:05 '), dt.time(7, 5))
        self.assertIsNone(vigilar.leer_hora('25:00'))
        self.assertIsNone(vigilar.leer_hora('calibre-web'))


if __name__ == '__main__':
    unittest.main()
