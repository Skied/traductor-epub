"""Fuentes incrustadas recortadas al inglés: sin «Í» ni «Ú» el lector pinta «I´ndice».

    python3 -m unittest discover -s tests -v
"""
import io
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_motores import cargar, Respuesta  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))
import fuentes  # noqa: E402


def fuente(letras):
    """TrueType mínima: solo la tabla cmap (formato 4), con un glifo por letra."""
    codigos = sorted(ord(c) for c in letras) + [0xFFFF]
    segs = len(codigos)
    sub = struct.pack('>7H', 4, 16 + 8 * segs, 0, 2 * segs, 0, 0, 0)
    sub += struct.pack('>%dH' % segs, *codigos) + b'\0\0'
    sub += struct.pack('>%dH' % segs, *codigos)
    sub += struct.pack('>%dh' % segs, *[(i + 1 - c) if c != 0xFFFF else 1 for i, c in enumerate(codigos)])
    sub += struct.pack('>%dH' % segs, *[0] * segs)
    cmap = struct.pack('>HHHHI', 0, 1, 3, 1, 12) + sub
    return b'\x00\x01\x00\x00' + struct.pack('>HHHH', 1, 16, 0, 0) + \
        struct.pack('>4sIII', b'cmap', 0, 28, len(cmap)) + cmap


INGLES = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZí́'


