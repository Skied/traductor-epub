"""Pruebas de los nombres sustitutos y del uso de la ficha al traducir.

    python3 -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_motores import cargar, epub_prueba, Respuesta  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))
import sustitucion  # noqa: E402
from sustitucion import Sustituidor  # noqa: E402


def ficha(*personajes, narrador=None):
    return {'personajes': [dict({'alias': [], 'traducir': 0, 'traduccion': None}, **p) for p in personajes],
            'narrador': narrador or {'persona': 'tercera', 'genero': 'desconocido'}}


TEJ = {'nombre': 'Tej', 'genero': 'femenino', 'alias': ['Tej Vorpatril', 'Lady Tej']}
IVAN = {'nombre': 'Ivan', 'genero': 'masculino', 'alias': ['Lord Ivan']}


class Preparar(unittest.TestCase):
    def test_cambia_por_nombre_del_mismo_genero(self):
        s = Sustituidor(ficha(TEJ, IVAN), 'es')
        texto, mapa = s.preparar("Tej was tired, and Ivan's coat was wet.")
        self.assertEqual(texto, "Laura was tired, and Carlos's coat was wet.")
        self.assertEqual(mapa, [('Laura', 'Tej'), ('Carlos', 'Ivan')])

    def test_nombre_completo_antes_que_el_corto(self):
        s = Sustituidor(ficha(TEJ), 'es')
        texto, mapa = s.preparar('Tej Vorpatril smiled. Tej sat down.')
        self.assertEqual(texto, 'Laura smiled. Carmen sat down.')
        self.assertEqual(dict(mapa), {'Laura': 'Tej Vorpatril', 'Carmen': 'Tej'})

    def test_el_tratamiento_se_traduce_aparte(self):
        s = Sustituidor(ficha(IVAN), 'es')
        self.assertEqual(s.preparar('Lord Ivan bowed.')[0], 'Lord Carlos bowed.')

    def test_no_toca_palabras_que_contienen_el_nombre(self):
        s = Sustituidor(ficha(TEJ), 'es')
        self.assertEqual(s.preparar('A Tejano song.'), ('A Tejano song.', []))

    def test_el_sustituto_no_esta_en_el_texto_ni_es_un_personaje(self):
        s = Sustituidor(ficha(TEJ, {'nombre': 'Carmen', 'genero': 'femenino'}), 'es')
        texto, mapa = s.preparar('Tej met Laura.')
        self.assertEqual(mapa[0][0], 'Paula')          # ni Laura (en el texto) ni Carmen (personaje)

    def test_genero_desconocido_no_se_sustituye(self):
        s = Sustituidor(ficha({'nombre': 'Alex', 'genero': 'desconocido'}, TEJ), 'es')
        self.assertEqual(s.preparar('Alex waved.'), ('Alex waved.', []))

    def test_traduccion_fijada(self):
        estrella = {'nombre': 'Star', 'genero': 'femenino', 'traducir': 1, 'traduccion': 'Estrella'}
        s = Sustituidor(ficha(estrella), 'es')
        texto, mapa = s.preparar('Star laughed.')
        self.assertEqual(Sustituidor.restaurar('Laura se rió.', mapa), 'Estrella se rió.')
        # sin género conocido, la traducción se pone directamente
        s2 = Sustituidor(ficha(dict(estrella, genero='desconocido')), 'es')
        self.assertEqual(s2.preparar('Star laughed.'), ('Estrella laughed.', []))

    def test_solo_alfabeto_latino(self):
        self.assertFalse(Sustituidor(ficha(TEJ), 'ja').activo)
        self.assertTrue(Sustituidor(ficha(TEJ), 'pt-BR').activo)

    def test_restaurar_falla_si_el_motor_altera_el_sustituto(self):
        self.assertIsNone(Sustituidor.restaurar('María estaba cansada.', [('Laura', 'Tej')]))
        self.assertIsNone(Sustituidor.restaurar('Laurita estaba cansada.', [('Laura', 'Tej')]))


class TraductorFalso:
    def __init__(self, respuestas):
        self.respuestas = respuestas
        self.enviados = []

    def translate(self, textos):
        self.enviados.append(list(textos))
        return [self.respuestas(t) for t in textos]


class Traducir(unittest.TestCase):
    def test_ida_y_vuelta(self):
        tr = TraductorFalso(lambda t: t.replace('was tired', 'estaba cansada'))
        out = sustitucion.traducir(tr, ['Tej was tired.'], Sustituidor(ficha(TEJ), 'es'))
        self.assertEqual(out, ['Tej estaba cansada.'])
        self.assertEqual(tr.enviados, [['Laura was tired.']])

    def test_si_el_motor_altera_el_sustituto_se_traduce_sin_el(self):
        tr = TraductorFalso(lambda t: t.replace('Laura', 'María').replace('was tired', 'estaba cansado'))
        s = Sustituidor(ficha(TEJ), 'es')
        out = sustitucion.traducir(tr, ['Tej was tired.', 'Nothing here.'], s)
        self.assertEqual(out, ['Tej estaba cansado.', 'Nothing here.'])
        self.assertEqual(tr.enviados[1], ['Tej was tired.'])      # segunda vuelta, sin sustituto
        self.assertEqual(s.fallos, 1)

    def test_sin_sustituidor_es_lo_de_siempre(self):
        tr = TraductorFalso(lambda t: t.upper())
        self.assertEqual(sustitucion.traducir(tr, ['a'], None), ['A'])


class ConElTraductor(unittest.TestCase):
    def test_libro_con_ficha_y_motor_edge(self):
        tmp = Path(tempfile.mkdtemp())
        t = cargar(TRADUCTOR_MOTORES='edge', TRADUCTOR_USAR_RESPALDO='0',
                   TRADUCTOR_WORK=str(tmp / 'w'), TRADUCTOR_FICHAS=str(tmp / 'personajes.db'))
        t.WORK.mkdir()
        t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0
        libro = tmp / 'libro.epub'
        parrafos = ['Tej was tired. She sat down.', 'Ivan smiled. He was happy.',
                    'Later, Tej laughed and she waved.', 'Later, Ivan waved and he laughed.'] * 3
        epub_prueba(libro, parrafos)
        enviados = []

        def edge(req, timeout=None):
            textos = json.loads(req.data)
            enviados.extend(textos)
            return Respuesta(json.dumps([{'translations': [{'text': x.replace('was tired', 'estaba cansada')}]}
                                         for x in textos]).encode())

        with mock.patch.object(t.urllib.request, 'urlopen', edge):
            self.assertEqual(t.translate_file(str(libro), None), 0)
        # la ficha se creó sola y se usaron sustitutos
        self.assertTrue(any('Laura' in x for x in enviados))
        self.assertFalse(any('Tej' in x for x in enviados))
        import zipfile
        z = zipfile.ZipFile(tmp / 'libro (ES).epub')
        self.assertIn('Tej estaba cansada', z.read('c0.xhtml').decode())

    def test_sin_personajes(self):
        tmp = Path(tempfile.mkdtemp())
        t = cargar(TRADUCTOR_PERSONAJES='0', TRADUCTOR_FICHAS=str(tmp / 'p.db'))
        t.preparar_personajes('no-se-lee.epub', 'archivo:x', 'T', '', '')
        self.assertIsNone(t.NOMBRES)

    def test_narrador_como_contexto_para_deepl(self):
        tmp = Path(tempfile.mkdtemp())
        t = cargar(TRADUCTOR_MOTORES='deepl', DEEPL_API_KEY='k', TRADUCTOR_USAR_RESPALDO='0',
                   TRADUCTOR_FICHAS=str(tmp / 'p.db'), TRADUCTOR_WORK=str(tmp))
        c = t.fichas.abrir(tmp / 'p.db')
        c.execute("INSERT INTO libros (clave, titulo) VALUES ('archivo:x', 'T')")
        t.fichas.corregir_narrador(c, 'libro:archivo:x', persona='primera', genero='femenino')
        c.commit()
        c.close()
        t.preparar_personajes('no-se-lee.epub', 'archivo:x', 'T', '', '')
        self.assertIn('woman', t.CONTEXTO)
        cuerpos = []

        def deepl(req, timeout=None):
            cuerpo = json.loads(req.data)
            cuerpos.append(cuerpo)
            return Respuesta(json.dumps({'translations': [{'text': x} for x in cuerpo['text']]}).encode())

        t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0
        tr = t.Translator(tmp / 'cache.json')
        with mock.patch.object(t.urllib.request, 'urlopen', deepl):
            tr.translate(['I was tired.'])
        self.assertEqual(cuerpos[0]['context'], t.CONTEXTO)


if __name__ == '__main__':
    unittest.main()
