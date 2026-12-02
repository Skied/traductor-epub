"""Pruebas de las etiquetas neutras: el formato (cursiva, negrita, saltos de línea) se
conserva, y si el motor lo estropea se traduce como antes, sin formato.

    python3 -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_motores import cargar, Respuesta  # noqa: E402

XHTML = 'http://www.w3.org/1999/xhtml'


def p(fragmento):
    return etree.fromstring('<p xmlns="%s">%s</p>' % (XHTML, fragmento))


class IdaYVuelta(unittest.TestCase):
    def setUp(self):
        self.t = cargar()

    def test_neutras_sin_atributos(self):
        texto, mapa = self.t.inner_neutro(p('She <span class="c1">never</span> ran.<br/>Then <i>he</i> came.'))
        self.assertEqual(texto, 'She <x1>never</x1> ran.<x2/>Then <x3>he</x3> came.')
        self.assertEqual(mapa[1], ('<span class="c1">', '</span>'))
        self.assertEqual(mapa[2], ('<br/>',))

    def test_sin_etiquetas_queda_igual_que_antes(self):
        el = p('Just text &amp; more.')
        self.assertEqual(self.t.inner_neutro(el)[0], self.t.inner_html(el)[0])   # la caché vale

    def test_restaurar(self):
        texto, mapa = self.t.inner_neutro(p('She <span class="c1">never</span> ran.<br/>End.'))
        traducido = 'Ella <x1>nunca</x1> corrió.<x2/>Fin.'
        self.assertEqual(self.t.restaurar_neutro(traducido, mapa),
                         'Ella <span class="c1">nunca</span> corrió.<br/>Fin.')
        # el motor movió la etiqueta: se acepta mientras esté completa y en orden
        self.assertIsNotNone(self.t.restaurar_neutro('Ella nunca <x1>corrió</x1>.<x2/>Fin.', mapa))
        # vacía escrita como par: también vale
        self.assertIsNotNone(self.t.restaurar_neutro('Ella <x1>nunca</x1> corrió.<x2></x2>Fin.', mapa))

    def test_restaurar_falla_si_falta_o_sobra(self):
        _, mapa = self.t.inner_neutro(p('She <i>never</i> ran.<br/>End.'))
        for malo in ['Ella nunca corrió.<x2/>Fin.',                 # falta x1
                     'Ella <x1>nunca</x1> corrió. Fin.',             # falta x2
                     'Ella </x1>nunca<x1> corrió.<x2/>Fin.',          # desordenada
                     'Ella <x1>nunca</x1> <x1>corrió</x1>.<x2/>Fin.',  # duplicada
                     'Ella <x1>nunca</x1> corrió.<x2/><x9/>Fin.']:   # inventada
            self.assertIsNone(self.t.restaurar_neutro(malo, mapa), malo)


class EnElLibro(unittest.TestCase):
    def traducir(self, responder):
        tmp = Path(tempfile.mkdtemp())
        t = cargar(TRADUCTOR_MOTORES='edge', TRADUCTOR_USAR_RESPALDO='0', TRADUCTOR_PERSONAJES='0')
        t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0
        tr = t.Translator(tmp / 'cache.json')
        x = ('<html xmlns="%s"><body><p>She <em class="t">never</em> ran.<br/>The end.</p>'
             '<p>Plain line.</p></body></html>' % XHTML).encode()
        enviados = []

        def edge(req, timeout=None):
            textos = json.loads(req.data)
            enviados.extend(textos)
            return Respuesta(json.dumps([{'translations': [{'text': responder(s)}]} for s in textos]).encode())

        with mock.patch.object(t.urllib.request, 'urlopen', edge):
            out = t.translate_xhtml(x, tr).decode()
        return t, out, enviados

    def test_conserva_la_cursiva(self):
        t, out, enviados = self.traducir(lambda s: s.replace('She', 'Ella').replace('never', 'nunca')
                                         .replace('ran', 'corrió').replace('The end', 'Fin'))
        self.assertIn('Ella <em class="t">nunca</em> corrió.<br/>Fin.', out)
        self.assertIn('<x1>', enviados[0])                       # Edge recibió etiquetas neutras
        self.assertNotIn('class', enviados[0])                   # sin atributos que traducir
        self.assertEqual(t.FORMATO['conservado'], 1)

    def test_si_el_motor_pierde_una_etiqueta_se_traduce_como_antes(self):
        def edge(s):
            s = s.replace('She', 'Ella').replace('never', 'nunca').replace('The end', 'Fin')
            return s.replace('<x1>', '').replace('</x1>', '')     # pierde la cursiva
        t, out, enviados = self.traducir(edge)
        self.assertIn('Ella nunca ran.<br/>Fin.', out)            # plan B: sin formato, pero completo
        self.assertTrue(any('' in s for s in enviados))     # segunda vuelta, con marcadores
        self.assertEqual(t.FORMATO['perdido'], 1)


if __name__ == '__main__':
    unittest.main()
