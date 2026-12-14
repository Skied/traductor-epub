#!/usr/bin/env python3
"""Traductor de libros EPUB (por defecto inglés -> castellano; TRADUCTOR_ORIGEN y
TRADUCTOR_DESTINO, o --de / --a, eligen otros idiomas: --idiomas los lista).

Lee la estantería «Libros pendientes de traducir» de Calibre-Web, traduce el
EPUB de cada libro y lo añade a la biblioteca como libro aparte
«Título (ES)», con el idioma de destino y la etiqueta «Translated». Al terminar saca
el original de la estantería de pendientes, lo archiva y lo pasa a
«Libros traducidos».

Con TRADUCTOR_IMPORTACION (Calibre-Web Automated) el libro traducido, con sus
metadatos dentro del EPUB, se deja en la carpeta de importación en vez de
añadirlo con calibredb, y se espera a que aparezca en la biblioteca.

Lo traducido se guarda en caché por libro, así que si se corta (fin de la
ventana nocturna, error de red) la noche siguiente continúa donde lo dejó.

Motores de traducción (TRADUCTOR_MOTORES, en orden de preferencia; si uno
falla o se queda sin cuota se pasa al siguiente):
  deepl          DeepL API, de pago o plan gratuito (DEEPL_API_KEY)
  google-cloud   Google Cloud Translation, de pago (GOOGLE_API_KEY)
  claude         Claude, modelo de IA de Anthropic, de pago (ANTHROPIC_API_KEY)
  openai         ChatGPT, modelo de IA de OpenAI, de pago (OPENAI_API_KEY; alias chatgpt)
  edge           traductor gratuito de Microsoft Edge (el del plugin Ebook Translator)
  google         traductor gratuito de Google
Por defecto: edge,google. Detrás se añaden los gratuitos de TRADUCTOR_RESPALDO
(por defecto edge,google, en ese orden) para cuando los anteriores fallan o se
quedan sin cuota; con TRADUCTOR_USAR_RESPALDO=0 no se usan y la traducción se
para hasta la siguiente pasada. TRADUCTOR_LIMITE_PAGO limita los caracteres que
se envían a los motores de pago en cada pasada (0 = sin límite).

Uso:
  Por archivo (no toca ninguna biblioteca de Calibre):
  traducir.py libro.epub [-o salida.epub] [--motores deepl] [--sin-respaldo]
  traducir.py --pendientes         lista las traducciones que se cortaron
  traducir.py --continuar [N]      retoma la última (o la N) por donde se quedó

  Modo Calibre-Web (el que usa Docker; modifica la biblioteca):
  traducir.py --estanteria         procesa la estantería
  traducir.py --book ID [--library RUTA] [--no-shelf]   un libro concreto (pruebas)
"""
import argparse
import collections
import datetime
import hashlib
import html
import html.entities
import io
import json
import os
import posixpath
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from lxml import etree

import conversor
import correccion
import fichas
import fuentes
import idiomas
import motores_ia
import personajes
import sustitucion

LIBRARY = os.environ.get('TRADUCTOR_LIBRARY', '/srv/calibre/Mi Biblioteca')
APP_DB = os.environ.get('TRADUCTOR_APP_DB', '/var/lib/calibre-web/app.db')
SHELF = os.environ.get('TRADUCTOR_SHELF', 'Libros pendientes de traducir')
DONE_SHELF = os.environ.get('TRADUCTOR_DONE_SHELF', 'Libros traducidos')
WORK = Path(os.environ.get('TRADUCTOR_WORK', '/var/lib/traductor'))
TAG = 'Translated'
# idiomas de origen ('auto' = detectarlo) y destino; ver --idiomas
SRC = idiomas.normalizar(os.environ.get('TRADUCTOR_ORIGEN', 'en')) or 'en'
DST = idiomas.normalizar(os.environ.get('TRADUCTOR_DESTINO', 'es')) or 'es'
# lo que se añade al título del libro traducido; por defecto « (ES)», « (FR)», « (PT-BR)»...
SUFIJO = os.environ.get('TRADUCTOR_SUFIJO')


def sufijo():
    return SUFIJO if SUFIJO is not None else ' (%s)' % DST.upper()


EDGE = 'https://edge.microsoft.com/translate/translatetext?isEnterpriseClient=false'
EDGE_URL = os.environ.get('TRADUCTOR_EDGE_URL')   # URL completa, solo para pruebas
GOOGLE = 'https://translate.googleapis.com/translate_a/single'

# Motores de pago (solo se usan si están en TRADUCTOR_MOTORES y tienen clave)
DEEPL_KEY = os.environ.get('DEEPL_API_KEY', '').strip()
# las claves del plan gratuito de DeepL terminan en «:fx» y usan otro servidor
DEEPL_URL = os.environ.get('DEEPL_API_URL') or (
    'https://api-free.deepl.com/v2/translate' if DEEPL_KEY.endswith(':fx')
    else 'https://api.deepl.com/v2/translate')
DEEPL_FORMALITY = os.environ.get('DEEPL_FORMALITY', '').strip()   # more / less / prefer_more / prefer_less
GOOGLE_CLOUD_KEY = os.environ.get('GOOGLE_API_KEY', '').strip()
GOOGLE_CLOUD = 'https://translation.googleapis.com/language/translate/v2'
MOTORES = os.environ.get('TRADUCTOR_MOTORES', 'edge,google')
# gratuitos que se añaden detrás de TRADUCTOR_MOTORES, en este orden, para cuando
# los anteriores fallan o se quedan sin cuota; TRADUCTOR_USAR_RESPALDO=0 los desactiva
RESPALDO = os.environ.get('TRADUCTOR_RESPALDO', 'edge,google')
USAR_RESPALDO = os.environ.get('TRADUCTOR_USAR_RESPALDO', '1').strip().lower() not in ('0', 'no', 'false', 'off')
# herramienta para pasar a EPUB los archivos sueltos: auto, calibre, pandoc o mobi
CONVERSOR = os.environ.get('TRADUCTOR_CONVERSOR', 'auto').strip().lower() or 'auto'
# Carpeta de importación (Calibre-Web Automated): si se indica, el libro traducido
# se deja ahí en vez de añadirlo con calibredb, y se espera a que aparezca en la biblioteca
IMPORTACION = os.environ.get('TRADUCTOR_IMPORTACION', '').strip()
# Fuentes que sustituyen a las incrustadas a las que les faltan letras de la traducción
# («Í», «Ú», «Ñ»...): una carpeta para las que tienen remates y otra para las que no, con
# la normal, la cursiva, la negrita y la negrita cursiva (.ttf u .otf). Vacío: Literata y
# Source Sans 3 (tipografias/). «no»: se usa la del otro tipo; con los dos en «no» se
# quitan sin sustituir y el lector usa la suya.


def _carpeta_fuentes(variable, defecto):
    v = os.environ.get(variable, '').strip()
    if v.lower() in ('0', 'no', 'false', 'off'):
        return ''
    return v or str(Path(__file__).resolve().parent / 'tipografias' / defecto)


FUENTES = _carpeta_fuentes('TRADUCTOR_FUENTES', 'con-remates')
FUENTES_SIN_REMATES = _carpeta_fuentes('TRADUCTOR_FUENTES_SIN_REMATES', 'sin-remates')
# usar la ficha de personajes al traducir (nombres sustitutos y narrador como contexto)
PERSONAJES = os.environ.get('TRADUCTOR_PERSONAJES', '1').strip().lower() not in ('0', 'no', 'false', 'off')
NOMBRES = None        # sustitucion.Sustituidor del libro que se está traduciendo
VOCABULARIO = None    # palabras del libro que se está traduciendo (para las letras capitulares)
CONTEXTO = ''         # nota para los motores que admiten contexto (DeepL, IA)
CONTEXTO_LIBRO = ''   # la del libro entero
CONTEXTOS = {}        # la de cada capítulo cuando cada uno lo narra un personaje distinto
# corrección por reglas del género de una narradora en primera persona (español)
CORRECCION = os.environ.get('TRADUCTOR_CORRECCION_GENERO', '1').strip().lower() not in ('0', 'no', 'false', 'off')
GENERO_LIBRO = ''     # género del narrador del libro (si es uno solo)
GENEROS = {}          # género del narrador de cada capítulo
NARRADORA = False     # el capítulo que se está traduciendo lo narra una mujer
CAMBIOS = []          # correcciones hechas en el libro: [(antes, después)]
FORMATO = {'conservado': 0, 'perdido': 0}   # fragmentos con etiquetas: formato conservado o no
VER_CORRECCIONES = os.environ.get('TRADUCTOR_VER_CORRECCIONES', '').strip().lower() in ('1', 'si', 'sí', 'yes', 'true')
ESPERA_IMPORTACION = int(os.environ.get('TRADUCTOR_ESPERA_IMPORTACION', '600') or 600)
LIMITE_PAGO = int(os.environ.get('TRADUCTOR_LIMITE_PAGO', '0') or 0)
BATCH_ITEMS = 25          # fragmentos por petición
BATCH_CHARS = 6000        # caracteres por petición
PAUSE = 0.6               # segundos entre peticiones (no saturar el servicio)

XHTML = 'http://www.w3.org/1999/xhtml'
OPS = 'http://www.idpf.org/2007/ops'
NS = {'h': XHTML}
BLOCK = {
    'p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'ul', 'ol', 'dl', 'dt',
    'dd', 'blockquote', 'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th',
    'caption', 'figure', 'figcaption', 'section', 'article', 'aside', 'header',
    'footer', 'nav', 'main', 'address', 'body', 'hr', 'pre', 'center',
}
SKIP = {'pre', 'script', 'style', 'svg', 'math', 'code'}


def log(*a):
    print(*a, flush=True)


def codigos(motor):
    """(origen, destino) en el formato del motor; None si no admite el idioma."""
    return idiomas.codigo(motor, SRC, 'origen'), idiomas.codigo(motor, DST, 'destino')


class Stop(Exception):
    """El servicio de traducción no responde: se deja para la noche siguiente."""


# --------------------------------------------------------------- traductor

