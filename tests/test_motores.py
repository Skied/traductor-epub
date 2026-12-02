"""Pruebas de la selección de motores sin conectarse a ningún servicio.

    python3 -m unittest discover -s tests -v
"""
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))


def cargar(**env):
    """Importa traducir.py con las variables de entorno dadas."""
    limpio = {k: v for k, v in os.environ.items()
              if not k.startswith(('TRADUCTOR_', 'DEEPL_', 'GOOGLE_'))}
    limpio.update(env)
    with mock.patch.dict(os.environ, limpio, clear=True):
        sys.modules.pop('traducir', None)
        t = importlib.import_module('traducir')
    t.time.sleep = lambda s: None          # sin esperas en las pruebas
    t.log = lambda *a: None
    return t


class Respuesta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def servidor_falso(llamadas, deepl_status=None, google_status=None):
    """Simula DeepL, Google Cloud y Edge; apunta a qué servicio va cada petición."""
    def urlopen(req, timeout=None):
        url = req.full_url
        body = json.loads(req.data) if req.data else {}
        if 'deepl.com' in url:
            llamadas.append(('deepl', url, req.get_header('Authorization')))
            if deepl_status:
                raise urllib.error.HTTPError(url, deepl_status, 'x', {}, None)
            data = {'translations': [{'text': 'DL:' + t} for t in body['text']]}
        elif 'translation.googleapis.com' in url:
            llamadas.append(('google-cloud', url, req.get_header('X-goog-api-key')))
            if google_status:
                raise urllib.error.HTTPError(url, google_status, 'x', {}, None)
            data = {'data': {'translations': [{'translatedText': 'GC:' + t} for t in body['q']]}}
        elif 'edge.microsoft.com' in url:
            llamadas.append(('edge', url, None))
            data = [{'translations': [{'text': 'ED:' + t}]} for t in body]
        else:
            raise AssertionError('petición inesperada a ' + url)
        return Respuesta(json.dumps(data).encode())
    return urlopen


class Motores(unittest.TestCase):
    def nuevo(self, t):
        t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0
        t.Translator.pagado = 0
        return t.Translator(Path(tempfile.mkdtemp()) / 'cache.json')

    def test_por_defecto_edge_y_google(self):
        t = cargar()
        self.assertEqual([e[0] for e in t.configurar_motores()], ['Edge', 'Google'])

    def test_motor_de_pago_sin_clave_se_omite(self):
        t = cargar(TRADUCTOR_MOTORES='deepl,google-cloud,edge', TRADUCTOR_USAR_RESPALDO='0')
        self.assertEqual([e[0] for e in t.configurar_motores()], ['Edge'])

    def test_sin_motores_utilizables(self):
        t = cargar(TRADUCTOR_MOTORES='deepl', TRADUCTOR_USAR_RESPALDO='0')
        with self.assertRaises(SystemExit):
            t.configurar_motores()

    def test_respaldo_se_anade_detras_en_su_orden(self):
        t = cargar(TRADUCTOR_MOTORES='deepl', DEEPL_API_KEY='abc', TRADUCTOR_RESPALDO='google,edge')
        self.assertEqual([e[0] for e in t.configurar_motores()], ['DeepL', 'Google', 'Edge'])

    def test_respaldo_no_repite_ni_admite_de_pago(self):
        t = cargar(TRADUCTOR_MOTORES='deepl,edge', DEEPL_API_KEY='abc', GOOGLE_API_KEY='k',
                   TRADUCTOR_RESPALDO='google-cloud,edge,google')
        self.assertEqual([e[0] for e in t.configurar_motores()], ['DeepL', 'Edge', 'Google'])

    def test_sin_respaldo_para_cuando_se_acaba_la_cuota(self):
        llamadas = []
        t = cargar(TRADUCTOR_MOTORES='deepl', DEEPL_API_KEY='abc', TRADUCTOR_USAR_RESPALDO='0')
        tr = self.nuevo(t)
        self.assertEqual([e[0] for e in t.Translator.ENGINES], ['DeepL'])
        with mock.patch.object(t.urllib.request, 'urlopen', servidor_falso(llamadas, deepl_status=456)):
            with self.assertRaises(t.Stop):
                tr.translate(['Hello'])
        self.assertEqual([c[0] for c in llamadas], ['deepl'])     # no prueba los gratuitos

    def test_deepl_clave_gratuita_usa_api_free(self):
        llamadas = []
        t = cargar(TRADUCTOR_MOTORES='deepl,edge', DEEPL_API_KEY='abc:fx')
        tr = self.nuevo(t)
        with mock.patch.object(t.urllib.request, 'urlopen', servidor_falso(llamadas)):
            self.assertEqual(tr.translate(['Hello', 'World']), ['DL:Hello', 'DL:World'])
        self.assertEqual(llamadas[0][0], 'deepl')
        self.assertIn('api-free.deepl.com', llamadas[0][1])
        self.assertEqual(llamadas[0][2], 'DeepL-Auth-Key abc:fx')
        self.assertEqual(t.Translator.pagado, len('Hello') + len('World'))

    def test_deepl_cuota_agotada_pasa_al_siguiente_sin_reintentar(self):
        llamadas = []
        t = cargar(TRADUCTOR_MOTORES='deepl,edge', DEEPL_API_KEY='abc')
        tr = self.nuevo(t)
        with mock.patch.object(t.urllib.request, 'urlopen', servidor_falso(llamadas, deepl_status=456)):
            self.assertEqual(tr.translate(['Hello']), ['ED:Hello'])
        self.assertEqual([c[0] for c in llamadas], ['deepl', 'edge'])
        self.assertIn('api.deepl.com', llamadas[0][1])

    def test_google_cloud_clave_en_cabecera(self):
        llamadas = []
        t = cargar(TRADUCTOR_MOTORES='google-cloud', GOOGLE_API_KEY='k123')
        tr = self.nuevo(t)
        with mock.patch.object(t.urllib.request, 'urlopen', servidor_falso(llamadas)):
            self.assertEqual(tr.translate(['Hi']), ['GC:Hi'])
        self.assertEqual(llamadas[0][2], 'k123')
        self.assertNotIn('k123', llamadas[0][1])      # la clave no va en la URL

    def test_limite_de_pago(self):
        llamadas = []
        t = cargar(TRADUCTOR_MOTORES='deepl,edge', DEEPL_API_KEY='abc',
                   TRADUCTOR_LIMITE_PAGO='8', TRADUCTOR_WORK=tempfile.mkdtemp())
        t.BATCH_ITEMS = 1                             # una petición por texto
        tr = self.nuevo(t)
        with mock.patch.object(t.urllib.request, 'urlopen', servidor_falso(llamadas)):
            out = tr.translate(['Hello', 'World'])    # 5 + 5 > 8
        self.assertEqual(out, ['DL:Hello', 'ED:World'])
        self.assertEqual(t.Translator.pagado, 5)


