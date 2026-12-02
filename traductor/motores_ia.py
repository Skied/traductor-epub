"""Motores de traducción con modelos de IA: Claude (Anthropic) y ChatGPT (OpenAI).

Cada lote de fragmentos HTML se envía en una sola petición y se pide la
respuesta con un esquema JSON fijo ({"translations": [...]}) para recibir
exactamente una traducción por fragmento y en el mismo orden.

Usan los SDK oficiales (pip install anthropic / pip install openai), que se
importan solo si se usa el motor. Configuración:
  ANTHROPIC_API_KEY   clave de Claude          CLAUDE_MODEL   (claude-opus-5-5)
                                               CLAUDE_EFFORT  (medium)
  OPENAI_API_KEY      clave de OpenAI          OPENAI_MODEL   (gpt-6.2-astra)
"""
import json
import os

CLAUDE_MODEL = os.environ.get('CLAUDE_MODEL', '').strip() or 'claude-opus-5-5'
CLAUDE_EFFORT = os.environ.get('CLAUDE_EFFORT', '').strip() or 'medium'
OPENAI_MODEL = os.environ.get('OPENAI_MODEL', '').strip() or 'gpt-6.2-astra'

# Modelos de Claude que admiten la reserva automática del servidor cuando el modelo
# rechaza una petición por sus filtros de seguridad (fallbacks: "default")
CLAUDE_CON_RESERVA = {'claude-opus-5-5', 'claude-opus-5', 'claude-sonnet-5-5',
                      'claude-fable-5-1', 'claude-fable-5-2'}

SISTEMA = """You are a professional literary translator. You receive a JSON object with a \
source language, a target language and a list of text segments taken, in order, from a book. \
Translate every segment into the target language with natural, fluent and faithful literary \
style, keeping names, tone and terminology consistent across segments.

Rules:
- Return exactly one translation per segment, in the same order, in "translations".
- Segments are HTML fragments: keep every HTML tag, attribute and entity (such as &amp;, \
&lt; or &#160;) exactly as written, and translate only the human-readable text.
- Tags like <x1>…</x1> or <x2/> mark formatting (italics, bold, line breaks): keep each one \
exactly once, around the translated words that correspond to the original ones.
- Characters from the Unicode private use area (U+E000 and U+E001, with a number between \
them) are placeholders: copy them unchanged, in the matching position of the translation.
- Do not merge, split, add or omit segments, and do not add notes or explanations.
- If a segment has nothing to translate (numbers, symbols, names), return it unchanged.
- If the source language is "auto", detect it from the text.
- If the request has "notes" (for example the narrator's gender), follow them."""

ESQUEMA = {
    'type': 'object',
    'properties': {'translations': {'type': 'array', 'items': {'type': 'string'}}},
    'required': ['translations'],
    'additionalProperties': False,
}


class Rechazo(Exception):
    """Fallo que no se arregla reintentando (clave, cuota, petición): se pasa al siguiente motor."""


class Temporal(Exception):
    """Fallo pasajero (red, saturación, respuesta incompleta): se reintenta."""


def disponible(motor):
    """(True, '') si el motor se puede usar; si no, (False, motivo)."""
    if motor == 'claude':
        sdk, claves = 'anthropic', ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN')
    else:
        sdk, claves = 'openai', ('OPENAI_API_KEY',)
    if not any(os.environ.get(c, '').strip() for c in claves):
        return False, 'falta la clave (%s)' % claves[0]
    try:
        __import__(sdk)
    except ImportError:
        return False, 'falta la librería: pip install %s' % sdk
    return True, ''


def _peticion(texts, origen, destino, notas=''):
    datos = {'source_language': origen, 'target_language': destino, 'segments': texts}
    if notas:
        datos['notes'] = notas            # p. ej. el género del narrador
    return json.dumps(datos, ensure_ascii=False)


def _leer(texto, n):
    try:
        out = json.loads(texto)['translations']
    except (ValueError, KeyError, TypeError) as e:
        raise Temporal('respuesta que no es el JSON esperado (%s)' % e)
    if len(out) != n or not all(isinstance(t, str) for t in out):
        raise Temporal('ha devuelto %d traducciones para %d fragmentos' % (len(out), n))
    return out


_clientes = {}


# ------------------------------------------------------------------ Claude

def claude(texts, origen, destino, notas=''):
    import anthropic
    if 'claude' not in _clientes:
        _clientes['claude'] = anthropic.Anthropic(timeout=600, max_retries=2)
    client = _clientes['claude']
    extra = {}
    if CLAUDE_MODEL in CLAUDE_CON_RESERVA:
        # si el modelo rechaza un fragmento por sus filtros, el servidor lo repite con otro modelo
        extra = {'betas': ['server-side-fallback-2026-07-01'], 'fallbacks': 'default'}
    try:
        resp = client.beta.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=16000,
            system=SISTEMA,
            messages=[{'role': 'user', 'content': _peticion(texts, origen, destino, notas)}],
            output_config={'effort': CLAUDE_EFFORT,
                           'format': {'type': 'json_schema', 'schema': ESQUEMA}},
            **extra)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError,
            anthropic.NotFoundError, anthropic.BadRequestError) as e:
        raise Rechazo('Claude: %s' % (getattr(e, 'message', None) or e))
    except anthropic.RateLimitError as e:
        raise Temporal('Claude saturado o límite de peticiones (%s)' % e.status_code)
    except (anthropic.APIConnectionError, anthropic.APIStatusError) as e:
        raise Temporal('Claude: %s' % e)
    if resp.stop_reason == 'refusal':
        raise Rechazo('Claude se ha negado a traducir este fragmento')
    if resp.stop_reason == 'max_tokens':
        raise Temporal('respuesta cortada por longitud')
    texto = next((b.text for b in resp.content if b.type == 'text'), '')
    return _leer(texto, len(texts))


# ------------------------------------------------------------------ OpenAI

def openai(texts, origen, destino, notas=''):
    import openai as sdk
    if 'openai' not in _clientes:
        _clientes['openai'] = sdk.OpenAI(timeout=600, max_retries=2)
    client = _clientes['openai']
    try:
        resp = client.responses.create(
            model=OPENAI_MODEL,
            instructions=SISTEMA,
            input=_peticion(texts, origen, destino, notas),
            text={'format': {'type': 'json_schema', 'name': 'traducciones',
                             'schema': ESQUEMA, 'strict': True}})
    except sdk.RateLimitError as e:
        cuerpo = getattr(e, 'body', None) or {}
        if isinstance(cuerpo, dict) and (cuerpo.get('code') or (cuerpo.get('error') or {}).get('code')) \
                == 'insufficient_quota':
            raise Rechazo('OpenAI: cuota agotada')
        raise Temporal('OpenAI saturado o límite de peticiones')
    except (sdk.AuthenticationError, sdk.PermissionDeniedError,
            sdk.NotFoundError, sdk.BadRequestError) as e:
        raise Rechazo('OpenAI: %s' % (getattr(e, 'message', None) or e))
    except (sdk.APIConnectionError, sdk.APIStatusError) as e:
        raise Temporal('OpenAI: %s' % e)
    for item in resp.output or []:
        if getattr(item, 'type', '') == 'message':
            for parte in item.content or []:
                if getattr(parte, 'type', '') == 'refusal':
                    raise Rechazo('ChatGPT se ha negado a traducir este fragmento')
    if getattr(resp, 'status', '') == 'incomplete':
        raise Temporal('respuesta incompleta')
    return _leer(resp.output_text, len(texts))