class Fuentes(unittest.TestCase):
    def test_cmap(self):
        self.assertEqual(fuentes.cmap(fuente('Abí')), {ord('A'), ord('b'), ord('í')})
        self.assertIsNone(fuentes.cmap(b'wOFF....'))             # woff, ofuscada...: no se toca

    def test_incompletas_solo_por_letras(self):
        fs = {'a.ttf': fuente(INGLES), 'b.ttf': fuente(INGLES + 'ÁÉÍÓÚÑÜáéóúñü')}
        self.assertEqual(fuentes.incompletas(fs, set('Í«»')), {'a.ttf': 'Í'})
        self.assertEqual(fuentes.incompletas(fs, set('«»¿')), {})

    def test_quitar_font_face(self):
        css = ('@font-face { font-family: Georgia; src: url(../fonts/g.ttf); }\n'
               '@font-face { font-family: Play; src: url("../fonts/p.ttf"); }\n'
               'p { font-family: Georgia, serif; }')
        nuevo = fuentes.quitar_font_face(css, 'OEBPS/css/estilo.css', {'OEBPS/fonts/g.ttf': 'Í'})
        self.assertNotIn('g.ttf', nuevo)
        self.assertIn('p.ttf', nuevo)
        self.assertIn('p { font-family: Georgia, serif; }', nuevo)   # el estilo se queda

    def test_sustitutas_de_serie(self):
        tip = Path(__file__).resolve().parent.parent / 'traductor' / 'tipografias'
        for carpeta, nombres in [('con-remates', ['Literata-Regular.ttf', 'Literata-Italic.ttf',
                                                  'Literata-Bold.ttf', 'Literata-BoldItalic.ttf']),
                                 ('sin-remates', ['SourceSans3-Regular.ttf', 'SourceSans3-It.ttf',
                                                  'SourceSans3-Bold.ttf', 'SourceSans3-BoldIt.ttf'])]:
            d = fuentes.sustitutas(tip / carpeta)
            self.assertEqual({k: v[0] for k, v in d.items()},
                             dict(zip([(False, False), (False, True), (True, False), (True, True)], nombres)))
            for _, data in d.values():                           # tienen todo el español
                self.assertFalse(set(map(ord, 'ÁÉÍÓÚÑÜáéíóúñü¿¡«»')) - fuentes.cmap(data))
        self.assertEqual(fuentes.elegir({(False, False): 1, (False, True): 1}, True, True), (False, True))
        self.assertEqual(fuentes.sustitutas('/no/existe'), {})

    def test_sin_remates(self):
        def con_os2(clase, panose):
            os2 = bytearray(96)
            os2[30], os2[32:42] = clase, bytes(panose)
            return (b'\x00\x01\x00\x00' + struct.pack('>HHHH', 1, 16, 0, 0)
                    + struct.pack('>4sIII', b'OS/2', 0, 28, len(os2)) + bytes(os2))
        self.assertTrue(fuentes.sin_remates(con_os2(8, [2, 15, 7, 2, 3, 4, 4, 3, 2, 4])))    # Calibri
        self.assertTrue(fuentes.sin_remates(con_os2(0, [2, 11, 0, 4, 2, 2, 2, 2, 2, 4])))    # Aptos
        self.assertFalse(fuentes.sin_remates(con_os2(4, [2, 4, 5, 2, 5, 4, 5, 2, 3, 3])))   # Georgia
        self.assertIsNone(fuentes.sin_remates(con_os2(0, [0] * 10)))                         # no lo dice
        self.assertIsNone(fuentes.sin_remates(fuente('abc')))                                # sin OS/2
        # si la fuente no lo dice, por el nombre de la familia
        self.assertEqual(fuentes.tipo_regla('@font-face { font-family: Play; }', None), fuentes.SIN)
        self.assertEqual(fuentes.tipo_regla('@font-face { font-family: "Open Sans"; }', None), fuentes.SIN)
        self.assertEqual(fuentes.tipo_regla('@font-face { font-family: Georgia; }', None), fuentes.CON)
        self.assertEqual(fuentes.tipo_regla('@font-face { font-family: Playfair Display; }', None), fuentes.CON)
        self.assertEqual(fuentes.tipo_regla('@font-face { font-family: Play; }', False), fuentes.CON)

    def test_cambiar_font_face(self):
        css = ('@font-face { font-family: G; font-weight: bold; src: local(G), url(../f/g.ttf) format("truetype"); }\n'
               '@font-face { font-family: Play; font-style: italic; src: url(../f/p.ttf); }\n'
               '@font-face { font-family: V; src: url(../f/v.ttf); }\n'
               '@font-face { font-family: M; src: url(../f/m.ttf); }')
        opciones = {fuentes.CON: {(False, False): 'OEBPS/t/R.ttf', (True, False): 'OEBPS/t/B.ttf'},
                    fuentes.SIN: {(False, False): 'OEBPS/t/SR.ttf', (False, True): 'OEBPS/t/SI.ttf'}}
        cambios = {'OEBPS/f/g.ttf': (False, False, False),
                   'OEBPS/f/p.ttf': (False, False, None),    # recorte de Word: no dice nada
                   'OEBPS/f/v.ttf': (False, False, True),
                   'OEBPS/f/m.ttf': None}                     # de ancho fijo
        usadas = set()
        nuevo = fuentes.cambiar_font_face(css, 'OEBPS/css/e.css', cambios, opciones, usadas)
        self.assertEqual(nuevo, '@font-face { font-family: G; font-weight: bold; src: url("../t/B.ttf"); }\n'
                                '@font-face { font-family: Play; font-style: italic; src: url("../t/SI.ttf"); }\n'
                                '@font-face { font-family: V; src: url("../t/SR.ttf"); }\n')
        self.assertEqual(usadas, {(fuentes.CON, (True, False)), (fuentes.SIN, (False, True)),
                                  (fuentes.SIN, (False, False))})
        # sin sustitutas sin remates: se usa la otra
        nuevo = fuentes.cambiar_font_face(css, 'OEBPS/css/e.css', cambios,
                                          {fuentes.CON: opciones[fuentes.CON]})
        self.assertIn('font-family: V; src: url("../t/R.ttf")', nuevo)

    def libro(self, **env):
        t = cargar(TRADUCTOR_MOTORES='edge', TRADUCTOR_USAR_RESPALDO='0', TRADUCTOR_PERSONAJES='0', **env)
        t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0
        tmp = Path(tempfile.mkdtemp())
        src, dst = tmp / 'en.epub', tmp / 'es.epub'
        opf = ('<package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata/><manifest>'
               '<item id="c" href="c.xhtml" media-type="application/xhtml+xml"/>'
               '<item id="s" href="s.css" media-type="text/css"/>'
               '<item id="f" href="f.ttf" media-type="application/x-font-truetype"/>'
               '<item id="g" href="g.ttf" media-type="application/x-font-truetype"/>'
               '<item id="h" href="h.ttf" media-type="application/x-font-truetype"/>'
               '</manifest><spine><itemref idref="c"/></spine></package>')
        css = ('@font-face { font-family: A; src: url(f.ttf); }\n'
               '@font-face { font-family: B; src: url(g.ttf); }\n'
               '@font-face { font-family: Verdana; src: url(h.ttf); }\nbody { font-family: A; }')
        with zipfile.ZipFile(src, 'w') as z:
            z.writestr('mimetype', 'application/epub+zip')
            z.writestr('META-INF/container.xml',
                       '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                       '<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
            z.writestr('OEBPS/content.opf', opf)
            z.writestr('OEBPS/c.xhtml', '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                       '<h1>Contents</h1><p>The end.</p></body></html>')
            z.writestr('OEBPS/s.css', css)
            z.writestr('OEBPS/f.ttf', fuente(INGLES))
            z.writestr('OEBPS/g.ttf', fuente(INGLES + 'ÍÚ'))
            z.writestr('OEBPS/h.ttf', fuente(INGLES))
        frases = {'Contents': 'Índice', 'The end.': 'Fin.'}

        def edge(req, timeout=None):
            return Respuesta(json.dumps([{'translations': [{'text': frases.get(s, s)}]}
                                         for s in json.loads(req.data)]).encode())
        with mock.patch.object(t.urllib.request, 'urlopen', edge):
            t.translate_epub(src, dst, t.Translator(tmp / 'cache.json'))
        z = zipfile.ZipFile(dst)
        self.assertIn('Índice', z.read('OEBPS/c.xhtml').decode())
        self.assertEqual(z.read('OEBPS/f.ttf'), fuente(INGLES))          # el archivo se queda
        return z, z.read('OEBPS/s.css').decode()

    def test_en_el_libro_con_sustitutas(self):
        z, css = self.libro()
        self.assertIn('font-family: A; src: url("tipografias/con-remates/Literata-Regular.ttf")', css)
        self.assertIn('font-family: Verdana; src: url("tipografias/sin-remates/SourceSans3-Regular.ttf")', css)
        self.assertIn('url(g.ttf)', css)                                 # tiene «Í»: se queda
        self.assertIn('body { font-family: A; }', css)
        nuevas = sorted(n for n in z.namelist() if 'tipografias' in n)   # solo lo que se usa
        self.assertEqual(nuevas, ['OEBPS/tipografias/con-remates/Literata-Regular.ttf',
                                  'OEBPS/tipografias/sin-remates/SourceSans3-Regular.ttf'])
        opf = z.read('OEBPS/content.opf').decode()
        self.assertIn('href="tipografias/con-remates/Literata-Regular.ttf"', opf)
        self.assertIn('href="tipografias/sin-remates/SourceSans3-Regular.ttf"', opf)
        self.assertEqual(len(z.namelist()), len(set(z.namelist())))

    def test_en_el_libro_sin_la_de_sin_remates(self):
        z, css = self.libro(TRADUCTOR_FUENTES_SIN_REMATES='no')
        self.assertIn('font-family: Verdana; src: url("tipografias/con-remates/Literata-Regular.ttf")', css)

    def test_en_el_libro_sin_sustitutas(self):
        z, css = self.libro(TRADUCTOR_FUENTES='no', TRADUCTOR_FUENTES_SIN_REMATES='no')
        self.assertNotIn('f.ttf', css)                                   # sin «Í»: fuera
        self.assertNotIn('h.ttf', css)
        self.assertIn('url(g.ttf)', css)
        self.assertFalse([n for n in z.namelist() if 'tipografias' in n])

    def test_variable(self):
        tip = Path(__file__).resolve().parent.parent / 'traductor' / 'tipografias'
        t = cargar()
        self.assertEqual((t.FUENTES, t.FUENTES_SIN_REMATES), (str(tip / 'con-remates'), str(tip / 'sin-remates')))
        self.assertEqual(cargar(TRADUCTOR_FUENTES='').FUENTES, str(tip / 'con-remates'))
        self.assertEqual(cargar(TRADUCTOR_FUENTES='no').FUENTES, '')
        t = cargar(TRADUCTOR_FUENTES='/mis/fuentes', TRADUCTOR_FUENTES_SIN_REMATES='/mis/sans')
        self.assertEqual((t.FUENTES, t.FUENTES_SIN_REMATES), ('/mis/fuentes', '/mis/sans'))

if __name__ == '__main__':
    unittest.main()