class Translator:
    def __init__(self, cache_file):
        self.cache_file = cache_file
        self.cache = {}
        if cache_file.exists():
            self.cache = json.loads(cache_file.read_text('utf-8'))
        self.sent = 0

    @staticmethod
    def key(text):
        # el par de idiomas va en la clave: la misma frase en otro idioma es otra traducción
        return hashlib.sha1(('%s>%s\0%s' % (SRC, DST, text)).encode('utf-8')).hexdigest()

    def save(self):
        tmp = self.cache_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.cache, ensure_ascii=False), 'utf-8')
        tmp.replace(self.cache_file)

    # Motores, en el orden de TRADUCTOR_MOTORES. Si uno falla tras varios
    # reintentos (o rechaza la clave / se queda sin cuota), el resto de la
    # ejecución usa el siguiente; la noche siguiente se vuelve a empezar por el primero.
    def _deepl(self, texts):
        origen, destino = codigos('deepl')
        payload = {'text': texts, 'target_lang': destino, 'tag_handling': 'html'}
        if origen != idiomas.AUTO:
            payload['source_lang'] = origen
        if CONTEXTO:
            payload['context'] = CONTEXTO      # orienta la traducción; DeepL no lo cobra
        if DEEPL_FORMALITY:
            payload['formality'] = DEEPL_FORMALITY
        req = urllib.request.Request(DEEPL_URL, data=json.dumps(payload).encode('utf-8'),
                                     headers={'Content-Type': 'application/json',
                                              'Authorization': 'DeepL-Auth-Key ' + DEEPL_KEY})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.load(r)
        out = [t['text'] for t in data['translations']]
        if len(out) != len(texts):
            raise ValueError('respuesta incompleta')
        return out

    def _google_cloud(self, texts):
        origen, destino = codigos('google-cloud')
        payload = {'q': texts, 'target': destino, 'format': 'html'}
        if origen != idiomas.AUTO:
            payload['source'] = origen
        req = urllib.request.Request(GOOGLE_CLOUD, data=json.dumps(payload).encode('utf-8'),
                                     headers={'Content-Type': 'application/json',
                                              'X-Goog-Api-Key': GOOGLE_CLOUD_KEY})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.load(r)
        out = [t['translatedText'] for t in data['data']['translations']]
        if len(out) != len(texts):
            raise ValueError('respuesta incompleta')
        return out

    def _claude(self, texts):
        origen, destino = codigos('claude')
        return motores_ia.claude(texts, '%s (%s)' % (origen, idiomas.nombre(origen)),
                                 '%s (%s)' % (destino, idiomas.nombre(destino)), CONTEXTO)

    def _openai(self, texts):
        origen, destino = codigos('openai')
        return motores_ia.openai(texts, '%s (%s)' % (origen, idiomas.nombre(origen)),
                                 '%s (%s)' % (destino, idiomas.nombre(destino)), CONTEXTO)

    def _edge(self, texts):
        origen, destino = codigos('edge')
        url = EDGE_URL or EDGE + '&' + urllib.parse.urlencode(
            {'to': destino} if origen == idiomas.AUTO else {'from': origen, 'to': destino})
        req = urllib.request.Request(url, data=json.dumps(texts).encode('utf-8'),
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
        out = [d['translations'][0]['text'] for d in data]
        if len(out) != len(texts):
            raise ValueError('respuesta incompleta')
        return out

    def _google(self, texts):
        origen, destino = codigos('google')
        out = []
        for t in texts:          # este servicio traduce un fragmento por petición
            q = urllib.parse.urlencode({'client': 'gtx', 'sl': origen, 'tl': destino,
                                        'dt': 't', 'dj': 1, 'q': t})
            if len(q) <= 1800:
                req = urllib.request.Request(GOOGLE + '?' + q)
            else:
                req = urllib.request.Request(
                    GOOGLE, data=q.encode('ascii'),
                    headers={'Content-Type': 'application/x-www-form-urlencoded'})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.load(r)
            out.append(''.join(x.get('trans', '') for x in data['sentences']))
            time.sleep(0.3)
        return out

    def retry_alt(self, text):
        """Reintento puntual con Google para un fragmento cuyo marcador salió
        deformado (ocurre casi siempre con Edge). Sin caché: es un caso raro.
        Espera generosa ante un 429 (límite de peticiones) para no quemar el
        resto de la noche chocando con el límite de Google."""
        delay = 10
        if None in codigos('google'):
            return None          # Google no admite este par de idiomas
        # con clave de Google Cloud se usa esa (más fiable); si no, la gratuita
        method = self._google_cloud if GOOGLE_CLOUD_KEY else self._google
        for intento in range(3):
            time.sleep(2)
            try:
                out = method([text])[0]
                if GOOGLE_CLOUD_KEY:
                    Translator.pagado += len(text)
                return out
            except urllib.error.HTTPError as e:
                if e.code != 429:
                    log('  aviso: también falló el reintento con Google (%s)' % e)
                    return None
                log('  aviso: Google saturado (429), espero %ds' % delay)
                time.sleep(delay)
                delay = min(delay * 3, 300)
            except Exception as e:
                log('  aviso: también falló el reintento con Google (%s)' % e)
                return None
        return None

    # (nombre, método, intentos, de pago); main() lo rellena con configurar_motores()
    ENGINES = (('Edge', '_edge', 4, False), ('Google', '_google', 6, False))
    engine = 0    # compartido por todos los libros de la misma ejecución
    pagado = 0    # caracteres enviados a motores de pago en esta ejecución

    # códigos HTTP con los que no tiene sentido reintentar: se pasa al siguiente motor
    RECHAZOS = {400: 'petición no válida', 401: 'clave no válida', 403: 'clave no válida o sin permiso',
                456: 'cuota agotada'}

    def _request(self, texts):
        size = sum(map(len, texts))
        while self.engine < len(self.ENGINES):
            name, method, tries, paid = self.ENGINES[self.engine]
            if paid and LIMITE_PAGO and Translator.pagado + size > LIMITE_PAGO:
                log('  %s: alcanzado TRADUCTOR_LIMITE_PAGO (%d caracteres en esta pasada)'
                    % (name, LIMITE_PAGO))
                tries = 0
            delay = 5
            for _ in range(tries):
                try:
                    out = getattr(self, method)(texts)
                    if paid:
                        Translator.pagado += size
                    return out
                except motores_ia.Rechazo as e:
                    log('  aviso: %s; se pasa al siguiente motor' % e)
                    break
                except motores_ia.Temporal as e:
                    log('  aviso: fallo de %s (%s), reintento en %d s' % (name, e, delay))
                    time.sleep(delay)
                    delay = min(delay * 3, 300)
                except urllib.error.HTTPError as e:
                    if e.code in self.RECHAZOS:
                        log('  aviso: %s rechaza la petición (%d, %s)' % (name, e.code, self.RECHAZOS[e.code]))
                        break
                    log('  aviso: fallo de %s (%s), reintento en %d s' % (name, e, delay))
                    time.sleep(delay)
                    delay = min(delay * 3, 300)
                except (urllib.error.URLError, TimeoutError, ValueError, KeyError) as e:
                    log('  aviso: fallo de %s (%s), reintento en %d s' % (name, e, delay))
                    time.sleep(delay)
                    delay = min(delay * 3, 300)
            Translator.engine += 1
            if self.engine < len(self.ENGINES):
                log('  %s no responde: se sigue con %s' % (name, self.ENGINES[self.engine][0]))
        if not USAR_RESPALDO:
            raise Stop('los motores configurados no responden o se quedaron sin cuota, '
                       'y el respaldo gratuito está desactivado')
        raise Stop('ningún traductor responde')

    def translate(self, texts):
        """Traduce una lista de fragmentos HTML; devuelve la lista traducida."""
        todo = [t for t in dict.fromkeys(texts) if self.key(t) not in self.cache]
        batch, size = [], 0
        for t in todo + [None]:
            if t is not None and batch and (len(batch) >= BATCH_ITEMS or size + len(t) > BATCH_CHARS):
                self._flush(batch)
                batch, size = [], 0
            if t is None:
                if batch:
                    self._flush(batch)
                break
            batch.append(t)
            size += len(t)
        return [self.cache[self.key(t)] for t in texts]

    def _flush(self, batch):
        for src, dst in zip(batch, self._request(batch)):
            self.cache[self.key(src)] = dst
        self.sent += sum(map(len, batch))
        self.save()
        time.sleep(PAUSE)


DISPONIBLES = {
    # clave: (nombre, método, intentos, de pago)
    'deepl': ('DeepL', '_deepl', 4, True),
    'google-cloud': ('Google Cloud', '_google_cloud', 4, True),
    'claude': ('Claude', '_claude', 3, True),
    'openai': ('ChatGPT', '_openai', 3, True),
    'edge': ('Edge', '_edge', 4, False),
    'google': ('Google', '_google', 6, False),
}
ALIAS_MOTORES = {'chatgpt': 'openai', 'gpt': 'openai', 'anthropic': 'claude'}


def _lista(texto):
    return [ALIAS_MOTORES.get(m.strip().lower(), m.strip().lower())
            for m in (texto or '').split(',') if m.strip()]


def configurar_motores():
    """Lista final de motores: TRADUCTOR_MOTORES y, detrás, el respaldo gratuito
    (TRADUCTOR_RESPALDO) salvo que TRADUCTOR_USAR_RESPALDO=0. Omite los de pago sin clave."""
    claves = {'deepl': DEEPL_KEY, 'google-cloud': GOOGLE_CLOUD_KEY}
    elegidos = []
    for n in _lista(MOTORES):
        if n not in DISPONIBLES:
            log('aviso: motor desconocido «%s» (válidos: %s)' % (n, ', '.join(DISPONIBLES)))
        elif n in idiomas.IA:
            ok, motivo = motores_ia.disponible(n)
            if not ok:
                log('aviso: %s está en TRADUCTOR_MOTORES pero %s: se omite' % (DISPONIBLES[n][0], motivo))
            elif n not in elegidos:
                elegidos.append(n)
        elif DISPONIBLES[n][3] and not claves[n]:
            log('aviso: %s está en TRADUCTOR_MOTORES pero no tiene clave: se omite' % DISPONIBLES[n][0])
        elif n not in elegidos:
            elegidos.append(n)
    if USAR_RESPALDO:
        for n in _lista(RESPALDO):
            if n not in DISPONIBLES:
                log('aviso: motor de respaldo desconocido «%s»' % n)
            elif DISPONIBLES[n][3]:
                log('aviso: %s es de pago: el respaldo solo admite gratuitos (edge, google)'
                    % DISPONIBLES[n][0])
            elif n not in elegidos:
                elegidos.append(n)
    if not elegidos:
        raise SystemExit('no hay ningún motor de traducción utilizable (revisa TRADUCTOR_MOTORES)')
    # solo los que admiten el par de idiomas
    for n in list(elegidos):
        origen, destino = codigos(n)
        falta = [c for c, v in ((SRC, origen), (DST, destino)) if v is None]
        if falta:
            log('aviso: %s no admite %s: se omite' % (
                DISPONIBLES[n][0], ' ni '.join('«%s» (%s)' % (idiomas.nombre(c), c) for c in falta)))
            elegidos.remove(n)
    if not elegidos:
        raise SystemExit('ningún motor admite traducir de %s (%s) a %s (%s); mira --idiomas'
                         % (idiomas.nombre(SRC), SRC, idiomas.nombre(DST), DST))
    return tuple(DISPONIBLES[n] for n in elegidos)


# ----------------------------------------------------------------- XHTML

_named = re.compile(r'&([A-Za-z][A-Za-z0-9]*);')


def fix_entities(s):
    """Convierte entidades HTML con nombre (&nbsp;…) en caracteres, que XML no conoce."""
    def rep(m):
        name = m.group(1)
        if name in ('amp', 'lt', 'gt', 'quot', 'apos'):
            return m.group(0)
        ch = html.entities.html5.get(name + ';')
        return ch if ch else m.group(0)
    return _named.sub(rep, s)


def local(tag):
    return tag.rsplit('}', 1)[-1].lower() if isinstance(tag, str) else ''


def has_text(s):
    return bool(s) and bool(re.search(r'[A-Za-z]', s))


_xmlns = re.compile(r'\s+xmlns(:\w+)?="[^"]*"')

# Marcador opaco para los elementos sin texto (salto de línea, imagen, ancla
# vacía...) mientras el texto pasa por el traductor. Las etiquetas de formato
# que SÍ tienen texto dentro (negrita, cursiva, enlaces...) no se marcan: se
# desenvuelven y su texto se traduce igual que el resto. Se pierde el
# formato, pero el traductor nunca ve ninguna marca que pueda deformar.
_PH_OPEN, _PH_CLOSE = '', ''
_ph_re = re.compile(_PH_OPEN + r'(\d+)' + _PH_CLOSE)


def inner_html(el):
    """Serializa el interior de un elemento como texto llano para el
    traductor. Devuelve (texto_con_marcadores, etiquetas): etiquetas es la
    lista de HTML de los elementos sin texto, indexada por el número de su
    marcador; los elementos con texto se desenvuelven (se traduce su
    contenido, se pierde la etiqueta)."""
    tags = []

    def esc(t):
        return html.escape(t, quote=False) if t else ''

    def walk(node, out):
        out.append(esc(node.text))
        for c in node:
            if len(c) == 0 and not has_text(''.join(c.itertext())):
                # sin texto (br, img, ancla vacía...): se conserva tal cual
                idx = len(tags)
                tags.append(etree.tostring(c, encoding='unicode', with_tail=False))
                out.append(_PH_OPEN + str(idx) + _PH_CLOSE)
            else:
                # etiqueta de formato con texto: se desenvuelve
                walk(c, out)
            out.append(esc(c.tail))

    parts = []
    walk(el, parts)
    return _xmlns.sub('', ''.join(parts)), tags


_RE_NEUTRA = re.compile(r'</?x\d+\s*/?>')


def inner_neutro(el):
    """Interior del elemento con cada etiqueta hija cambiada por una neutra numerada
    (<x1>…</x1>, <x2/>) sin atributos. Edge, DeepL, Google Cloud y la IA las respetan como
    marcas (no traducen su nombre ni sus atributos, cosa que sí harían con «span class»),
    y así se conserva el formato (cursiva, negrita...). Un párrafo sin etiquetas queda
    igual que con inner_html, así que la caché sigue valiendo.
    Devuelve (texto, {N: (apertura, cierre) o (elemento_vacío,)})."""
    mapa = {}
    partes = []

    def esc(t):
        return html.escape(t, quote=False) if t else ''

    def walk(node):
        partes.append(esc(node.text))
        for c in node:
            if not isinstance(c.tag, str):            # comentarios, instrucciones
                partes.append(esc(c.tail))
                continue
            n = len(mapa) + 1
            s = _xmlns.sub('', etree.tostring(c, encoding='unicode', with_tail=False))
            if len(c) == 0 and not (c.text or '').strip():
                mapa[n] = (s,)                          # <br/>, <img/>, ancla vacía...
                partes.append('<x%d/>' % n)
            else:
                mapa[n] = (s[:s.index('>') + 1], s[s.rindex('</'):])
                partes.append('<x%d>' % n)
                walk(c)
                partes.append('</x%d>' % n)
            partes.append(esc(c.tail))

    walk(el)
    return ''.join(partes), mapa


def restaurar_neutro(texto, mapa):
    """Cambia las etiquetas neutras por las originales; None si el motor ha perdido,
    duplicado o desordenado alguna (entonces se usa el método de siempre)."""
    for n, partes in mapa.items():
        if len(partes) == 1:
            texto = re.sub(r'<x%d\s*>\s*</x%d\s*>|<x%d\s*>(?!.*</x%d\s*>)' % (n, n, n, n),
                           '<x%d/>' % n, texto, flags=re.S)
            vacia = re.findall(r'<x%d\s*/>' % n, texto)
            if len(vacia) != 1:
                return None
            texto = re.sub(r'<x%d\s*/>' % n, lambda m: partes[0], texto)
        else:
            abre = [m.start() for m in re.finditer(r'<x%d\s*>' % n, texto)]
            cierra = [m.start() for m in re.finditer(r'</x%d\s*>' % n, texto)]
            if len(abre) != 1 or len(cierra) != 1 or abre[0] > cierra[0]:
                return None
            texto = re.sub(r'<x%d\s*>' % n, lambda m: partes[0], texto)
            texto = re.sub(r'</x%d\s*>' % n, lambda m: partes[1], texto)
    if _RE_NEUTRA.search(texto):
        return None
    return texto


# Letra capitular: la primera letra del capítulo en su propia etiqueta, pegada al resto
# de la palabra («<span class="cap">W</span>hen…»). Con la etiqueta neutra el motor ve
# «W» y «hen» por separado y devuelve cosas como «Tsaca», «VAlentin» o «P. aris».
# Puede ir detrás de unas comillas que también van en su etiqueta («<x1>“</x1><x2>S</x2>he»).
_CAPITULAR = re.compile(
    r'^((?:\s|<x\d+/>|<x\d+>[^\w<]*</x\d+>|[^\w<])*?)'   # comillas, anclas vacías...
    r'((?:<x\d+>)+)([^\W\d_])((?:</x\d+>)+)'              # la letra y sus etiquetas
    r'(?=[\w’\'])')                                       # seguida del resto de la palabra
_CAPITULAR_DST = re.compile(r'^((?:\s|<x\d+/>|<x\d+>[^\w<]*</x\d+>|[^\w<])*?)([^\w\s<>&]*[^\W\d_])')
_PALABRA = re.compile(r"\w+(?:['’]\w+)*")


class Vocabulario:
    """Cuántas veces sale cada palabra en el libro: sin distinguir mayúsculas (min) y tal cual (exacta)."""

    def __init__(self, texto):
        palabras = _PALABRA.findall(texto)
        self.exacta = collections.Counter(palabras)
        self.min = collections.Counter(w.lower() for w in palabras)


def vocabulario(texto):
    return Vocabulario(texto)


def vocabulario_epub(zin, nombres):
    """Vocabulario del texto de todas las páginas del libro."""
    partes = []
    parser = etree.XMLParser(recover=True, resolve_entities=False, huge_tree=True)
    for n in nombres:
        try:
            root = etree.fromstring(fix_entities(zin.read(n).decode('utf-8', 'replace')).encode('utf-8'), parser)
        except (etree.XMLSyntaxError, ValueError, KeyError):
            continue
        if root is not None:
            partes.append(''.join(root.itertext()))
    return Vocabulario(' '.join(partes))


def quitar_capitular(texto, vocab=None):
    """Pega la letra capitular al resto de su palabra para que el motor vea «When
    Sylvan…». Devuelve (texto, (aperturas, cierres)) o (texto, None) si no hay capitular.
    Algunos libros no ponen espacio tras una capitular que es una palabra entera
    («<span>I</span>never»); se separa si en el libro tanto la letra sola («I», con su
    mayúscula) como el resto («never») son más frecuentes que la unión («inever»).
    Así «T»+«his» sigue siendo «This» aunque «his» salga más que «this»."""
    m = _CAPITULAR.match(texto)
    if not m:
        return texto, None
    pre, abre, letra, cierra = m.groups()
    if re.findall(r'\d+', abre)[::-1] != re.findall(r'\d+', cierra):
        return texto, None
    resto = texto[m.end():]
    sep = ''
    w = _PALABRA.match(resto)
    if vocab and w:
        # el vocabulario incluye este párrafo, donde la unión aparece una vez
        unida = vocab.min[(letra + w.group()).lower()] - 1
        if vocab.exacta[letra] > unida and vocab.min[w.group().lower()] > unida:
            sep = ' '
    return pre + letra + sep + resto, (abre, cierra)


def poner_capitular(texto, capitular):
    """Vuelve a envolver en la etiqueta de la capitular la primera letra de la traducción,
    junto con los signos pegados a ella («¿Q», «¡R»): la capitular suele ir flotando a la
    izquierda, y un «¡» que quedara fuera se pintaría detrás de ella («R¡EVEA!»). Si no
    encuentra la letra, deja el texto como está y la restauración de las etiquetas neutras
    fallará (se traduce por el método de siempre)."""
    m = _CAPITULAR_DST.match(texto)
    if not capitular or not m:
        return texto
    return m.group(1) + capitular[0] + m.group(2) + capitular[1] + texto[m.end():]


def set_inner_html(el, frag, tags=()):
    def restore(m):
        i = int(m.group(1))
        return _xmlns.sub('', tags[i]) if i < len(tags) else m.group(0)
    frag = _ph_re.sub(restore, frag)
    if _PH_OPEN in frag or _PH_CLOSE in frag:
        # El traductor ha deformado el marcador de un elemento sin texto
        # (raro, pero pasa): mejor dejar este fragmento como estaba, en
        # inglés, que colar un carácter suelto o texto inventado.
        return False
    frag = re.sub(r'&(?!#?\w+;)', '&amp;', fix_entities(frag))
    wrapper = '<w xmlns="%s" xmlns:epub="%s">%s</w>' % (XHTML, OPS, frag)
    parser = etree.XMLParser(recover=True, resolve_entities=False)
    try:
        w = etree.fromstring(wrapper.encode('utf-8'), parser)
    except etree.XMLSyntaxError:
        w = None
    if w is None:
        return False
    tail = el.tail
    for c in list(el):
        el.remove(c)
    el.text = w.text
    for c in list(w):
        el.append(c)
    el.tail = tail
    return True


def units(el, out):
    """Reúne los elementos de bloque «hoja» (sin bloques dentro) que tienen texto."""
    name = local(el.tag)
    if name in SKIP or not isinstance(el.tag, str):
        return
    children = [c for c in el if isinstance(c.tag, str)]
    blocks = [c for c in children if local(c.tag) in BLOCK]
    if not blocks:
        if name != 'body' and has_text(''.join(el.itertext())):
            if any(local(c.tag) in SKIP for c in el.iter() if c is not el):
                out.append(('text', el))     # contiene svg/math: solo su texto
            else:
                out.append(('html', el))
        return
    if has_text(el.text):
        out.append(('head', el))
    for c in el:
        if isinstance(c.tag, str):
            if local(c.tag) in BLOCK:
                units(c, out)
            elif has_text(''.join(c.itertext())):
                out.append(('inline', c))   # texto suelto entre bloques
        if has_text(c.tail):
            out.append(('tail', c))


def translate_xhtml(data, tr, label=''):
    parser = etree.XMLParser(recover=True, resolve_entities=False, huge_tree=True)
    text = data.decode('utf-8', 'replace')
    tree = etree.parse(io.BytesIO(fix_entities(text).encode('utf-8')), parser)
    root = tree.getroot()
    if root is None:
        return data
    body = root.find('h:body', NS)
    if body is None:
        body = root
    found = []
    units(body, found)
    # el <title> de la página
    title = root.find('h:head/h:title', NS)
    srcs = []
    tags_list = []
    capitulares = {}
    vocab = None
    for i, (kind, el) in enumerate(found):
        if kind in ('html', 'inline'):
            text, mapa = inner_neutro(el)           # con etiquetas neutras: conserva el formato
            if mapa and _CAPITULAR.match(text):
                if vocab is None:
                    vocab = VOCABULARIO or vocabulario(''.join(body.itertext()))
                text, capitulares[i] = quitar_capitular(text, vocab)
            srcs.append(text)
            tags_list.append(mapa)
        elif kind == 'head':
            srcs.append(html.escape(el.text, quote=False))
            tags_list.append(None)
        elif kind == 'tail':
            srcs.append(html.escape(el.tail, quote=False))
            tags_list.append(None)
        else:  # text
            srcs.append(html.escape(el.text or '', quote=False))
            tags_list.append(None)
    extra = title is not None and has_text(title.text)
    if extra:
        srcs.append(html.escape(title.text, quote=False))
    if not srcs:
        return data
    dsts = sustitucion.traducir(tr, srcs, NOMBRES)
    if NARRADORA and CORRECCION and idiomas.base(DST) == 'es':
        dsts, cambios = correccion.aplicar(srcs, dsts)
        CAMBIOS.extend(cambios)
    if extra:
        title.text = html.unescape(dsts.pop())
    fallos = 0
    for i, ((kind, el), dst, mapa, src) in enumerate(zip(found, dsts, tags_list, srcs)):
        if kind in ('html', 'inline'):
            # deja intactos la etiqueta y los atributos propios del elemento
            # (p.ej. <span class="...">); solo se traduce su contenido.
            if capitulares.get(i):
                dst = poner_capitular(dst, capitulares[i])
            restaurado = restaurar_neutro(dst, mapa) if mapa else dst
            if restaurado is not None and set_inner_html(el, restaurado):
                if mapa:
                    FORMATO['conservado'] += 1
                continue
            # plan B, el método de siempre: sin formato y con marcadores para lo que no
            # tiene texto (el motor ha perdido o deformado alguna etiqueta neutra)
            FORMATO['perdido'] += 1
            viejo, tags = inner_html(el)
            alt = sustitucion.traducir(tr, [viejo], NOMBRES)[0]
            if NARRADORA and CORRECCION and idiomas.base(DST) == 'es':
                (alt,), cambios = correccion.aplicar([viejo], [alt])
                CAMBIOS.extend(cambios)
            if not set_inner_html(el, alt, tags):
                alt = tr.retry_alt(viejo)
                if alt is None or not set_inner_html(el, alt, tags):
                    fallos += 1
        elif kind == 'head':
            el.text = html.unescape(dst)
        elif kind == 'tail':
            el.tail = html.unescape(dst)
        else:
            el.text = html.unescape(dst)
    # idioma de la página
    for a in ('lang', '{http://www.w3.org/XML/1998/namespace}lang'):
        if root.get(a):
            root.set(a, DST)
    # sentido de escritura (árabe, hebreo... de derecha a izquierda)
    if idiomas.es_rtl(DST):
        root.set('dir', 'rtl')
    elif root.get('dir') == 'rtl':
        root.set('dir', 'ltr')
    if fallos:
        log('  aviso: %d fragmento(s) de %s se han dejado sin traducir '
            '(el traductor deformó algún marcador)' % (fallos, label or 'esta página'))
    return etree.tostring(tree, xml_declaration=True, encoding='utf-8')


def translate_ncx(data, tr):
    parser = etree.XMLParser(recover=True, resolve_entities=False)
    tree = etree.parse(io.BytesIO(data), parser)
    texts = [t for t in tree.iter('{*}text') if has_text(t.text)]
    if texts:
        out = tr.translate([html.escape(t.text, quote=False) for t in texts])
        for t, o in zip(texts, out):
            t.text = html.unescape(o)
    return etree.tostring(tree, xml_declaration=True, encoding='utf-8')


DC = 'http://purl.org/dc/elements/1.1/'
OPF_NS = 'http://www.idpf.org/2007/opf'
ID_TIPO = 'traductor'      # tipo del identificador que enlaza la traducción con el original


def aplicar_metadatos(opf, md):
    """Escribe en el OPF los metadatos de la traducción (título, autores,
    etiquetas, serie, editorial, fecha, sinopsis e identificador), para que
    quien importe el EPUB (Calibre, Calibre-Web Automated...) los lea del archivo."""
    meta = opf.find('{*}metadata')
    if meta is None:
        return
    ns_meta = etree.QName(meta).namespace or OPF_NS
    quitados = set()

    def quitar(el):
        if el.get('id'):
            quitados.add('#' + el.get('id'))
        el.getparent().remove(el)

    reemplazar = ['title', 'creator', 'subject', 'description', 'publisher']
    if md.get('pubdate'):
        reemplazar.append('date')
    for tag in reemplazar:
        for el in list(meta.findall('{%s}%s' % (DC, tag))):
            # se conservan traductores, ilustradores... (rol distinto de autor)
            if tag == 'creator' and el.get('{%s}role' % OPF_NS) not in (None, 'aut'):
                continue
            quitar(el)
    for el in list(meta.findall('{*}meta')):
        if (el.get('name') in ('calibre:series', 'calibre:series_index', 'calibre:title_sort')
                or el.get('property') == 'belongs-to-collection'):
            quitar(el)
    for el in list(meta.findall('{%s}identifier' % DC)):
        if el.get('{%s}scheme' % OPF_NS) == ID_TIPO:
            quitar(el)
    for el in list(meta.findall('{*}meta')):      # refinamientos EPUB 3 de lo quitado
        if el.get('refines') in quitados:
            meta.remove(el)

    def dc(tag, texto, **attrs):
        el = etree.SubElement(meta, '{%s}%s' % (DC, tag))
        el.text = texto
        for k, v in attrs.items():
            el.set(k, v)
        return el

    dc('title', md['title'])
    for autor in md.get('authors') or []:
        dc('creator', autor, **{'{%s}role' % OPF_NS: 'aut'})
    for etiqueta in md.get('tags') or []:
        dc('subject', etiqueta)
    if md.get('publisher'):
        dc('publisher', md['publisher'])
    if md.get('pubdate'):
        dc('date', md['pubdate'])
    if md.get('comments'):
        dc('description', md['comments'])
    if md.get('identifier'):
        dc('identifier', md['identifier'], **{'{%s}scheme' % OPF_NS: ID_TIPO})
    if not meta.findall('{%s}language' % DC):
        dc('language', DST)
    if md.get('series'):
        etree.SubElement(meta, '{%s}meta' % ns_meta, name='calibre:series', content=md['series'])
        etree.SubElement(meta, '{%s}meta' % ns_meta, name='calibre:series_index',
                         content=str(md.get('series_index') or 1))


def translate_epub(src, dst, tr, progreso=None, metadatos=None):
    global CONTEXTO, NARRADORA, VOCABULARIO
    zin = zipfile.ZipFile(src)
    container = etree.fromstring(zin.read('META-INF/container.xml'))
    opf_path = container.find('.//{*}rootfile').get('full-path')
    base = opf_path.rsplit('/', 1)[0] + '/' if '/' in opf_path else ''
    opf = etree.fromstring(zin.read(opf_path))
    types = {}
    for it in opf.iter('{*}item'):
        href = urllib.request.url2pathname(it.get('href', '')).replace('\\', '/')
        types[os.path.normpath(base + href).replace('\\', '/')] = it.get('media-type', '')
    # orden de lectura para que la caché avance en orden
    names = zin.namelist()
    total = sum(1 for n in names if types.get(n, '').endswith(('xhtml+xml', 'html')))
    VOCABULARIO = vocabulario_epub(zin, [n for n in names if types.get(n, '').endswith(('xhtml+xml', 'html'))])
    hecho = 0
    salida = []
    antes, despues = set(), set()          # caracteres del original y de la traducción
    for info in zin.infolist():
        data = zin.read(info)
        mt = types.get(info.filename, '')
        if mt.endswith(('xhtml+xml', 'html')):
            hecho += 1
            CONTEXTO = CONTEXTOS.get(info.filename, CONTEXTO_LIBRO)   # narrador del capítulo
            NARRADORA = GENEROS.get(info.filename, GENERO_LIBRO) == 'femenino'
            antes |= fuentes.caracteres(data)
            data = translate_xhtml(data, tr, label=info.filename)
            despues |= fuentes.caracteres(data)
            log('  %d/%d %s' % (hecho, total, info.filename))
            if progreso:
                progreso(hecho, total)
        elif mt == 'application/x-dtbncx+xml':
            data = translate_ncx(data, tr)
        elif info.filename == opf_path:
            for lang in opf.iter('{http://purl.org/dc/elements/1.1/}language'):
                lang.text = DST
            spine = opf.find('{*}spine')
            if spine is not None:
                if idiomas.es_rtl(DST):
                    spine.set('page-progression-direction', 'rtl')
                elif spine.get('page-progression-direction') == 'rtl':
                    del spine.attrib['page-progression-direction']
            if metadatos:
                aplicar_metadatos(opf, metadatos)
            data = etree.tostring(opf, xml_declaration=True, encoding='utf-8')
        salida.append((info, data))
    VOCABULARIO = None
    # fuentes incrustadas sin las letras nuevas de la traducción («Í», «Ú», «Ñ»...)
    rotas = fuentes.incompletas({i.filename: d for i, d in salida
                                 if i.filename.lower().endswith(fuentes.EXTENSIONES)},
                                despues - antes)
    if rotas:
        salida = cambiar_fuentes(salida, rotas, types, opf, opf_path, base)
    with zipfile.ZipFile(dst, 'w') as zout:
        for info, data in salida:
            comp = zipfile.ZIP_STORED if info.filename == 'mimetype' else zipfile.ZIP_DEFLATED
            zout.writestr(info, data, compress_type=comp)


def cambiar_fuentes(salida, rotas, types, opf, opf_path, base):
    """Cambia las fuentes rotas por las sustitutas (o quita su @font-face): añade las
    sustitutas al EPUB y al manifiesto, y corrige los @font-face de CSS y páginas."""
    disponibles = {fuentes.CON: fuentes.sustitutas(FUENTES),
                   fuentes.SIN: fuentes.sustitutas(FUENTES_SIN_REMATES)}
    datos = dict((i.filename, d) for i, d in salida)
    carpeta, n = base + 'tipografias/', 1
    while any(r.startswith(carpeta) for r in datos):        # el libro ya trae esa carpeta
        n += 1
        carpeta = base + 'tipografias-%d/' % n
    opciones = {tipo: {clave: carpeta + tipo + '/' + nombre for clave, (nombre, _) in d.items()}
                for tipo, d in disponibles.items()}
    cambios = {}
    for ruta in sorted(rotas):
        e = fuentes.estilo(datos[ruta]) or (False, False, False)
        # de ancho fijo: sin sustituta (Literata en un texto de tipo código quedaría raro)
        cambios[ruta] = None if e[2] else (e[0], e[1], fuentes.sin_remates(datos[ruta]))
    usadas = set()
    out = []
    for info, data in salida:
        mt = types.get(info.filename, '')
        if mt == 'text/css' or info.filename.lower().endswith('.css') or mt.endswith(('xhtml+xml', 'html')):
            texto = data.decode('utf-8', 'replace')
            if '@font-face' in texto.lower():
                data = fuentes.cambiar_font_face(texto, info.filename, cambios, opciones, usadas).encode('utf-8')
        out.append([info, data])
    log('  fuentes incrustadas sin todas las letras de la traducción: %s -> %s'
        % (', '.join('%s (le faltan %s)' % (posixpath.basename(r), rotas[r]) for r in sorted(rotas)),
           ', '.join(sorted(disponibles[t][c][0] for t, c in usadas)) or 'la del lector'))
    nuevas = {opciones[t][c]: (disponibles[t][c][1], 'application/vnd.ms-opentype'
                               if opciones[t][c].lower().endswith('.otf') else 'application/x-font-truetype')
              for t, c in usadas}
    if nuevas:
        manifest = opf.find('{*}manifest')
        ns = etree.QName(manifest).namespace
        ids = {it.get('id') for it in opf.iter('{*}item')}
        hrefs = {os.path.normpath(base + urllib.request.url2pathname(it.get('href', ''))).replace('\\', '/')
                 for it in opf.iter('{*}item')}
        for destino, (data, mt) in sorted(nuevas.items()):
            if destino not in hrefs:
                n = 1
                while 'traductor-fuente-%d' % n in ids:
                    n += 1
                ids.add('traductor-fuente-%d' % n)
                etree.SubElement(manifest, '{%s}item' % ns if ns else 'item',
                                 id='traductor-fuente-%d' % n, href=destino[len(base):],
                                 **{'media-type': mt})
            info = zipfile.ZipInfo(destino, date_time=time.localtime()[:6])
            out.append([info, data])
        for par in out:
            if par[0].filename == opf_path:
                par[1] = etree.tostring(opf, xml_declaration=True, encoding='utf-8')
    return [tuple(p) for p in out]


# --------------------------------------------------------------- Calibre

def calibredb(library, *args):
    r = subprocess.run(['calibredb', '--with-library', library, *args],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError('calibredb %s: %s' % (args[0], (r.stderr or r.stdout).strip()))
    return r.stdout


def book_info(library, book_id):
    out = calibredb(library, 'list', '--for-machine', '--search', 'id:%d' % book_id,
                    '--fields', 'title,authors,tags,series,series_index,publisher,'
                    'pubdate,comments,languages,formats,cover')
    rows = json.loads(out)
    return rows[0] if rows else None


def source_epub(info, tmp):
    fmts = {Path(f).suffix.lower(): f for f in info.get('formats') or []}
    if '.epub' in fmts:
        return fmts['.epub']
    for ext in ('.azw3', '.kepub', '.mobi', '.azw', '.docx', '.fb2'):
        if ext in fmts:
            out = os.path.join(tmp, 'origen.epub')
            log('  convirtiendo %s a EPUB' % ext)
            subprocess.run(['ebook-convert', fmts[ext], out], check=True,
                           capture_output=True)
            return out
    return None


def metadatos_traduccion(info, tr, book_id):
    """Metadatos del libro traducido a partir de los del original."""
    authors = info.get('authors') or ''
    if not isinstance(authors, str):      # calibredb lo da como «A & B»
        authors = ' & '.join(authors)
    pubdate = info.get('pubdate') or ''
    md = {'title': info['title'] + sufijo(),
          'authors': [a.strip() for a in authors.split(' & ') if a.strip()],
          'tags': [t for t in (info.get('tags') or []) if t != TAG] + [TAG],
          'series': info.get('series') or '',
          'series_index': info.get('series_index', 1),
          'publisher': info.get('publisher') or '',
          'pubdate': '' if pubdate.startswith('0101') else pubdate,
          'comments': '',
          'cover': info['cover'] if info.get('cover') and os.path.exists(info['cover']) else '',
          'identifier': '%s-%d' % (DST.lower(), book_id)}
    if info.get('comments'):
        try:
            md['comments'] = tr.translate([info['comments']])[0]
        except Stop:
            md['comments'] = info['comments']
    return md


def add_translated(library, epub, md):
    out = calibredb(library, 'add', '--duplicates', epub)
    m = re.search(r'Added book ids?: ([\d, ]+)', out)
    if not m:
        raise RuntimeError('no se pudo añadir el libro: %s' % out.strip())
    new_id = int(m.group(1).split(',')[0])
    fields = ['title:' + md['title'],
              'authors:' + ' & '.join(md['authors']),
              'tags:' + ','.join(md['tags']),
              'languages:' + idiomas.base(DST),   # calibre lo pasa a su código (spa, fra...)
              'identifiers:%s:%s' % (ID_TIPO, md['identifier'])]
    if md['series']:
        fields += ['series:' + md['series'], 'series_index:%s' % md['series_index']]
    if md['publisher']:
        fields.append('publisher:' + md['publisher'])
    if md['pubdate']:
        fields.append('pubdate:' + md['pubdate'])
    if md['comments']:
        fields.append('comments:' + md['comments'])
    if md['cover']:
        fields.append('cover:' + md['cover'])
    args = ['set_metadata', str(new_id)]
    for f in fields:
        args += ['--field', f]
    calibredb(library, *args)
    return new_id


# -------------------------------------------- carpeta de importación (CWA)

class Pendiente(Exception):
    """El EPUB está en la carpeta de importación pero aún no aparece en la biblioteca."""


def buscar_traduccion(library, md):
    """ID del libro traducido en la biblioteca: por el identificador que lleva
    dentro (aunque al importarlo le cambien el título) o, si no, por el título."""
    c = sqlite3.connect(str(Path(library) / 'metadata.db'), timeout=30)
    try:
        row = c.execute('SELECT book FROM identifiers WHERE type = ? AND val = ? '
                        'ORDER BY book DESC LIMIT 1', (ID_TIPO, md['identifier'])).fetchone()
        if not row:
            row = c.execute('SELECT id FROM books WHERE title = ? ORDER BY id DESC LIMIT 1',
                            (md['title'],)).fetchone()
        return row[0] if row else None
    finally:
        c.close()


def nombre_archivo(titulo):
    limpio = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', titulo).strip(' .')
    return (limpio[:150] or 'libro') + '.epub'


def importar_por_carpeta(library, epub, md):
    """Deja el EPUB traducido en la carpeta de importación y espera a que el
    importador (Calibre-Web Automated) lo añada a la biblioteca."""
    nid = buscar_traduccion(library, md)
    if nid:
        log('  ya estaba en la biblioteca (libro %d): no se vuelve a enviar' % nid)
        return nid
    carpeta = Path(IMPORTACION)
    destino = carpeta / nombre_archivo(md['title'])
    if destino.exists():
        log('  ya está en la carpeta de importación; se espera a que se importe')
    else:
        # se escribe con otro nombre y se renombra: el importador nunca ve un archivo a medias
        parcial = carpeta / ('.' + destino.name + '.part')
        shutil.copyfile(epub, parcial)
        os.replace(parcial, destino)
        log('  dejado en la carpeta de importación como «%s»' % destino.name)
    limite = time.monotonic() + ESPERA_IMPORTACION
    while True:
        nid = buscar_traduccion(library, md)
        if nid:
            return nid
        if time.monotonic() >= limite:
            raise Pendiente('no aparece en la biblioteca tras %d s: se queda en la estantería y '
                            'se comprobará en la próxima pasada (sin volver a traducirlo ni '
                            'enviarlo si ya se importó)' % ESPERA_IMPORTACION)
        time.sleep(5)


# ------------------------------------------------------------ estantería

def shelf_books(app_db):
    c = sqlite3.connect(app_db, timeout=30)
    try:
        return [r[0] for r in c.execute(
            'SELECT l.book_id FROM book_shelf_link l JOIN shelf s ON s.id = l.shelf '
            'WHERE s.name = ? ORDER BY l."order", l.id', (SHELF,))]
    finally:
        c.close()


def remove_from_shelf(app_db, book_id):
    """Saca el original de la estantería y lo archiva en Calibre-Web.

    «Archivado» en Calibre-Web es por usuario: se archiva para el dueño de la
    estantería.
    """
    c = sqlite3.connect(app_db, timeout=30)
    try:
        row = c.execute('SELECT user_id FROM shelf WHERE name = ?', (SHELF,)).fetchone()
        if row:
            archive(c, row[0], book_id)
        c.execute('DELETE FROM book_shelf_link WHERE book_id = ? AND shelf IN '
                  '(SELECT id FROM shelf WHERE name = ?)', (book_id, SHELF))
        c.execute("UPDATE shelf SET last_modified = datetime('now') WHERE name = ?", (SHELF,))
        c.commit()
    finally:
        c.close()


def add_to_done_shelf(app_db, book_id):
    """Mete el libro original ya traducido en la estantería «Libros traducidos» (si existe)."""
    c = sqlite3.connect(app_db, timeout=30)
    try:
        row = c.execute('SELECT id FROM shelf WHERE name = ?', (DONE_SHELF,)).fetchone()
        if not row or c.execute('SELECT 1 FROM book_shelf_link WHERE shelf = ? AND book_id = ?',
                                (row[0], book_id)).fetchone():
            return
        order = c.execute('SELECT COALESCE(MAX("order"), 0) + 1 FROM book_shelf_link '
                          'WHERE shelf = ?', (row[0],)).fetchone()[0]
        now = datetime.datetime.now().isoformat(' ')
        c.execute('INSERT INTO book_shelf_link (book_id, "order", shelf, date_added) '
                  'VALUES (?, ?, ?, ?)', (book_id, order, row[0], now))
        c.execute('UPDATE shelf SET last_modified = ? WHERE id = ?', (now, row[0]))
        c.commit()
    finally:
        c.close()


def archive(c, user_id, book_id):
    now = datetime.datetime.now().isoformat(' ')
    hit = c.execute('UPDATE archived_book SET is_archived = 1, last_modified = ? '
                    'WHERE user_id = ? AND book_id = ?', (now, user_id, book_id)).rowcount
    if not hit:
        c.execute('INSERT INTO archived_book (user_id, book_id, is_archived, last_modified) '
                  'VALUES (?, ?, 1, ?)', (user_id, book_id, now))


def process(library, book_id, use_shelf):
    info = book_info(library, book_id)
    if not info:
        log('libro %d: no existe en la biblioteca' % book_id)
        return 'skip'
    log('libro %d: «%s»' % (book_id, info['title']))
    work = WORK / str(book_id)
    work.mkdir(parents=True, exist_ok=True)
    tr = Translator(work / 'cache.json')
    md = metadatos_traduccion(info, tr, book_id)
    if IMPORTACION:
        nid = buscar_traduccion(library, md)
        if nid:
            # se envió en una pasada anterior y el importador ya lo ha añadido
            log('  la traducción ya está en la biblioteca (libro %d)' % nid)
            return terminar(book_id, use_shelf, work)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        src = source_epub(info, tmp)
        if not src:
            log('  sin EPUB ni formato convertible (%s): se deja en la estantería'
                % ', '.join(info.get('formats') or []))
            return 'skip'
        out = os.path.join(tmp, 'traducido.epub')
        preparar_personajes(src, 'calibre:%s:%d' % (uuid_biblioteca(library), book_id),
                            info['title'], info.get('series') or '', info.get('series_index') or '')
        translate_epub(src, out, tr, metadatos=md)
        resumen_personajes()
        if IMPORTACION:
            new_id = importar_por_carpeta(library, out, md)
            como = 'importado'
        else:
            new_id = add_translated(library, out, md)
            como = 'añadido'
    log('  %s como libro %d «%s» (%d caracteres enviados esta vez)'
        % (como, new_id, md['title'], tr.sent))
    return terminar(book_id, use_shelf, work)


def terminar(book_id, use_shelf, work):
    """Con la traducción ya en la biblioteca: estanterías y limpieza de la caché."""
    if use_shelf:
        remove_from_shelf(APP_DB, book_id)
        add_to_done_shelf(APP_DB, book_id)     # el original, no el traducido
    shutil.rmtree(work, ignore_errors=True)
    return 'ok'


ESTADO = 'estado.json'


def _leer_estado(work):
    try:
        return json.loads((work / ESTADO).read_text('utf-8'))
    except (OSError, ValueError):
        return None


def _guardar_estado(work, estado):
    estado['actualizado'] = datetime.datetime.now().isoformat(timespec='seconds')
    tmp = work / (ESTADO + '.tmp')
    tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=1), 'utf-8')
    tmp.replace(work / ESTADO)


