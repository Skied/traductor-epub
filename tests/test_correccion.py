"""Pruebas de la corrección por reglas del género de una narradora (español).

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
from test_narradores import epub_capitulos  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))
import correccion  # noqa: E402


def c(texto):
    return correccion.corregir(texto)[0]


class SeCorrige(unittest.TestCase):
    def test_casos(self):
        casos = {
            'Estoy cansado.': 'Estoy cansada.',
            'Me sentí tan estúpido.': 'Me sentí tan estúpida.',
            'Soy trabajador y honesto.': 'Soy trabajadora y honesto.',      # solo el primero
            'Me quedé dormido en el sofá.': 'Me quedé dormida en el sofá.',
            'Estoy un poco nervioso.': 'Estoy un poco nerviosa.',
            'Yo estaba seguro de ello.': 'Yo estaba segura de ello.',
            'Me puse rojo.': 'Me puse roja.',
            'Fui elegido para la misión.': 'Fui elegida para la misión.',
            'Sigo medio dormido.': 'Sigo medio dormida.',
            'Soy mandón, lo sé.': 'Soy mandona, lo sé.',
            'Me desperté sobresaltado.': 'Me desperté sobresaltada.',
            'Estoy solo.': 'Estoy sola.',
            'Estoy seguro de que él está cansado.': 'Estoy segura de que él está cansado.',
        }
        for antes, despues in casos.items():
            self.assertEqual(c(antes), despues, antes)

    def test_dialogo_de_la_narradora(self):
        self.assertEqual(c('“Estoy cansado”, dije.'), '“Estoy cansada”, dije.')
        self.assertEqual(c('“Estoy listo”, le susurré.'), '“Estoy lista”, le susurré.')


class NoSeToca(unittest.TestCase):
    def test_trampas(self):
        for texto in [
            'Estaba cansado.',                 # ambiguo: puede ser «él estaba»
            'Estoy pensando en ti.',           # gerundio
            'Me quedé mirando la puerta.',     # gerundio
            'Me siento mejor.',                # invariable
            'Soy el mejor.',                   # con artículo
            'Soy yo.',
            'Fui a casa.',
            'Estoy bien.',
            'Soy solo una chica.',             # «solo» adverbio
            'Fui testigo del crimen.',         # sustantivo invariable
            'Yo estaba justo allí.',           # «justo» adverbio (caso real de Shear Instinct)
            'Me siento como un idiota.',
            'Estoy de acuerdo.',
            'Él está cansado.',
        ]:
            self.assertEqual(c(texto), texto, texto)

    def test_dialogo_de_otro_personaje(self):
        texto = '“Estoy cansado”, dijo Kaiden. Me quedé callado.'
        self.assertEqual(c(texto), '“Estoy cansado”, dijo Kaiden. Me quedé callada.')

    def test_estaba_solo_si_el_original_lo_confirma(self):
        casos = [
            # (original, traducción del motor, esperado)
            ('I was worried.', 'Estaba preocupado.', 'Estaba preocupada.'),
            ('I was so tired that I fell asleep.', 'Estaba tan cansado que me dormí.',
             'Estaba tan cansada que me dormí.'),
            ('I felt stupid.', 'Me sentía estúpido.', 'Me sentía estúpida.'),
            # otro sujeto con «was» en el original: no se toca «estaba»
            ('I was tired and he was worried.', 'Estaba cansado y él estaba preocupado.',
             'Estaba cansado y él estaba preocupado.'),
            ('I was there, and everything was dark.', 'Yo estaba allí, y todo estaba oscuro.',
             'Yo estaba allí, y todo estaba oscuro.'),
            ('Kaiden was tired.', 'Kaiden estaba cansado.', 'Kaiden estaba cansado.'),
            # sujeto explícito delante en español
            ('I was sure Kaiden was right.', 'Estaba seguro de que Kaiden estaba equivocado.',
             'Estaba seguro de que Kaiden estaba equivocado.'),
        ]
        for src, dst, esperado in casos:
            self.assertEqual(correccion.aplicar([src], [dst])[0][0], esperado, src)

    def test_solo_si_el_original_esta_en_primera_persona(self):
        out, cambios = correccion.aplicar(['He was tired.', 'I was tired.'],
                                          ['Estoy cansado.', 'Estoy cansado.'])
        self.assertEqual(out, ['Estoy cansado.', 'Estoy cansada.'])
        self.assertEqual(len(cambios), 1)


class EnElTraductor(unittest.TestCase):
    def test_solo_en_los_capitulos_de_la_narradora(self):
        tmp = Path(tempfile.mkdtemp())
        libro = tmp / 'libro.epub'
        ANNA = ['I opened the door. I was tired.', 'Later, Mark smiled at me. He was nervous.',
                'I sat down and I told Mark everything, and I knew he understood. I smiled.']
        MARK = ['I waited outside. I was tired.', 'Later, Anna came out. She looked at me.',
                'I took her hand and Anna laughed, and I knew she was happy. I smiled.']
        epub_capitulos(libro, [('Anna', ANNA), ('Mark', MARK), ('Anna', ANNA), ('Mark', MARK)])
        t = cargar(TRADUCTOR_MOTORES='edge', TRADUCTOR_USAR_RESPALDO='0',
                   TRADUCTOR_WORK=str(tmp / 'w'), TRADUCTOR_FICHAS=str(tmp / 'p.db'))
        t.WORK.mkdir()
        t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0

        def edge(req, timeout=None):     # traduce «I was tired» siempre en masculino, como Edge
            textos = json.loads(req.data)
            return Respuesta(json.dumps([{'translations': [{'text': x.replace('I was tired', 'Estaba cansado')
                                                                  .replace('I opened the door.', 'Abrí la puerta.')
                                                                  .replace('I waited outside.', 'Esperé fuera.')
                                                                  .replace('Estaba cansado', 'Estoy cansado')}]}
                                         for x in textos]).encode())

        with mock.patch.object(t.urllib.request, 'urlopen', edge):
            self.assertEqual(t.translate_file(str(libro), None), 0)
        z = zipfile.ZipFile(tmp / 'libro (ES).epub')
        self.assertIn('Estoy cansada', z.read('c0.xhtml').decode())      # capítulo de Anna
        self.assertIn('Estoy cansado', z.read('c1.xhtml').decode())      # capítulo de Mark
        self.assertIn('Estoy cansada', z.read('c2.xhtml').decode())
        self.assertEqual(len(t.CAMBIOS), 2)

    def test_se_puede_desactivar(self):
        t = cargar(TRADUCTOR_CORRECCION_GENERO='0')
        self.assertFalse(t.CORRECCION)


if __name__ == '__main__':
    unittest.main()
