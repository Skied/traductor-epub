"""Idiomas que admite cada motor y conversión de códigos al formato de cada uno.

Los datos (idiomas.json) se generan desde las fuentes oficiales con
herramientas/actualizar_idiomas.py. Los códigos se escriben como en Google o
BCP 47 (es, fr, pt-BR, zh-CN, zh-Hant...) y aquí se pasan al formato de cada
motor: Edge usa zh-Hans/zh-Hant, Google zh-CN/zh-TW e iw, DeepL ZH-HANS/PT-BR...
"""
import json
from pathlib import Path

DATOS = json.loads((Path(__file__).resolve().parent / 'idiomas.json').read_text('utf-8'))
AUTO = 'auto'

# equivalencias entre motores, en orden de preferencia (todo en minúsculas)
EQUIVALENTES = {
    'zh': ['zh-hans', 'zh-cn'], 'zh-cn': ['zh-hans', 'zh'], 'zh-hans': ['zh-cn', 'zh'],
    'zh-sg': ['zh-hans', 'zh-cn', 'zh'],
    'zh-tw': ['zh-hant', 'zh'], 'zh-hant': ['zh-tw', 'zh'], 'zh-hk': ['zh-hant', 'zh-tw', 'zh'],
    'he': ['iw'], 'iw': ['he'],
    'fil': ['tl'], 'tl': ['fil'],
    'nb': ['no'], 'no': ['nb'],
    'jv': ['jw'], 'jw': ['jv'],
    'sr': ['sr-cyrl'], 'sr-cyrl': ['sr'], 'sr-latn': ['sr'],
    'mn': ['mn-cyrl'], 'mn-cyrl': ['mn'],
    'pt': ['pt-br'], 'pt-br': ['pt'],
}
# se escriben de derecha a izquierda
RTL = {'ar', 'he', 'iw', 'fa', 'prs', 'ur', 'ps', 'yi', 'dv', 'ckb', 'ug', 'sd', 'syr'}

MOTORES = ('edge', 'google', 'google-cloud', 'deepl')
# los modelos de IA traducen entre cualquier par de idiomas: reciben el código tal cual
IA = ('claude', 'openai')


def _lista(motor, rol):
    if motor == 'google-cloud':
        motor = 'google'
    datos = DATOS[motor]
    if isinstance(datos, dict):              # DeepL distingue origen y destino
        datos = datos['origen' if rol == 'origen' else 'destino']
    return {c.lower(): c for c in datos}


def normalizar(code):
    """'PT-br' -> 'pt-BR', 'zh-hans' -> 'zh-Hans', 'Auto' -> 'auto'."""
    partes = (code or '').strip().replace('_', '-').split('-')
    if not partes[0]:
        return ''
    out = [partes[0].lower()]
    for p in partes[1:]:
        out.append(p.title() if len(p) == 4 else p.upper() if len(p) <= 3 else p.lower())
    return '-'.join(out)


def base(code):
    return normalizar(code).split('-')[0]


def codigo(motor, code, rol='destino'):
    """Código del idioma en el formato del motor, o None si no lo admite.
    El origen puede ser 'auto' (detección automática)."""
    code = normalizar(code)
    if rol == 'origen' and code == AUTO:
        return AUTO
    if motor in IA:
        return code if code and code != AUTO and conocido(code) else None
    disponibles = _lista(motor, rol)
    bajo = code.lower()
    for c in [bajo] + EQUIVALENTES.get(bajo, []) + [base(code)]:
        if c in disponibles:
            return disponibles[c]
    return None


def conocido(code):
    code = normalizar(code)
    return code == AUTO or any(codigo(m, code) for m in MOTORES)


def nombre(code):
    code = normalizar(code)
    if code == AUTO:
        return 'detección automática'
    candidatos = [code.lower()] + EQUIVALENTES.get(code.lower(), []) + [base(code)]
    for nombres in (DATOS['nombres'], DATOS.get('nombres_en', {})):   # mejor en español
        for c in candidatos:
            if c in nombres:
                return nombres[c]
    return code


def es_rtl(code):
    return base(code) in RTL


def tabla():
    """Filas (código, nombre, edge, google, deepl) de todos los idiomas conocidos."""
    codigos = {}
    for motor in ('edge', 'google', 'deepl'):
        for c in _lista(motor, 'destino').values():
            codigos.setdefault(normalizar(c), None)
    filas = []
    for c in sorted(codigos, key=str.lower):
        filas.append((c, nombre(c), codigo('edge', c), codigo('google', c), codigo('deepl', c)))
    return filas