def pendientes():
    """Traducciones de archivos sueltos que se cortaron, de la más reciente a la más antigua."""
    out = []
    for work in WORK.glob('archivo-*'):
        estado = _leer_estado(work)
        if estado and estado.get('origen'):
            out.append(estado)
    return sorted(out, key=lambda e: e.get('actualizado', ''), reverse=True)


def listar_pendientes():
    lista = pendientes()
    if not lista:
        log('no hay traducciones a medias')
        return 0
    log('traducciones a medias (la primera es la que retoma --continuar):')
    for i, e in enumerate(lista, 1):
        total = e.get('total') or 0
        pct = ' %d%%' % (100 * e.get('hecho', 0) // total) if total else ''
        falta = '' if Path(e['origen']).is_file() else '  [¡el original ya no está ahí!]'
        par = '%s -> %s, ' % (e.get('de', 'en'), e.get('a', 'es'))
        log('  %d. %s%s (%s%s/%s páginas, %s)%s' % (i, e['origen'], pct, par, e.get('hecho', 0),
                                                   total or '?', e.get('actualizado', '?'), falta))
        log('     -> %s' % e.get('salida'))
    return 0


def continuar(numero=1):
    """Retoma la traducción a medias número N de la lista (1 = la más reciente)."""
    lista = pendientes()
    if not lista:
        log('no hay ninguna traducción a medias que continuar')
        return 2
    if not 1 <= numero <= len(lista):
        log('no existe la traducción a medias número %d (hay %d; mira --pendientes)'
            % (numero, len(lista)))
        return 2
    e = lista[numero - 1]
    if not Path(e['origen']).is_file():
        log('el original ya no está en «%s»: vuelve a ponerlo ahí o tradúcelo con su nueva ruta '
            '(si es el mismo archivo, aprovecha lo ya traducido)' % e['origen'])
        return 2
    return translate_file(e['origen'], e.get('salida'))


def translate_file(path, output, reiniciar=False):
    """Traduce un archivo suelto, sin Calibre-Web ni biblioteca de Calibre.

    Si no es EPUB se convierte antes (Calibre, pandoc o «mobi»; ver conversor.py).
    La caché va por contenido del archivo: si se corta, al repetir el mismo
    comando (o con --continuar) sigue donde lo dejó."""
    src = Path(path).resolve()
    if not src.is_file():
        log('no existe el archivo: %s' % src)
        return 2
    dst = (Path(output) if output else src.with_name(src.stem + sufijo() + '.epub')).resolve()
    if dst == src:
        log('el archivo de salida no puede ser el mismo que el de entrada')
        return 2
    digest = hashlib.sha1(src.read_bytes()).hexdigest()[:16]
    # una carpeta por libro e idioma de destino: el mismo libro se puede traducir a varios
    work = WORK / ('archivo-%s-%s' % (digest, DST.lower()))
    if reiniciar and work.exists():
        log('se descarta lo traducido antes y se empieza de cero')
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    previo = _leer_estado(work)
    tr = Translator(work / 'cache.json')
    if previo and tr.cache:
        log('continuando la traducción anterior (%s/%s páginas, %d fragmentos ya traducidos)'
            % (previo.get('hecho', 0), previo.get('total') or '?', len(tr.cache)))
    estado = {'origen': str(src), 'salida': str(dst), 'de': SRC, 'a': DST,
              'hecho': (previo or {}).get('hecho', 0), 'total': (previo or {}).get('total'),
              'inicio': (previo or {}).get('inicio') or datetime.datetime.now().isoformat(timespec='seconds')}
    _guardar_estado(work, estado)

    def progreso(hecho, total):
        estado['total'] = total
        estado['hecho'] = max(hecho, estado.get('hecho') or 0)
        _guardar_estado(work, estado)

    log('traduciendo «%s» -> «%s» (%s -> %s)' % (src, dst, idiomas.nombre(SRC), idiomas.nombre(DST)))
    try:
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            epub = str(src)
            if src.suffix.lower() != '.epub':
                try:
                    epub = conversor.a_epub(src, tmp, CONVERSOR, log)
                except conversor.ConversionError as e:
                    log('no se puede traducir: %s' % e)
                    return 2
            titulo, serie, indice = personajes.metadatos_epub(epub)
            preparar_personajes(epub, 'archivo:' + digest, titulo or src.stem, serie, indice)
            out = os.path.join(tmp, 'traducido.epub')
            translate_epub(epub, out, tr, progreso)
            resumen_personajes()
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(out, dst)
    except Stop as e:
        log('parado: %s.\nLo traducido está guardado: para seguir, «traducir.py --continuar» '
            '(o repite el mismo comando).' % e)
        return 1
    except KeyboardInterrupt:
        log('\ninterrumpido. Lo traducido está guardado: para seguir, «traducir.py --continuar».')
        return 130
    log('hecho: %s (%d caracteres enviados%s)'
        % (dst, tr.sent, ', %d a motores de pago' % Translator.pagado if Translator.pagado else ''))
    shutil.rmtree(work, ignore_errors=True)
    return 0


FICHAS = os.environ.get('TRADUCTOR_FICHAS', '').strip()


def ruta_fichas():
    return Path(FICHAS) if FICHAS else WORK / 'personajes.db'


def uuid_biblioteca(library):
    """Identificador único de la biblioteca de Calibre (solo lectura)."""
    try:
        c = sqlite3.connect('file:%s?mode=ro' % urllib.request.pathname2url(
            str(Path(library) / 'metadata.db')), uri=True, timeout=30)
        try:
            fila = c.execute('SELECT uuid FROM library_id').fetchone()
        finally:
            c.close()
        return fila[0] if fila else 'biblioteca'
    except sqlite3.Error:
        return 'biblioteca'


def preparar_personajes(epub, clave, titulo, serie, indice):
    """Carga la ficha del libro (la crea si el libro no se ha analizado nunca) y prepara
    los nombres sustitutos y el contexto del narrador para los motores."""
    global NOMBRES, CONTEXTO, CONTEXTO_LIBRO, CONTEXTOS, GENERO_LIBRO, GENEROS, NARRADORA
    NOMBRES, CONTEXTO, CONTEXTO_LIBRO, CONTEXTOS = None, '', '', {}
    GENERO_LIBRO, GENEROS, NARRADORA = '', {}, False
    del CAMBIOS[:]
    if not PERSONAJES:
        return
    try:
        c = fichas.abrir(ruta_fichas())
    except (sqlite3.Error, OSError) as e:
        log('  aviso: no se puede abrir la base de datos de personajes (%s): se traduce sin ficha' % e)
        return
    try:
        analizado = c.execute('SELECT 1 FROM libros WHERE clave = ?', (clave,)).fetchone()
        if not analizado and SRC in ('en', 'auto'):
            try:
                resultado = personajes.analizar_epub(epub)
            except Exception as e:      # un libro raro no debe impedir traducirlo
                log('  aviso: no se han podido detectar los personajes (%s)' % e)
            else:
                fichas.guardar_analisis(c, clave, titulo, serie, indice, SRC, resultado)
                log('  personajes detectados: %d' % len(resultado['personajes']))
        f = fichas.ficha(c, clave, serie)
    finally:
        c.close()
    NOMBRES = sustitucion.Sustituidor(f, DST)
    n = f['narrador']
    if n['persona'] == 'primera':
        # el género que se fijó para el narrador o, si no, el de su personaje en la ficha
        genero = n['genero'] if n['genero'] != 'desconocido' else fichas.genero_de(f, n.get('nombre'))
        CONTEXTO_LIBRO = contexto_narrador(genero, n.get('nombre'))
        GENERO_LIBRO = genero
    # varios narradores: cada capítulo con el género de su narrador
    for archivo, quien in f.get('capitulos', {}).items():
        GENEROS[archivo] = fichas.genero_de(f, quien)
        texto = contexto_narrador(GENEROS[archivo], quien)
        if texto:
            CONTEXTOS[archivo] = texto
    CONTEXTO = CONTEXTO_LIBRO
    con = sum(1 for p in f['personajes'] if p['genero'] != 'desconocido')
    narradores = sorted(set(f.get('capitulos', {}).values()))
    log('  ficha de personajes: %d con género conocido%s%s' % (
        con, '' if NOMBRES.idioma_valido else ' (sin nombres sustitutos para este idioma)',
        '; narradores por capítulo: %s' % ', '.join('%s (%s)' % (q, fichas.genero_de(f, q)) for q in narradores)
        if narradores else '; narrador %s' % n['genero'] if CONTEXTO_LIBRO else ''))


def contexto_narrador(genero, nombre=None):
    """Nota para DeepL y la IA con el género del narrador en primera persona ('' si no se sabe)."""
    if genero not in ('masculino', 'femenino'):
        return ''
    return ('The story is narrated in the first person by %s%s: words that refer to the '
            'narrator ("I", "me") take the %s gender.'
            % ('a woman' if genero == 'femenino' else 'a man', ' (%s)' % nombre if nombre else '',
               'feminine' if genero == 'femenino' else 'masculine'))


def resumen_formato():
    if FORMATO['conservado'] or FORMATO['perdido']:
        log('  formato (cursiva, negrita, saltos de línea...): conservado en %d fragmentos%s' % (
            FORMATO['conservado'], '; %d traducidos sin él porque el motor alteró las etiquetas'
            % FORMATO['perdido'] if FORMATO['perdido'] else ''))
    FORMATO['conservado'] = FORMATO['perdido'] = 0


def resumen_personajes():
    resumen_formato()
    if NOMBRES and NOMBRES.usados:
        log('  nombres sustitutos en %d fragmentos%s' % (
            NOMBRES.usados, '; %d se tradujeron sin ellos porque el motor los alteró' % NOMBRES.fallos
            if NOMBRES.fallos else ''))
    if CAMBIOS:
        if VER_CORRECCIONES:
            log('  narradora: %d correcciones de género:' % len(CAMBIOS))
            for a, d in CAMBIOS:
                log('    «%s» -> «%s»' % (a, d))
        else:
            ejemplos = ', '.join('«%s» -> «%s»' % (a, d) for a, d in CAMBIOS[:4])
            log('  narradora: %d correcciones de género (%s%s; --ver-correcciones las lista todas)' % (
                len(CAMBIOS), ejemplos, '...' if len(CAMBIOS) > 4 else ''))


def mostrar_ficha(f, lugares=()):
    n = f['narrador']
    if f.get('capitulos'):
        cuenta = {}
        for quien in f['capitulos'].values():
            cuenta[quien] = cuenta.get(quien, 0) + 1
        log('narradores en primera persona, uno por capítulo: %s' % ', '.join(
            '%s (%s, %d capítulos)' % (q, fichas.genero_de(f, q), k)
            for q, k in sorted(cuenta.items(), key=lambda x: -x[1])))
    else:
        log('narrador: %s persona, género %s%s' % (n['persona'], n['genero'],
                                                 ' (corregido)' if n.get('origen') == 'usuario' else ''))
    if not f['personajes']:
        log('no se han detectado personajes')
    else:
        log('\n%-24s %-12s %9s %9s  %s' % ('personaje', 'género', 'menciones', 'confianza', 'alias'))
        for p in f['personajes']:
            marca = ' *' if p['origen'] == 'usuario' else ''
            log('%-24s %-12s %9d %9s  %s%s' % (p['nombre'][:24], p['genero'], p['menciones'],
                                             '%d%%' % round(100 * p['confianza']) if p['genero'] != 'desconocido' else '-',
                                             ', '.join(p['alias']), marca))
    if n.get('nombre'):
        log('narra: %s%s' % (n['nombre'], '' if n.get('origen') == 'usuario'
                                         else ' (deducido; indica su género en la ficha)'))
    if lugares:
        log('\nlugares y otros nombres (no se tratan como personajes): %s' % ', '.join(lugares))
    log('\nficha: %s  (%s)' % (f['ambito'], ruta_fichas()))


def detectar_personajes(archivo=None, library=None, book_id=None, narrador=None):
    """Analiza el libro (solo lo lee), guarda la ficha y la muestra."""
    if SRC not in ('en', 'auto'):
        log('aviso: la detección de personajes está pensada para libros en inglés')
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        if archivo:
            src = Path(archivo).resolve()
            if not src.is_file():
                log('no existe el archivo: %s' % src)
                return 2
            epub = str(src)
            if src.suffix.lower() != '.epub':
                try:
                    epub = conversor.a_epub(src, tmp, CONVERSOR, log)
                except conversor.ConversionError as e:
                    log('no se puede analizar: %s' % e)
                    return 2
            titulo, serie, indice = personajes.metadatos_epub(epub)
            clave = 'archivo:' + hashlib.sha1(src.read_bytes()).hexdigest()[:16]
            titulo = titulo or src.stem
        else:
            info = book_info(library, book_id)
            if not info:
                log('libro %d: no existe en la biblioteca' % book_id)
                return 2
            epub = source_epub(info, tmp)
            if not epub:
                log('libro %d: sin EPUB ni formato convertible' % book_id)
                return 2
            titulo, serie, indice = info['title'], info.get('series') or '', info.get('series_index') or ''
            clave = 'calibre:%s:%d' % (uuid_biblioteca(library), book_id)
        log('analizando «%s»%s' % (titulo, ' (serie «%s» #%s)' % (serie, indice) if serie else ''))
        resultado = personajes.analizar_epub(epub)
    c = fichas.abrir(ruta_fichas())
    try:
        amb = fichas.guardar_analisis(c, clave, titulo, serie, indice, SRC, resultado)
        if narrador:
            fichas.corregir_narrador(c, amb, persona='primera' if narrador != 'desconocido' else None,
                                     genero=narrador)
        mostrar_ficha(fichas.ficha(c, clave, serie), resultado['lugares'])
    finally:
        c.close()
    return 0


def main():
    global MOTORES, RESPALDO, USAR_RESPALDO, WORK, CONVERSOR, SRC, DST, PERSONAJES, VER_CORRECCIONES
    ap = argparse.ArgumentParser(
        description='Traduce libros (por defecto del inglés al castellano): un archivo EPUB '
                    'suelto, un libro de Calibre o la estantería de Calibre-Web.')
    ap.add_argument('--de', metavar='IDIOMA',
                    help='idioma original (código como en, fr, de... o auto para detectarlo; '
                         'por defecto TRADUCTOR_ORIGEN o en)')
    ap.add_argument('--a', metavar='IDIOMA', dest='destino',
                    help='idioma al que traducir (es, fr, pt-BR, zh-CN...; por defecto '
                         'TRADUCTOR_DESTINO o es)')
    ap.add_argument('--idiomas', action='store_true',
                    help='lista los idiomas y qué motores admiten cada uno')
    ap.add_argument('archivo', nargs='?',
                    help='libro a traducir (EPUB, o AZW3, MOBI, DOCX, ODT, FB2, RTF, HTML, TXT... '
                         'que se pasan antes a EPUB). Solo lee este archivo y crea el traducido: '
                         'no toca ninguna biblioteca')
    ap.add_argument('--conversor', choices=conversor.CONVERSORES,
                    help='herramienta para pasar a EPUB: auto (por defecto: Calibre si está; si no, '
                         'pandoc o mobi según el formato), calibre, pandoc o mobi')
    ap.add_argument('--personajes', action='store_true',
                    help='con un archivo o --book: detecta los personajes del libro (nombre, alias, '
                         'género) y guarda la ficha; no traduce ni modifica nada')
    ap.add_argument('--narrador', choices=('femenino', 'masculino', 'desconocido'),
                    help='con --personajes: fija el género del narrador en primera persona')
    ap.add_argument('--sin-personajes', action='store_true',
                    help='traducir sin usar la ficha de personajes (sin nombres sustitutos)')
    ap.add_argument('--ver-correcciones', action='store_true',
                    help='listar todas las correcciones de género de la narradora al terminar')
    ap.add_argument('--herramientas', action='store_true',
                    help='muestra qué conversores hay instalados y qué formatos admite cada uno')
    ap.add_argument('-o', '--salida',
                    help='archivo de salida (por defecto «nombre (ES).epub» junto al original, '
                         'con el código del idioma de destino)')
    ap.add_argument('--motores',
                    help='motores en orden, p. ej. deepl,google-cloud (sustituye a TRADUCTOR_MOTORES)')
    ap.add_argument('--respaldo',
                    help='gratuitos de respaldo en orden, p. ej. google,edge (sustituye a TRADUCTOR_RESPALDO)')
    ap.add_argument('--sin-respaldo', action='store_true',
                    help='no usar los gratuitos si fallan o se acaba la cuota de los motores elegidos')
    ap.add_argument('--continuar', nargs='?', type=int, const=1, metavar='N',
                    help='retoma la traducción que se cortó (la más reciente, o la N de --pendientes)')
    ap.add_argument('--pendientes', action='store_true',
                    help='lista las traducciones que se cortaron a medias')
    ap.add_argument('--reiniciar', action='store_true',
                    help='con un archivo: descarta lo traducido antes y empieza de cero')
    calibre = ap.add_argument_group(
        'modo Calibre-Web (el que usa Docker; MODIFICA la biblioteca y las estanterías)')
    calibre.add_argument('--estanteria', action='store_true',
                         help='traduce los libros de la estantería de pendientes y los añade a la biblioteca')
    calibre.add_argument('--book', type=int, help='traduce un libro de la biblioteca por su ID')
    calibre.add_argument('--library', default=LIBRARY, help='ruta de la biblioteca de Calibre')
    calibre.add_argument('--no-shelf', action='store_true',
                         help='con --book: no tocar las estanterías de Calibre-Web')
    a = ap.parse_args()
    if a.herramientas:
        hay = conversor.disponibles()
        formatos = {'calibre': 'todos, incluido PDF',
                    'pandoc': ', '.join(sorted(conversor.PANDOC)),
                    'mobi': ', '.join(sorted(conversor.KINDLE)) + ' (MOBI antiguo: necesita también pandoc)'}
        for n in ('calibre', 'pandoc', 'mobi'):
            log('%-8s %-15s %s' % (n, 'instalado' if hay[n] else 'no instalado', formatos[n]))
        return 0
    if a.idiomas:
        log('%-11s %-32s %-10s %-10s %s' % ('código', 'idioma', 'Edge', 'Google', 'DeepL'))
        for code, nom, edge, google, deepl in idiomas.tabla():
            log('%-11s %-32s %-10s %-10s %s' % (code, nom[:32], edge or '-', google or '-', deepl or '-'))
        log('\n(google-cloud admite los mismos que google; DeepL solo los que traduce con '
            'formato HTML. Lista generada el %s)' % idiomas.DATOS.get('generado', '?'))
        return 0
    if a.de:
        SRC = idiomas.normalizar(a.de)
    if a.destino:
        DST = idiomas.normalizar(a.destino)
    if a.conversor:
        CONVERSOR = a.conversor
    sueltos = a.archivo or a.continuar is not None or a.pendientes
    modos = (a.archivo, a.continuar is not None, a.pendientes, a.book, a.estanteria)
    if sum(map(bool, modos)) > 1:
        ap.error('usa solo una de estas: un archivo, --continuar, --pendientes, --estanteria o --book')
    if not any(modos):
        # sin modo explícito no se hace nada: nunca se toca Calibre por accidente
        ap.print_help()
        return 2
    if a.reiniciar and not a.archivo:
        ap.error('--reiniciar se usa junto con un archivo')
    if a.personajes and not (a.archivo or a.book):
        ap.error('--personajes se usa junto con un archivo o con --book')
    if a.narrador and not a.personajes:
        ap.error('--narrador se usa junto con --personajes')
    if a.sin_personajes:
        PERSONAJES = False
    if a.ver_correcciones:
        VER_CORRECCIONES = True
    if a.motores:
        MOTORES = a.motores
    if a.respaldo:
        RESPALDO = a.respaldo
    if a.sin_respaldo:
        USAR_RESPALDO = False
    if sueltos and 'TRADUCTOR_WORK' not in os.environ:
        # uso suelto: la caché va en la carpeta del usuario, no en /var/lib
        WORK = Path.home() / '.cache' / 'traductor-epub'
    try:
        WORK.mkdir(parents=True, exist_ok=True)
        (WORK / '.prueba-escritura').touch()
        (WORK / '.prueba-escritura').unlink()
    except OSError as e:
        log('no se puede escribir en la carpeta de trabajo %s (%s). Cambia TRADUCTOR_WORK o '
            'sus permisos.' % (WORK, e.strerror or e))
        return 2
    if a.pendientes:
        return listar_pendientes()
    if a.personajes:
        # solo lee el libro: no hace falta motor de traducción
        if a.archivo:
            return detectar_personajes(archivo=a.archivo, narrador=a.narrador)
        return detectar_personajes(library=a.library, book_id=a.book, narrador=a.narrador)
    if a.continuar is not None and not (a.de or a.destino):
        # se retoma con los mismos idiomas con los que se empezó
        lista = pendientes()
        if 1 <= a.continuar <= len(lista):
            SRC = lista[a.continuar - 1].get('de', SRC)
            DST = lista[a.continuar - 1].get('a', DST)
    if DST == idiomas.AUTO or not idiomas.conocido(DST):
        log('idioma de destino desconocido: «%s» (mira --idiomas)' % DST)
        return 2
    if not idiomas.conocido(SRC):
        log('idioma de origen desconocido: «%s» (mira --idiomas, o usa auto)' % SRC)
        return 2
    if SRC.lower() == DST.lower():
        log('el idioma de origen y el de destino son el mismo (%s)' % DST)
        return 2
    log('idiomas: %s (%s) -> %s (%s)' % (idiomas.nombre(SRC), SRC, idiomas.nombre(DST), DST))
    Translator.ENGINES = configurar_motores()
    modelos = {'Claude': motores_ia.CLAUDE_MODEL, 'ChatGPT': motores_ia.OPENAI_MODEL}
    log('motores: %s%s%s' % (' -> '.join('%s (%s)' % (e[0], modelos[e[0]]) if e[0] in modelos else e[0]
                                         for e in Translator.ENGINES),
                             '' if USAR_RESPALDO else ' (sin respaldo gratuito)',
                             ' (límite de pago: %d caracteres)' % LIMITE_PAGO if LIMITE_PAGO else ''))
    if a.continuar is not None:
        return continuar(a.continuar)
    if a.archivo:
        return translate_file(a.archivo, a.salida, a.reiniciar)
    if IMPORTACION:
        if not os.path.isdir(IMPORTACION) or not os.access(IMPORTACION, os.W_OK):
            log('no se puede escribir en la carpeta de importación %s (TRADUCTOR_IMPORTACION)'
                % IMPORTACION)
            return 2
        log('los libros traducidos se dejan en la carpeta de importación %s' % IMPORTACION)
    ids = [a.book] if a.book else shelf_books(APP_DB)
    use_shelf = not a.no_shelf and (a.book is None or a.book in shelf_books(APP_DB))
    if not ids:
        log('la estantería «%s» está vacía' % SHELF)
        return 0
    errors = 0
    for book_id in ids:
        try:
            process(a.library, book_id, use_shelf)
            if Translator.pagado:
                log('  caracteres enviados a motores de pago hasta ahora: %d' % Translator.pagado)
        except Stop as e:
            log('  parado: %s; se sigue en la próxima pasada' % e)
            return 1
        except Pendiente as e:   # la traducción está hecha y guardada en caché
            log('  aviso: %s' % e)
        except Exception as e:  # un libro roto no debe parar a los demás
            errors += 1
            log('  error con el libro %d: %s' % (book_id, e))
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
