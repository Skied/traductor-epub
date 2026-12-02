"""Pruebas de la elección de conversor (sin ejecutar ninguna herramienta).

    python3 -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))
import conversor  # noqa: E402


def con(**hay):
    base = {'calibre': False, 'pandoc': False, 'mobi': False}
    base.update(hay)
    return mock.patch.object(conversor, 'disponibles', lambda: base)


class Eleccion(unittest.TestCase):
    def convertir(self, nombre, modo='auto'):
        """Devuelve qué herramienta se usaría, sin ejecutarla."""
        usadas = []
        with mock.patch.object(conversor, '_calibre', lambda s, o: usadas.append('calibre')), \
             mock.patch.object(conversor, '_pandoc', lambda s, o, f, t: usadas.append('pandoc:' + f)), \
             mock.patch.object(conversor, '_mobi', lambda s, o, t, p: usadas.append('mobi')):
            conversor.a_epub(Path('/x') / nombre, tempfile.mkdtemp(), modo, log=lambda *a: None)
        return usadas[0]

    def test_calibre_tiene_preferencia(self):
        with con(calibre=True, pandoc=True, mobi=True):
            self.assertEqual(self.convertir('a.docx'), 'calibre')
            self.assertEqual(self.convertir('a.azw3'), 'calibre')

    def test_sin_calibre_pandoc_y_mobi_segun_formato(self):
        with con(pandoc=True, mobi=True):
            self.assertEqual(self.convertir('a.docx'), 'pandoc:docx')
            self.assertEqual(self.convertir('a.FB2'), 'pandoc:fb2')
            self.assertEqual(self.convertir('a.txt'), 'pandoc:markdown')
            self.assertEqual(self.convertir('a.azw3'), 'mobi')
            self.assertEqual(self.convertir('a.mobi'), 'mobi')

    def test_forzar_pandoc_aunque_haya_calibre(self):
        with con(calibre=True, pandoc=True):
            self.assertEqual(self.convertir('a.odt', 'pandoc'), 'pandoc:odt')

    def test_pdf_sin_calibre(self):
        with con(pandoc=True, mobi=True):
            with self.assertRaisesRegex(conversor.ConversionError, 'PDF'):
                self.convertir('a.pdf')

    def test_falta_la_herramienta(self):
        with con():
            with self.assertRaisesRegex(conversor.ConversionError, 'pip install mobi'):
                self.convertir('a.azw3')
            with self.assertRaisesRegex(conversor.ConversionError, 'pandoc'):
                self.convertir('a.docx')

    def test_herramienta_que_no_admite_el_formato(self):
        with con(pandoc=True, mobi=True):
            with self.assertRaises(conversor.ConversionError):
                self.convertir('a.azw3', 'pandoc')
            with self.assertRaises(conversor.ConversionError):
                self.convertir('a.docx', 'mobi')


if __name__ == '__main__':
    unittest.main()
