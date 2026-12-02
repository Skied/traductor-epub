"""Pruebas de los metadatos dentro del EPUB y de la carpeta de importación.

    python3 -m unittest discover -s tests -v
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_motores import cargar  # noqa: E402

from lxml import etree  # noqa: E402

OPF2 = b'''<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
<dc:title>Old Title</dc:title>
<dc:creator opf:role="aut">Old Author</dc:creator>
<dc:creator opf:role="trl">Some Translator</dc:creator>
<dc:subject>Old tag</dc:subject>
<dc:language>en</dc:language>
<dc:identifier id="uid">urn:uuid:1234</dc:identifier>
<meta name="calibre:series" content="Old Series"/>
<meta name="calibre:series_index" content="9"/>
</metadata><manifest/><spine/></package>'''

OPF3 = b'''<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title id="t1">Old Title</dc:title>
<meta refines="#t1" property="title-type">main</meta>
<meta property="belongs-to-collection" id="c1">Old Series</meta>
<meta refines="#c1" property="group-position">9</meta>
<dc:language>en</dc:language>
<dc:identifier id="uid">urn:uuid:1234</dc:identifier>
</metadata><manifest/><spine/></package>'''

MD = {'title': 'Libro (ES)', 'authors': ['Ana Pérez', 'Luis Gil'], 'tags': ['Fantasía', 'Translated'],
      'series': 'La Saga', 'series_index': 2.0, 'publisher': 'Editorial', 'pubdate': '2020-05-01T00:00:00+00:00',
      'comments': '<p>Sinopsis traducida</p>', 'cover': '', 'identifier': 'es-7'}

DC = '{http://purl.org/dc/elements/1.1/}'
OPF = '{http://www.idpf.org/2007/opf}'


class Metadatos(unittest.TestCase):
    def setUp(self):
        self.t = cargar()

    def textos(self, opf, tag):
        return [e.text for e in opf.iter(DC + tag)]

    def test_epub2(self):
        opf = etree.fromstring(OPF2)
        self.t.aplicar_metadatos(opf, MD)
        self.assertEqual(self.textos(opf, 'title'), ['Libro (ES)'])
        autores = [e.text for e in opf.iter(DC + 'creator') if e.get(OPF + 'role') == 'aut']
        self.assertEqual(autores, ['Ana Pérez', 'Luis Gil'])
        self.assertIn('Some Translator', self.textos(opf, 'creator'))       # se conserva
        self.assertEqual(self.textos(opf, 'subject'), ['Fantasía', 'Translated'])
        self.assertEqual(self.textos(opf, 'description'), ['<p>Sinopsis traducida</p>'])
        metas = {m.get('name'): m.get('content') for m in opf.iter(OPF + 'meta')}
        self.assertEqual(metas['calibre:series'], 'La Saga')
        self.assertEqual(metas['calibre:series_index'], '2.0')
        ids = {(e.get(OPF + 'scheme'), e.text) for e in opf.iter(DC + 'identifier')}
        self.assertIn(('traductor', 'es-7'), ids)
        self.assertIn((None, 'urn:uuid:1234'), ids)                        # el único del libro sigue

    def test_epub3_quita_refinamientos(self):
        opf = etree.fromstring(OPF3)
        self.t.aplicar_metadatos(opf, MD)
        refs = [m.get('refines') for m in opf.iter(OPF + 'meta') if m.get('refines')]
        self.assertEqual(refs, [])
        self.assertFalse([m for m in opf.iter(OPF + 'meta') if m.get('property') == 'belongs-to-collection'])
        self.assertEqual(self.textos(opf, 'title'), ['Libro (ES)'])

    def test_aplicar_dos_veces_no_duplica(self):
        opf = etree.fromstring(OPF2)
        self.t.aplicar_metadatos(opf, MD)
        self.t.aplicar_metadatos(opf, MD)
        self.assertEqual(len(self.textos(opf, 'title')), 1)
        self.assertEqual(len([e for e in opf.iter(DC + 'identifier') if e.get(OPF + 'scheme')]), 1)


def biblioteca(ruta):
    c = sqlite3.connect(str(ruta / 'metadata.db'))
    c.executescript('CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT);'
                    'CREATE TABLE identifiers (id INTEGER PRIMARY KEY, book INTEGER, type TEXT, val TEXT);')
    c.commit()
    c.close()


def importar_libro(ruta, titulo, identificador=None):
    c = sqlite3.connect(str(ruta / 'metadata.db'))
    nid = c.execute('INSERT INTO books (title) VALUES (?)', (titulo,)).lastrowid
    if identificador:
        c.execute('INSERT INTO identifiers (book, type, val) VALUES (?, ?, ?)', (nid, 'traductor', identificador))
    c.commit()
    c.close()
    return nid


class Importacion(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / 'lib').mkdir()
        (self.tmp / 'ingest').mkdir()
        biblioteca(self.tmp / 'lib')
        self.epub = self.tmp / 'traducido.epub'
        self.epub.write_bytes(b'EPUB')
        self.t = cargar(TRADUCTOR_IMPORTACION=str(self.tmp / 'ingest'), TRADUCTOR_ESPERA_IMPORTACION='0')

    def test_deja_el_archivo_y_espera_a_que_se_importe(self):
        vistos = []

        def importador(segundos):
            # simula a Calibre-Web Automated: importa el archivo (cambiándole el título) y lo borra
            vistos.extend(os.listdir(self.tmp / 'ingest'))
            for f in (self.tmp / 'ingest').iterdir():
                f.unlink()
            importar_libro(self.tmp / 'lib', 'Título cambiado por CWA', 'es-7')

        self.t.ESPERA_IMPORTACION = 60
        with mock.patch.object(self.t.time, 'sleep', importador):
            nid = self.t.importar_por_carpeta(str(self.tmp / 'lib'), str(self.epub), MD)
        self.assertEqual(nid, 1)
        self.assertEqual(vistos, ['Libro (ES).epub'])        # solo el archivo completo, sin .part

    def test_si_ya_esta_en_la_biblioteca_no_lo_envia(self):
        importar_libro(self.tmp / 'lib', 'Libro (ES)')
        nid = self.t.importar_por_carpeta(str(self.tmp / 'lib'), str(self.epub), MD)
        self.assertEqual(nid, 1)
        self.assertEqual(os.listdir(self.tmp / 'ingest'), [])

    def test_si_no_se_importa_queda_pendiente_sin_duplicar(self):
        with self.assertRaises(self.t.Pendiente):
            self.t.importar_por_carpeta(str(self.tmp / 'lib'), str(self.epub), MD)
        with self.assertRaises(self.t.Pendiente):           # segunda pasada: no lo vuelve a dejar
            self.t.importar_por_carpeta(str(self.tmp / 'lib'), str(self.epub), MD)
        self.assertEqual(os.listdir(self.tmp / 'ingest'), ['Libro (ES).epub'])

    def test_nombre_de_archivo_seguro(self):
        self.assertEqual(self.t.nombre_archivo('¿Qué? / Parte 2: El fin (ES)'), '¿Qué_ _ Parte 2_ El fin (ES).epub')


if __name__ == '__main__':
    unittest.main()
