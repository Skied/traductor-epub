"""Pruebas de los motores de IA (Claude y ChatGPT) con clientes simulados: no se
conectan a ningún servicio ni gastan cuota. Necesitan los SDK instalados.

    python3 -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_motores import cargar  # noqa: E402

try:
    import anthropic  # noqa: F401
    import openai  # noqa: F401
    HAY_SDK = True
except ImportError:
    HAY_SDK = False


def respuesta_claude(traducciones, stop='end_turn'):
    return NS(stop_reason=stop, content=[NS(type='text', text=json.dumps({'translations': traducciones}))])


class ClienteClaude:
    def __init__(self, respuesta):
        self.peticiones = []
        self.respuesta = respuesta
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        self.peticiones.append(kw)
        r = self.respuesta
        return r(kw) if callable(r) else r


class ClienteOpenAI:
    def __init__(self, traducciones=None, rechazo=False):
        self.peticiones = []
        self.traducciones = traducciones
        self.rechazo = rechazo
        self.responses = NS(create=self._create)

    def _create(self, **kw):
        self.peticiones.append(kw)
        parte = NS(type='refusal', refusal='no') if self.rechazo else NS(type='output_text')
        return NS(output=[NS(type='message', content=[parte])], status='completed',
                  output_text=json.dumps({'translations': self.traducciones or []}))


@unittest.skipUnless(HAY_SDK, 'faltan los SDK anthropic/openai')
class Motores(unittest.TestCase):
    def preparar(self, **env):
        base = {'TRADUCTOR_USAR_RESPALDO': '0', 'ANTHROPIC_API_KEY': 'k', 'OPENAI_API_KEY': 'k'}
        base.update(env)
        t = cargar(**base)
        t.motores_ia._clientes.clear()
        # las claves se comprueban al configurar los motores (no al importar)
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': 'k', 'OPENAI_API_KEY': 'k'}):
            t.Translator.ENGINES = t.configurar_motores()
        t.Translator.engine = 0
        t.Translator.pagado = 0
        return t, t.Translator(Path(tempfile.mkdtemp()) / 'cache.json')

    def test_claude_peticion(self):
        t, tr = self.preparar(TRADUCTOR_MOTORES='claude', TRADUCTOR_DESTINO='fr')
        cliente = ClienteClaude(lambda kw: respuesta_claude(
            ['FR:' + s for s in json.loads(kw['messages'][0]['content'])['segments']]))
        t.motores_ia._clientes['claude'] = cliente
        self.assertEqual(tr.translate(['Hello', 'World']), ['FR:Hello', 'FR:World'])
        kw = cliente.peticiones[0]
        self.assertEqual(kw['model'], 'claude-opus-5-5')
        self.assertEqual(kw['fallbacks'], 'default')                 # reserva ante rechazos
        self.assertEqual(kw['output_config']['effort'], 'medium')
        self.assertEqual(kw['output_config']['format']['type'], 'json_schema')
        cuerpo = json.loads(kw['messages'][0]['content'])
        self.assertTrue(cuerpo['target_language'].startswith('fr ('))
        self.assertEqual(cuerpo['segments'], ['Hello', 'World'])
        self.assertEqual(t.Translator.pagado, 10)                    # cuenta para el tope de pago

    def test_claude_modelo_sin_reserva(self):
        t, tr = self.preparar(TRADUCTOR_MOTORES='claude')
        t.motores_ia.CLAUDE_MODEL = 'claude-haiku-5-5'
        try:
            cliente = ClienteClaude(respuesta_claude(['x']))
            t.motores_ia._clientes['claude'] = cliente
            tr.translate(['Hi'])
            self.assertNotIn('fallbacks', cliente.peticiones[0])
            self.assertEqual(cliente.peticiones[0]['model'], 'claude-haiku-5-5')
        finally:
            t.motores_ia.CLAUDE_MODEL = 'claude-opus-5-5'

    def test_numero_de_traducciones_incorrecto_se_reintenta(self):
        t, tr = self.preparar(TRADUCTOR_MOTORES='claude')
        respuestas = [respuesta_claude(['solo una']), respuesta_claude(['a', 'b'])]
        cliente = ClienteClaude(lambda kw: respuestas.pop(0))
        t.motores_ia._clientes['claude'] = cliente
        self.assertEqual(tr.translate(['One', 'Two']), ['a', 'b'])
        self.assertEqual(len(cliente.peticiones), 2)

    def test_rechazo_pasa_al_siguiente_motor(self):
        t, tr = self.preparar(TRADUCTOR_MOTORES='claude,edge')
        t.motores_ia._clientes['claude'] = ClienteClaude(respuesta_claude([], stop='refusal'))

        def edge(req, timeout=None):
            from test_motores import Respuesta
            return Respuesta(json.dumps([{'translations': [{'text': 'ED'}]} for _ in json.loads(req.data)]).encode())

        with mock.patch.object(t.urllib.request, 'urlopen', edge):
            self.assertEqual(tr.translate(['Hello']), ['ED'])

    def test_openai_peticion_y_alias(self):
        t, tr = self.preparar(TRADUCTOR_MOTORES='chatgpt', TRADUCTOR_DESTINO='eu')
        cliente = ClienteOpenAI(['Kaixo'])
        t.motores_ia._clientes['openai'] = cliente
        self.assertEqual([e[0] for e in t.Translator.ENGINES], ['ChatGPT'])
        self.assertEqual(tr.translate(['Hello']), ['Kaixo'])
        kw = cliente.peticiones[0]
        self.assertEqual(kw['model'], 'gpt-6.2-astra')
        self.assertTrue(kw['text']['format']['strict'])
        self.assertTrue(json.loads(kw['input'])['target_language'].startswith('eu ('))

    def test_openai_rechazo(self):
        t, tr = self.preparar(TRADUCTOR_MOTORES='openai')
        t.motores_ia._clientes['openai'] = ClienteOpenAI(rechazo=True)
        with self.assertRaises(t.Stop):
            tr.translate(['Hello'])

    def test_sin_clave_se_omite(self):
        t = cargar(TRADUCTOR_MOTORES='claude,openai,edge', TRADUCTOR_USAR_RESPALDO='0')
        sin_claves = {k: v for k, v in os.environ.items()
                      if k not in ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'OPENAI_API_KEY')}
        with mock.patch.dict(os.environ, sin_claves, clear=True):
            self.assertEqual([e[0] for e in t.configurar_motores()], ['Edge'])


class Idiomas(unittest.TestCase):
    def test_la_ia_admite_cualquier_idioma_conocido(self):
        t = cargar()
        idiomas = t.idiomas
        self.assertEqual(idiomas.codigo('claude', 'eu'), 'eu')
        self.assertEqual(idiomas.codigo('openai', 'auto', 'origen'), 'auto')
        self.assertIsNone(idiomas.codigo('claude', 'xx'))
        self.assertIsNone(idiomas.codigo('claude', 'auto'))


if __name__ == '__main__':
    unittest.main()
