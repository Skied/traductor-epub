"""Pruebas de libros con varios narradores en primera persona (un narrador por capítulo).

    python3 -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_motores import cargar, Respuesta  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))
import personajes  # noqa: E402


def epub_capitulos(ruta, capitulos):
    """EPUB con capítulos [(título, [párrafos])]."""
    items = ''.join('<item id="c%d" href="c%d.xhtml" media-type="application/xhtml+xml"/>' % (i, i)
                    for i in range(len(capitulos)))
    spine = ''.join('<itemref idref="c%d"/>' % i for i in range(len(capitulos)))
    with zipfile.ZipFile(ruta, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip', compress_type=zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml',
                   '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="content.opf"/></rootfiles></container>')
        z.writestr('content.opf',
                   '<package xmlns="http://www.idpf.org/2007/opf"><metadata '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:language>en</dc:language></metadata>'
                   '<manifest>%s</manifest><spine>%s</spine></package>' % (items, spine))
        for i, (titulo, parrafos) in enumerate(capitulos):
            z.writestr('c%d.xhtml' % i, '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>%s</h1>%s'
                       '</body></html>' % (titulo, ''.join('<p>%s</p>' % p for p in parrafos)))


ANNA = ['I opened the door and I saw him. I was not ready.',
        'Later, Mark smiled at me. He was nervous, and I knew it.',
        'I sat down. I told Mark everything, and he listened.']
MARK = ['I waited outside. I was cold and I was tired.',
        'Later, Anna came out. She looked at me and I smiled.',
        'I took her hand. Anna laughed, and she squeezed it.']
LIBRO = [('Chapter 1 - Anna', ANNA), ('Mark', MARK), ('Anna', ANNA), ('Chapter 4: Mark', MARK)]


class Deteccion(unittest.TestCase):
    def setUp(self):
        self.ruta = Path(tempfile.mkdtemp()) / 'libro.epub'
        epub_capitulos(self.ruta, LIBRO)

    def test_narrador_de_cada_capitulo(self):
        r = personajes.analizar_epub(str(self.ruta))
        self.assertEqual(r['narrador']['persona'], 'varios')
        self.assertEqual(r['capitulos'], {'c0.xhtml': 'Anna', 'c1.xhtml': 'Mark',
                                          'c2.xhtml': 'Anna', 'c3.xhtml': 'Mark'})
        genero = {p['nombre']: p['genero'] for p in r['personajes']}
        # cada narrador tiene género gracias a los capítulos de los demás
        self.assertEqual((genero['Anna'], genero['Mark']), ('femenino', 'masculino'))

    def test_un_solo_capitulo_con_nombre_no_basta(self):
        ruta = self.ruta.with_name('otro.epub')
        epub_capitulos(ruta, [('Anna', ANNA), ('The Storm', MARK), ('The End', ANNA)])
        self.assertEqual(personajes.analizar_epub(str(ruta))['capitulos'], {})

    def test_capitulo_en_tercera_persona_no_cuenta(self):
        tercera = ['Anna walked in. She was tired.', 'Mark smiled. He was happy.'] * 3
        ruta = self.ruta.with_name('tercera.epub')
        epub_capitulos(ruta, [('Anna', tercera), ('Mark', tercera)])
        self.assertEqual(personajes.analizar_epub(str(ruta))['capitulos'], {})

    def test_apodo_unido_al_nombre(self):
        texto = ['Later, Luciano arrived. He was late.', 'Later, Luc smiled and he sat down.'] * 3
        p = {x['nombre']: x for x in personajes.analizar(texto)['personajes']}
        self.assertEqual(len([n for n in p if n.startswith('Luc')]), 1)
        nombre = next(n for n in p if n.startswith('Luc'))
        self.assertIn('Luciano' if nombre == 'Luc' else 'Luc', p[nombre]['alias'])


class Traduccion(unittest.TestCase):
    def test_deepl_recibe_el_genero_del_narrador_de_cada_capitulo(self):
        tmp = Path(tempfile.mkdtemp())
        libro = tmp / 'libro.epub'
        epub_capitulos(libro, LIBRO)
        t = cargar(TRADUCTOR_MOTORES='deepl', DEEPL_API_KEY='k', TRADUCTOR_USAR_RESPALDO='0',
                   TRADUCTOR_WORK=str(tmp / 'w'), TRADUCTOR_FICHAS=str(tmp / 'p.db'))
        t.WORK.mkdir()
        t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0
        contextos = []

        def deepl(req, timeout=None):
            cuerpo = json.loads(req.data)
            contextos.append(cuerpo.get('context', ''))
            return Respuesta(json.dumps({'translations': [{'text': x} for x in cuerpo['text']]}).encode())

        with mock.patch.object(t.urllib.request, 'urlopen', deepl):
            self.assertEqual(t.translate_file(str(libro), None), 0)
        # una petición por capítulo, con el narrador de ese capítulo
        self.assertEqual(len(contextos), 4)
        self.assertIn('a woman (Anna)', contextos[0])
        self.assertIn('a man (Mark)', contextos[1])
        self.assertIn('a woman (Anna)', contextos[2])
        self.assertIn('a man (Mark)', contextos[3])


if __name__ == '__main__':
    unittest.main()
