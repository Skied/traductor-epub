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
    def traducir(self, responder, x=None):
        tmp = Path(tempfile.mkdtemp())
        t = cargar(TRADUCTOR_MOTORES='edge', TRADUCTOR_USAR_RESPALDO='0', TRADUCTOR_PERSONAJES='0')
        t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0
        tr = t.Translator(tmp / 'cache.json')
        x = x or ('<html xmlns="%s"><body><p>She <em class="t">never</em> ran.<br/>The end.</p>'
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



CAP = '<span class="cap">%s</span>'
COMILLA = '<span class="cap">“</span><span class="q"><span class="cap">%s</span></span>'


class Capitular(unittest.TestCase):
    """La letra capitular («<span>W</span>hen») no puede llegar al motor partida en dos:
    salían cosas como «Tsaca», «VAlentin», «P. aris» o «CuandoSylvan» (Shear Instinct)."""

    def setUp(self):
        self.t = cargar()

    def quitar(self, fragmento, vocab=None):
        texto, _ = self.t.inner_neutro(p(fragmento))
        return self.t.quitar_capitular(texto, vocab)

    def test_pega_la_letra_a_su_palabra(self):
        self.assertEqual(self.quitar(CAP % 'W' + 'hen Sylvan finds me.'),
                         ('When Sylvan finds me.', ('<x1>', '</x1>')))
        self.assertEqual(self.quitar(CAP % 'I' + '’m so warm.')[0], 'I’m so warm.')
        self.assertEqual(self.quitar(COMILLA % 'S' + 'he barked?”'),
                         ('<x1>“</x1>She barked?”', ('<x2><x3>', '</x3></x2>')))

    def test_capitular_que_es_una_palabra_entera(self):
        # el libro no pone espacio: «<span>I</span>never realised»
        vocab = self.t.vocabulario('Inever realised. I never knew. It is what it is. A man.')
        self.assertEqual(self.quitar(CAP % 'I' + 'never realised.', vocab)[0], 'I never realised.')
        self.assertEqual(self.quitar(CAP % 'I' + 't is late.', vocab)[0], 'It is late.')
        # «A» va sola en el capítulo, pero «anyone» no se parte
        vocab = self.t.vocabulario('A man. Anyone else? Not anyone.')
        self.assertEqual(self.quitar(CAP % 'A' + 'nyone else?', vocab)[0], 'Anyone else?')
        # «she» y «he»: la «S» nunca va sola, no se parte aunque «he» sea más frecuente
        vocab = self.t.vocabulario('he he he she')
        self.assertEqual(self.quitar(CAP % 'S' + 'he ran.', vocab)[0], 'She ran.')
        # «t» suelta de «T-shirt» y «his» más frecuente que «this»: sigue siendo «This»
        vocab = self.t.vocabulario('This man. T-shirt, t-shirt. This is his, his, his.')
        self.assertEqual(self.quitar(CAP % 'T' + 'his man.', vocab)[0], 'This man.')

    def test_no_toca_lo_que_no_es_capitular(self):
        for frag in ['<i>Never</i> again.', 'She <i>n</i>ever.', '<b>A</b> man came.',
                     'Plain text.']:
            texto, _ = self.t.inner_neutro(p(frag))
            self.assertEqual(self.t.quitar_capitular(texto), (texto, None), frag)

    def test_poner_capitular(self):
        cap = ('<x2><x3>', '</x3></x2>')
        # el «¿» va dentro: la capitular flota a la izquierda y fuera se vería «E¿s que»
        self.assertEqual(self.t.poner_capitular('<x1>"</x1>¿Es que ladró?', cap),
                         '<x1>"</x1><x2><x3>¿E</x3></x2>s que ladró?')
        self.assertEqual(self.t.poner_capitular('¡REVEA!', ('<x1>', '</x1>')), '<x1>¡R</x1>EVEA!')
        self.assertEqual(self.t.poner_capitular('"¿Qué hace?', ('<x1>', '</x1>')), '<x1>"¿Q</x1>ué hace?')
        self.assertEqual(self.t.poner_capitular('Cuando Sylvan', ('<x1>', '</x1>')),
                         '<x1>C</x1>uando Sylvan')

    def test_en_el_libro(self):
        x = ('<html xmlns="%s"><body><p>%shen Sylvan finds me.</p><p>%snever realised.</p>'
             '<p>%she barked?” Luc repeats.</p><p>I never knew.</p></body></html>'
             % (XHTML, CAP % 'W', CAP % 'I', COMILLA % 'S')).encode()
        frases = {'When Sylvan finds me.': 'Cuando Sylvan me encuentra.',
                  'I never realised.': 'Nunca me di cuenta.',
                  '<x1>“</x1>She barked?” Luc repeats.': '<x1>"</x1>¿Ella ladró?", repite Luc.',
                  'I never knew.': 'Nunca lo supe.'}
        t, out, enviados = EnElLibro.traducir(self, lambda s: frases.get(s, s), x)
        self.assertEqual(sorted(enviados), sorted(frases))
        self.assertIn('<span class="cap">C</span>uando Sylvan me encuentra.', out)
        self.assertIn('<span class="cap">N</span>unca me di cuenta.', out)
        self.assertIn('<span class="cap">"</span><span class="q"><span class="cap">¿E</span></span>lla ladró?"', out)
        self.assertEqual(t.FORMATO['perdido'], 0)


if __name__ == '__main__':
    unittest.main()
