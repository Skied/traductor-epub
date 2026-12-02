"""Pruebas de la detección de personajes y de la base de datos de fichas.

    python3 -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'traductor'))
import fichas  # noqa: E402
import personajes  # noqa: E402

TERCERA = [
    'Elena Vance opened the door of the old house in London. She was tired after the long trip.',
    'Marcus waited in the kitchen. He had made coffee for both of them.',
    '"You look exhausted," Marcus said. He poured a cup and handed it to her.',
    'Elena smiled. She took the cup without a word.',
    'Later, Elena walked to the window and she looked at the rain over London.',
    'Marcus followed her. He knew that Mr. Darcy would arrive soon.',
    'When Mr. Darcy finally knocked, Elena let him in. She did not trust him.',
    'Darcy took off his coat. He sat down near the fire.',
    'Mom called from London that night, and Elena told her everything.',
    'They had left London years ago. Mom still missed it.',
    'Mom laughed when Marcus took the phone.',
]

PRIMERA = [
    'I woke up early that morning. I could hear the rain on the roof.',
    'I walked to the station and I bought a ticket. I was nervous.',
    'Anna was waiting for me there. She waved when I arrived.',
    'I had not seen Anna for years. She looked older.',
    'I told her about my new job and I showed her the photos.',
    'Anna listened carefully. She asked me if I was happy.',
    'I said yes, but I was not sure.',
] * 3


def por_nombre(resultado):
    return {p['nombre']: p for p in resultado['personajes']}


class Deteccion(unittest.TestCase):
    def test_personajes_y_genero(self):
        r = personajes.analizar(TERCERA)
        p = por_nombre(r)
        self.assertEqual(p['Elena']['genero'], personajes.FEM)
        self.assertEqual(p['Marcus']['genero'], personajes.MASC)
        self.assertEqual(p['Darcy']['genero'], personajes.MASC)       # «Mr.» y «he»
        self.assertEqual(p['Mom']['genero'], personajes.FEM)          # parentesco
        self.assertGreater(p['Elena']['confianza'], 0)               # baja: el texto es corto
        self.assertGreater(p['Darcy']['confianza'], p['Elena']['confianza'])   # «Mr.» suma

    def test_agrupa_nombre_completo_y_tratamiento(self):
        p = por_nombre(personajes.analizar(TERCERA))
        self.assertIn('Elena Vance', p['Elena']['alias'])
        self.assertIn('Mr Darcy', p['Darcy']['alias'])
        self.assertNotIn('Elena Vance', p)                           # no sale dos veces

    def test_lugares_no_son_personajes(self):
        r = personajes.analizar(TERCERA)
        self.assertIn('London', r['lugares'])
        self.assertNotIn('London', por_nombre(r))

    def test_palabras_comunes_no_son_personajes(self):
        nombres = set(por_nombre(personajes.analizar(TERCERA)))
        for comun in ('She', 'He', 'When', 'Later', 'They', 'You'):
            self.assertNotIn(comun, nombres)

    def test_narrador(self):
        self.assertEqual(personajes.analizar(TERCERA)['narrador']['persona'], 'tercera')
        r = personajes.analizar(PRIMERA)
        self.assertEqual(r['narrador']['persona'], 'primera')
        self.assertEqual(r['narrador']['genero'], personajes.DESC)    # no se adivina
        self.assertEqual(por_nombre(r)['Anna']['genero'], personajes.FEM)
        self.assertNotEqual(r['narrador'].get('posible_nombre'), 'Anna')  # Anna lleva «she»

    def test_limpia_palabras_delante_y_descarta_adjetivos(self):
        texto = TERCERA + [
            'Though Elena was late, nobody minded. She was always late, though.',
            'It was cold, though the sun was out.',
            'Assuming Marcus was right, they would leave. He usually was, assuming nothing changed.',
            'They kept assuming the worst.',
        ] + ['The Imperial %s met at dawn, and the Imperial %s waited.' % (a, b)
             for a, b in (('Service', 'Court'), ('Fleet', 'Guard'), ('Council', 'Navy'))] * 2
        p = por_nombre(personajes.analizar(texto))
        self.assertNotIn('Though Elena', p['Elena']['alias'])
        self.assertNotIn('Assuming Marcus', p['Marcus']['alias'])
        self.assertNotIn('Imperial', p)

    def test_dialogo_en_primera_persona_no_engana(self):
        # «I» dentro de los diálogos no convierte en primera persona la narración
        texto = ['"I am tired," Elena said. She sat down.', '"I know," Marcus said. He smiled.'] * 15
        self.assertEqual(personajes.analizar(texto)['narrador']['persona'], 'tercera')


class Fichas(unittest.TestCase):
    def setUp(self):
        self.c = fichas.abrir(Path(tempfile.mkdtemp()) / 'personajes.db')
        self.r = personajes.analizar(TERCERA)

    def test_guardar_y_leer(self):
        amb = fichas.guardar_analisis(self.c, 'archivo:abc', 'Libro', '', '', 'en', self.r)
        self.assertEqual(amb, 'libro:archivo:abc')
        f = fichas.ficha(self.c, 'archivo:abc')
        self.assertEqual({p['nombre'] for p in f['personajes']}, {p['nombre'] for p in self.r['personajes']})

    def test_lo_corregido_no_se_sobrescribe(self):
        amb = fichas.guardar_analisis(self.c, 'archivo:abc', 'Libro', '', '', 'en', self.r)
        fichas.corregir_personaje(self.c, amb, 'Marcus', genero='femenino', traducir=1, traduccion='Marca')
        fichas.corregir_narrador(self.c, amb, genero='femenino')
        fichas.guardar_analisis(self.c, 'archivo:abc', 'Libro', '', '', 'en', self.r)   # nuevo análisis
        f = fichas.ficha(self.c, 'archivo:abc')
        marcus = next(p for p in f['personajes'] if p['nombre'] == 'Marcus')
        self.assertEqual((marcus['genero'], marcus['traduccion'], marcus['origen']),
                         ('femenino', 'Marca', 'usuario'))
        self.assertEqual(f['narrador']['genero'], 'femenino')

    def test_un_libro_con_poca_informacion_no_pisa_a_otro(self):
        fichas.guardar_analisis(self.c, 'calibre:u:1', 'Parte 1', 'Saga', '1', 'en', self.r)
        # en la segunda parte Elena apenas sale y el análisis no sabe su género
        pobre = {'narrador': self.r['narrador'], 'personajes': [
            {'nombre': 'Elena', 'alias': ['Ellie'], 'genero': 'desconocido', 'confianza': 0.0, 'menciones': 2}]}
        fichas.guardar_analisis(self.c, 'calibre:u:2', 'Parte 2', 'Saga', '2', 'en', pobre)
        elena = next(p for p in fichas.ficha(self.c, 'calibre:u:2', 'Saga')['personajes']
                     if p['nombre'] == 'Elena')
        self.assertEqual(elena['genero'], 'femenino')
        self.assertEqual(elena['menciones'], 5)
        self.assertIn('Ellie', elena['alias'])                         # los alias sí se suman

    def test_la_serie_comparte_personajes(self):
        fichas.guardar_analisis(self.c, 'calibre:u:1', 'Parte 1', 'La Saga', '1', 'en', self.r)
        fichas.corregir_personaje(self.c, fichas.ambito('calibre:u:1', 'La Saga'), 'Elena', genero='femenino')
        # la segunda parte ve los personajes (y las correcciones) de la primera
        f = fichas.ficha(self.c, 'calibre:u:2', 'La Saga')
        self.assertIn('Elena', {p['nombre'] for p in f['personajes']})
        self.assertEqual(f['ambito'], 'serie:la saga')


if __name__ == '__main__':
    unittest.main()