def epub_prueba(ruta, paginas):
    """EPUB mínimo con una página por texto."""
    import zipfile
    items = ''.join('<item id="c%d" href="c%d.xhtml" media-type="application/xhtml+xml"/>' % (i, i)
                    for i in range(len(paginas)))
    spine = ''.join('<itemref idref="c%d"/>' % i for i in range(len(paginas)))
    with zipfile.ZipFile(ruta, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip', compress_type=zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml',
                   '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="content.opf"/></rootfiles></container>')
        z.writestr('content.opf',
                   '<package xmlns="http://www.idpf.org/2007/opf"><metadata '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:language>en</dc:language></metadata>'
                   '<manifest>%s</manifest><spine>%s</spine></package>' % (items, spine))
        for i, texto in enumerate(paginas):
            z.writestr('c%d.xhtml' % i, '<html xmlns="http://www.w3.org/1999/xhtml"><body><p>%s</p>'
                       '</body></html>' % texto)


class Continuar(unittest.TestCase):
    def test_se_corta_y_continua_donde_lo_dejo(self):
        tmp = Path(tempfile.mkdtemp())
        t = cargar(TRADUCTOR_MOTORES='edge', TRADUCTOR_USAR_RESPALDO='0', TRADUCTOR_WORK=str(tmp / 'cache'))
        t.WORK.mkdir(parents=True)
        t.Translator.ENGINES = t.configurar_motores()
        libro = tmp / 'libro.epub'
        epub_prueba(libro, ['One', 'Two', 'Three'])
        enviados = []

        def corta_en_la_segunda(req, timeout=None):
            textos = json.loads(req.data)
            if 'Two' in textos:
                raise urllib.error.URLError('sin red')
            enviados.extend(textos)
            return Respuesta(json.dumps([{'translations': [{'text': 'ES:' + x}]} for x in textos]).encode())

        # 1.ª ejecución: traduce la página 1 y se para en la 2
        t.Translator.engine = 0
        with mock.patch.object(t.urllib.request, 'urlopen', corta_en_la_segunda):
            self.assertEqual(t.translate_file(str(libro), None), 1)
        lista = t.pendientes()
        self.assertEqual(len(lista), 1)
        self.assertEqual(lista[0]['hecho'], 1)
        self.assertEqual(lista[0]['total'], 3)
        self.assertFalse((tmp / 'libro (ES).epub').exists())

        # 2.ª ejecución con --continuar: no vuelve a enviar la página 1
        enviados.clear()

        def bien(req, timeout=None):
            textos = json.loads(req.data)
            enviados.extend(textos)
            return Respuesta(json.dumps([{'translations': [{'text': 'ES:' + x}]} for x in textos]).encode())

        t.Translator.engine = 0
        with mock.patch.object(t.urllib.request, 'urlopen', bien):
            self.assertEqual(t.continuar(), 0)
        self.assertEqual(enviados, ['Two', 'Three'])
        self.assertTrue((tmp / 'libro (ES).epub').exists())
        self.assertEqual(t.pendientes(), [])                 # al terminar se limpia

    def test_reiniciar_descarta_lo_anterior(self):
        tmp = Path(tempfile.mkdtemp())
        t = cargar(TRADUCTOR_MOTORES='edge', TRADUCTOR_USAR_RESPALDO='0', TRADUCTOR_WORK=str(tmp / 'cache'))
        t.WORK.mkdir(parents=True)
        t.Translator.ENGINES = t.configurar_motores()
        libro = tmp / 'libro.epub'
        epub_prueba(libro, ['One'])
        work = t.WORK / ('archivo-%s-es' % __import__('hashlib').sha1(libro.read_bytes()).hexdigest()[:16])
        work.mkdir()
        (work / 'cache.json').write_text(json.dumps({t.Translator.key('One'): 'VIEJO'}))
        enviados = []

        def bien(req, timeout=None):
            textos = json.loads(req.data)
            enviados.extend(textos)
            return Respuesta(json.dumps([{'translations': [{'text': 'NUEVO'}]} for x in textos]).encode())

        t.Translator.engine = 0
        with mock.patch.object(t.urllib.request, 'urlopen', bien):
            self.assertEqual(t.translate_file(str(libro), None, reiniciar=True), 0)
        self.assertEqual(enviados, ['One'])


if __name__ == '__main__':
    unittest.main()
