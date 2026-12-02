"""Pruebas de los idiomas configurables (sin conectarse a ningún servicio).

    python3 -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_motores import cargar, servidor_falso, Respuesta  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))
import idiomas  # noqa: E402


class Codigos(unittest.TestCase):
    def test_normalizar(self):
        self.assertEqual(idiomas.normalizar('PT-br'), 'pt-BR')
        self.assertEqual(idiomas.normalizar('zh_hans'), 'zh-Hans')
        self.assertEqual(idiomas.normalizar(' Auto '), 'auto')

    def test_chino_en_cada_motor(self):
        self.assertEqual(idiomas.codigo('edge', 'zh-CN'), 'zh-Hans')
        self.assertEqual(idiomas.codigo('edge', 'zh-TW'), 'zh-Hant')
        self.assertEqual(idiomas.codigo('google', 'zh-Hans'), 'zh-CN')
        self.assertEqual(idiomas.codigo('google', 'zh-Hant'), 'zh-TW')
        self.assertEqual(idiomas.codigo('deepl', 'zh-CN'), 'ZH-HANS')
        self.assertEqual(idiomas.codigo('deepl', 'zh-TW'), 'ZH-HANT')
        self.assertEqual(idiomas.codigo('deepl', 'zh-TW', 'origen'), 'ZH')   # DeepL no distingue al leer

    def test_variantes_y_alias(self):
        self.assertEqual(idiomas.codigo('deepl', 'pt-BR'), 'PT-BR')
        self.assertEqual(idiomas.codigo('deepl', 'pt-BR', 'origen'), 'PT')
        self.assertEqual(idiomas.codigo('edge', 'pt-BR'), 'pt')               # el «pt» de Edge es el de Brasil
        self.assertEqual(idiomas.codigo('edge', 'pt-PT'), 'pt-PT')
        self.assertEqual(idiomas.codigo('google', 'he'), 'iw')
        self.assertEqual(idiomas.codigo('edge', 'iw'), 'he')
        self.assertEqual(idiomas.codigo('edge', 'en-GB'), 'en')               # sin variante: el idioma base
        self.assertEqual(idiomas.codigo('deepl', 'en-GB'), 'EN-GB')
        self.assertEqual(idiomas.codigo('edge', 'eu'), 'eu')
        self.assertEqual(idiomas.codigo('google', 'gl'), 'gl')

    def test_auto_y_desconocidos(self):
        self.assertEqual(idiomas.codigo('deepl', 'auto', 'origen'), 'auto')
        self.assertIsNone(idiomas.codigo('deepl', 'auto'))                    # no vale como destino
        self.assertIsNone(idiomas.codigo('edge', 'xx'))
        self.assertFalse(idiomas.conocido('xx'))
        self.assertTrue(idiomas.conocido('ca'))

    def test_nombres_y_rtl(self):
        self.assertEqual(idiomas.nombre('es'), 'Español')
        self.assertEqual(idiomas.nombre('pt-BR'), 'Portugués (Brasil)')     # por su equivalente de Edge
        self.assertEqual(idiomas.nombre('iw'), 'Hebreo')
        self.assertTrue(idiomas.nombre('zh-CN').startswith('Chino'))
        self.assertTrue(idiomas.es_rtl('ar'))
        self.assertTrue(idiomas.es_rtl('he'))
        self.assertFalse(idiomas.es_rtl('es'))

    def test_tabla(self):
        filas = idiomas.tabla()
        self.assertGreater(len(filas), 150)
        fr = [f for f in filas if f[0] == 'fr'][0]
        self.assertEqual(fr[2:], ('fr', 'fr', 'FR'))


class Motores(unittest.TestCase):
    def nuevo(self, t):
        t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0
        t.Translator.pagado = 0
        return t.Translator(Path(tempfile.mkdtemp()) / 'cache.json')

    def test_se_omite_el_motor_que_no_admite_el_idioma(self):
        # «mni-Mtei» (manipurí) está en Google y Edge... buscamos uno solo de Google
        solo_google = next(c for c in idiomas.DATOS['google']
                           if not idiomas.codigo('edge', c) and not idiomas.codigo('deepl', c))
        t = cargar(TRADUCTOR_DESTINO=solo_google)
        self.assertEqual([e[0] for e in t.configurar_motores()], ['Google'])

    def test_ningun_motor_admite_el_idioma(self):
        t = cargar(TRADUCTOR_DESTINO='xx')
        with self.assertRaises(SystemExit):
            t.configurar_motores()

    def test_deepl_y_google_cloud_reciben_sus_codigos(self):
        llamadas = []
        cuerpos = []
        falso = servidor_falso(llamadas)

        def espia(req, timeout=None):
            cuerpos.append(json.loads(req.data))
            return falso(req, timeout)

        t = cargar(TRADUCTOR_MOTORES='deepl', DEEPL_API_KEY='k', TRADUCTOR_ORIGEN='auto',
                   TRADUCTOR_DESTINO='zh-TW', TRADUCTOR_USAR_RESPALDO='0')
        tr = self.nuevo(t)
        with mock.patch.object(t.urllib.request, 'urlopen', espia):
            tr.translate(['Hello'])
        self.assertEqual(cuerpos[0]['target_lang'], 'ZH-HANT')
        self.assertNotIn('source_lang', cuerpos[0])                          # auto: sin idioma de origen

        cuerpos.clear()
        t = cargar(TRADUCTOR_MOTORES='google-cloud', GOOGLE_API_KEY='k', TRADUCTOR_ORIGEN='en',
                   TRADUCTOR_DESTINO='he', TRADUCTOR_USAR_RESPALDO='0')
        tr = self.nuevo(t)
        with mock.patch.object(t.urllib.request, 'urlopen', espia):
            tr.translate(['Hello'])
        self.assertEqual((cuerpos[0]['source'], cuerpos[0]['target']), ('en', 'iw'))

    def test_edge_recibe_sus_codigos_en_la_url(self):
        urls = []

        def edge(req, timeout=None):
            urls.append(req.full_url)
            return Respuesta(json.dumps([{'translations': [{'text': 'x'}]}]).encode())

        t = cargar(TRADUCTOR_MOTORES='edge', TRADUCTOR_USAR_RESPALDO='0', TRADUCTOR_DESTINO='zh-CN')
        tr = self.nuevo(t)
        with mock.patch.object(t.urllib.request, 'urlopen', edge):
            tr.translate(['Hello'])
        self.assertIn('from=en', urls[0])
        self.assertIn('to=zh-Hans', urls[0])

    def test_la_cache_depende_del_par_de_idiomas(self):
        es = cargar(TRADUCTOR_DESTINO='es').Translator.key('Hello')
        fr = cargar(TRADUCTOR_DESTINO='fr').Translator.key('Hello')
        self.assertNotEqual(es, fr)


class Epub(unittest.TestCase):
    def test_destino_rtl_y_sufijo(self):
        t = cargar(TRADUCTOR_DESTINO='ar', TRADUCTOR_MOTORES='edge', TRADUCTOR_USAR_RESPALDO='0')
        self.assertEqual(t.sufijo(), ' (AR)')
        t.Translator.ENGINES = t.configurar_motores()
        tr = t.Translator(Path(tempfile.mkdtemp()) / 'cache.json')
        x = (b'<html xmlns="http://www.w3.org/1999/xhtml" lang="en"><head><title>T</title></head>'
             b'<body><p>Hello</p></body></html>')

        def edge(req, timeout=None):
            textos = json.loads(req.data)
            return Respuesta(json.dumps([{'translations': [{'text': 'مرحبا'}]} for _ in textos]).encode())

        with mock.patch.object(t.urllib.request, 'urlopen', edge):
            out = t.translate_xhtml(x, tr).decode()
        self.assertIn('lang="ar"', out)
        self.assertIn('dir="rtl"', out)

    def test_sufijo_personalizado(self):
        self.assertEqual(cargar(TRADUCTOR_DESTINO='fr', TRADUCTOR_SUFIJO=' [FR]').sufijo(), ' [FR]')
        self.assertEqual(cargar(TRADUCTOR_DESTINO='pt-br').sufijo(), ' (PT-BR)')


if __name__ == '__main__':
    unittest.main()
