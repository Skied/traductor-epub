"""Pruebas de la miniweb (servidor real en un puerto libre, sin navegador).

    python3 -m unittest discover -s tests -v
"""
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))
import fichas  # noqa: E402
import web  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_personajes import TERCERA  # noqa: E402
import personajes  # noqa: E402


class SinRedireccion(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Miniweb(unittest.TestCase):
    def setUp(self):
        self.ruta = Path(tempfile.mkdtemp()) / 'personajes.db'
        c = fichas.abrir(self.ruta)
        self.amb = fichas.guardar_analisis(c, 'calibre:u:1', 'Primer libro', 'La Saga', '1', 'en',
                                           personajes.analizar(TERCERA))
        fichas.guardar_analisis(c, 'calibre:u:2', 'Segundo libro', 'La Saga', '2', 'en',
                                dict(personajes.analizar(TERCERA),
                                     capitulos={'c1.xhtml': 'Elena', 'c2.xhtml': 'Marcus'}))
        c.close()
        self.srv = web.servidor(web.Miniweb(str(self.ruta)), '127.0.0.1', 0)
        self.base = 'http://127.0.0.1:%d' % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def pedir(self, ruta, datos=None):
        req = urllib.request.Request(self.base + ruta, data=urllib.parse.urlencode(datos, doseq=True).encode()
                                     if datos is not None else None)
        abridor = urllib.request.build_opener(SinRedireccion)
        try:
            with abridor.open(req, timeout=10) as r:
                return r.status, r.read().decode(), dict(r.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(), dict(e.headers)

    def formulario(self):
        """Los campos que enviaría el navegador tal como están en la página."""
        _, html_, _ = self.pedir('/ficha?a=' + urllib.parse.quote(self.amb))
        datos = {}
        for m in re.finditer(r'<input type="(?:hidden|text)" name="([^"]+)" value="([^"]*)"', html_):
            datos[m.group(1)] = web.html.unescape(m.group(2))
        for m in re.finditer(r'<input type="checkbox" name="([^"]+)" checked', html_):
            datos[m.group(1)] = 'on'                       # las desmarcadas no se envían
        for m in re.finditer(r'<select name="([^"]+)">(.*?)</select>', html_, re.S):
            sel = re.search(r'<option value="([^"]*)" selected', m.group(2))
            datos[web.html.unescape(m.group(1))] = web.html.unescape(sel.group(1)) if sel else ''
        return datos, html_

    def ficha(self):
        c = fichas.abrir(self.ruta)
        try:
            return fichas.ficha_ambito(c, self.amb)
        finally:
            c.close()

    def id_de(self, nombre):
        return next(p['id'] for p in self.ficha()['personajes'] if p['nombre'] == nombre)

    def test_portada_sin_login(self):
        estado, html_, _ = self.pedir('/')
        self.assertEqual(estado, 200)
        self.assertIn('La Saga', html_)
        self.assertNotIn('/salir', html_)

    def test_ficha_con_modo_sin_spoilers(self):
        estado, html_, cab = self.pedir('/ficha?a=' + urllib.parse.quote(self.amb))
        self.assertEqual(estado, 200)
        self.assertIn('data-spoiler', html_)            # la lista se oculta con el modo sin spoilers
        self.assertIn('Mostrar personajes', html_)
        self.assertIn('Narrador de cada capítulo', html_)
        self.assertEqual(cab.get('X-Frame-Options'), 'DENY')

    def test_columnas(self):
        datos, html_ = self.formulario()
        self.assertIn('<th>Nombre traducido</th>', html_)
        self.assertIn('<th>Es personaje</th>', html_)
        self.assertIn('>indefinido</option>', html_)
        self.assertNotIn('>desconocido</option>', html_)
        marcus = self.id_de('Marcus')
        self.assertEqual(datos['p%d_traduccion' % marcus], 'Marcus')     # relleno con el mismo nombre
        self.assertEqual(datos['p%d_personaje' % marcus], 'on')          # interruptor marcado = sí
        self.assertIn('class="interruptor"', html_)

    def test_guardar_sin_tocar_nada_no_cambia_nada(self):
        datos, _ = self.formulario()
        estado, _, cab = self.pedir('/ficha', datos)
        self.assertEqual(estado, 303)
        self.assertTrue(cab['Location'].endswith('&ok=0'))

    def test_corregir_personaje_narrador_y_capitulo(self):
        datos, _ = self.formulario()
        marcus, mom = self.id_de('Marcus'), self.id_de('Mom')
        datos['p%d_genero' % marcus] = 'femenino'
        datos['p%d_traduccion' % marcus] = 'Marco'
        del datos['p%d_personaje' % mom]                                  # desmarcado = no es personaje
        datos['n_persona'], datos['n_genero'] = 'primera', 'femenino'
        datos['cap|calibre:u:2|c2.xhtml'] = 'Elena'
        estado, _, cab = self.pedir('/ficha', datos)
        self.assertEqual(estado, 303)
        self.assertTrue(cab['Location'].endswith('&ok=4'))
        f = self.ficha()
        p = {x['nombre']: x for x in f['personajes']}
        self.assertEqual((p['Marcus']['genero'], p['Marcus']['traducir'], p['Marcus']['traduccion'],
                          p['Marcus']['origen']), ('femenino', 1, 'Marco', 'usuario'))
        self.assertEqual(p['Mom']['ignorar'], 1)
        self.assertEqual(p['Elena']['origen'], 'auto')                     # no se tocó
        self.assertEqual((f['narrador']['persona'], f['narrador']['genero']), ('primera', 'femenino'))
        cap = {x['archivo']: x for x in f['libros'][1]['capitulos']}
        self.assertEqual((cap['c2.xhtml']['narrador'], cap['c2.xhtml']['origen']), ('Elena', 'usuario'))
        # lo marcado como «no es un personaje» no se usa al traducir
        c = fichas.abrir(self.ruta)
        self.assertNotIn('Mom', {x['nombre'] for x in fichas.ficha(c, 'calibre:u:1', 'La Saga')['personajes']})
        c.close()

    def test_volver_a_dejar_el_nombre_quita_la_traduccion(self):
        marcus = self.id_de('Marcus')
        datos, _ = self.formulario()
        datos['p%d_traduccion' % marcus] = 'Marco'
        self.pedir('/ficha', datos)
        datos, _ = self.formulario()
        self.assertEqual(datos['p%d_traduccion' % marcus], 'Marco')
        datos['p%d_traduccion' % marcus] = ''                               # vacío = el mismo nombre
        self.pedir('/ficha', datos)
        p = {x['nombre']: x for x in self.ficha()['personajes']}['Marcus']
        self.assertEqual((p['traducir'], p['traduccion']), (0, None))

    def test_rechaza_formularios_de_otra_pagina(self):
        datos, _ = self.formulario()
        datos['csrf'] = 'inventado'
        self.assertEqual(self.pedir('/ficha', datos)[0], 403)

    def test_escapa_el_html(self):
        c = fichas.abrir(self.ruta)
        fichas.corregir_personaje(c, self.amb, '<script>alert(1)</script>', genero='femenino')
        c.close()
        _, html_, _ = self.pedir('/ficha?a=' + urllib.parse.quote(self.amb))
        self.assertNotIn('<script>alert(1)', html_)
        self.assertIn('&lt;script&gt;', html_)

    def test_ficha_que_no_existe(self):
        self.assertEqual(self.pedir('/ficha?a=serie:nada')[0], 404)


if __name__ == '__main__':
    unittest.main()
