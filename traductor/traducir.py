#!/usr/bin/env python3
"""Traductor nocturno de libros de Calibre (inglés -> castellano).

Lee la estantería «Libros pendientes de traducir» de Calibre-Web, traduce el
EPUB de cada libro y lo añade a la biblioteca como libro aparte
«Título (ES)», con idioma español y la etiqueta «Translated». Al terminar saca
el original de la estantería de pendientes, lo archiva y lo pasa a
«Libros traducidos».

Lo traducido se guarda en caché por libro, así que si se corta (fin de la
ventana nocturna, error de red) la noche siguiente continúa donde lo dejó.

Motores de traducción (TRADUCTOR_MOTORES, en orden de preferencia; si uno
falla o se queda sin cuota se pasa al siguiente):
  deepl          DeepL API, de pago o plan gratuito (DEEPL_API_KEY)
  google-cloud   Google Cloud Translation, de pago (GOOGLE_API_KEY)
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
import datetime
import hashlib
import html
import html.entities
import io
import json
import os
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

LIBRARY = os.environ.get('TRADUCTOR_LIBRARY', '/srv/calibre/Mi Biblioteca')
APP_DB = os.environ.get('TRADUCTOR_APP_DB', '/var/lib/calibre-web/app.db')
SHELF = os.environ.get('TRADUCTOR_SHELF', 'Libros pendientes de traducir')
DONE_SHELF = os.environ.get('TRADUCTOR_DONE_SHELF', 'Libros traducidos')
WORK = Path(os.environ.get('TRADUCTOR_WORK', '/var/lib/traductor'))
TAG = 'Translated'
SUFFIX = ' (ES)'
SRC, DST = 'en', 'es'
EDGE = os.environ.get('TRADUCTOR_EDGE_URL',  # se puede cambiar para probar el cambio a Google
                      'https://edge.microsoft.com/translate/translatetext'
                      '?isEnterpriseClient=false&from=%s&to=%s' % (SRC, DST))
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
        return hashlib.sha1(text.encode('utf-8')).hexdigest()

    def save(self):
        tmp = self.cache_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.cache, ensure_ascii=False), 'utf-8')
        tmp.replace(self.cache_file)

    # Motores, en el orden de TRADUCTOR_MOTORES. Si uno falla tras varios
    # reintentos (o rechaza la clave / se queda sin cuota), el resto de la
    # ejecución usa el siguiente; la noche siguiente se vuelve a empezar por el primero.
    def _deepl(self, texts):
        payload = {'text': texts, 'source_lang': SRC.upper(), 'target_lang': DST.upper(),
                   'tag_handling': 'html'}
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
        payload = {'q': texts, 'source': SRC, 'target': DST, 'format': 'html'}
        req = urllib.request.Request(GOOGLE_CLOUD, data=json.dumps(payload).encode('utf-8'),
                                     headers={'Content-Type': 'application/json',
                                              'X-Goog-Api-Key': GOOGLE_CLOUD_KEY})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.load(r)
        out = [t['translatedText'] for t in data['data']['translations']]
        if len(out) != len(texts):
            raise ValueError('respuesta incompleta')
        return out

    def _edge(self, texts):
        req = urllib.request.Request(EDGE, data=json.dumps(texts).encode('utf-8'),
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
        out = [d['translations'][0]['text'] for d in data]
        if len(out) != len(texts):
            raise ValueError('respuesta incompleta')
        return out

    def _google(self, texts):
        out = []
        for t in texts:          # este servicio traduce un fragmento por petición
            q = urllib.parse.urlencode({'client': 'gtx', 'sl': SRC, 'tl': DST,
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
    'edge': ('Edge', '_edge', 4, False),
    'google': ('Google', '_google', 6, False),
}


def _lista(texto):
    return [m.strip().lower() for m in (texto or '').split(',') if m.strip()]


def configurar_motores():
    """Lista final de motores: TRADUCTOR_MOTORES y, detrás, el respaldo gratuito
    (TRADUCTOR_RESPALDO) salvo que TRADUCTOR_USAR_RESPALDO=0. Omite los de pago sin clave."""
    claves = {'deepl': DEEPL_KEY, 'google-cloud': GOOGLE_CLOUD_KEY}
    elegidos = []
    for n in _lista(MOTORES):
        if n not in DISPONIBLES:
            log('aviso: motor desconocido «%s» (válidos: %s)' % (n, ', '.join(DISPONIBLES)))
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
    for kind, el in found:
        if kind in ('html', 'inline'):
            text, tags = inner_html(el)
            srcs.append(text)
            tags_list.append(tags)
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
    dsts = tr.translate(srcs)
    if extra:
        title.text = html.unescape(dsts.pop())
    fallos = 0
    for (kind, el), dst, tags, src in zip(found, dsts, tags_list, srcs):
        if kind in ('html', 'inline'):
            # deja intactos la etiqueta y los atributos propios del elemento
            # (p.ej. <span class="...">); solo se traduce su contenido.
            if not set_inner_html(el, dst, tags):
                alt = tr.retry_alt(src)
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
    if fallos:
        log('  aviso: %d fragmento(s) de %s se han dejado en inglés '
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


def translate_epub(src, dst, tr, progreso=None):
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
    hecho = 0
    with zipfile.ZipFile(dst, 'w') as zout:
        for info in zin.infolist():
            data = zin.read(info)
            mt = types.get(info.filename, '')
            if mt.endswith(('xhtml+xml', 'html')):
                hecho += 1
                data = translate_xhtml(data, tr, label=info.filename)
                log('  %d/%d %s' % (hecho, total, info.filename))
                if progreso:
                    progreso(hecho, total)
            elif mt == 'application/x-dtbncx+xml':
                data = translate_ncx(data, tr)
            elif info.filename == opf_path:
                for lang in opf.iter('{http://purl.org/dc/elements/1.1/}language'):
                    lang.text = DST
                data = etree.tostring(opf, xml_declaration=True, encoding='utf-8')
            comp = zipfile.ZIP_STORED if info.filename == 'mimetype' else zipfile.ZIP_DEFLATED
            zout.writestr(info, data, compress_type=comp)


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


def add_translated(library, info, epub, tr):
    out = calibredb(library, 'add', '--duplicates', epub)
    m = re.search(r'Added book ids?: ([\d, ]+)', out)
    if not m:
        raise RuntimeError('no se pudo añadir el libro: %s' % out.strip())
    new_id = int(m.group(1).split(',')[0])
    title = info['title'] + SUFFIX
    tags = [t for t in (info.get('tags') or []) if t != TAG] + [TAG]
    authors = info.get('authors') or ''
    if not isinstance(authors, str):      # calibredb lo da como «A & B»
        authors = ' & '.join(authors)
    fields = ['title:' + title,
              'authors:' + authors,
              'tags:' + ','.join(tags),
              'languages:spa']
    if info.get('series'):
        fields += ['series:' + info['series'], 'series_index:%s' % info.get('series_index', 1)]
    if info.get('publisher'):
        fields.append('publisher:' + info['publisher'])
    if info.get('pubdate') and not info['pubdate'].startswith('0101'):
        fields.append('pubdate:' + info['pubdate'])
    if info.get('comments'):
        try:
            fields.append('comments:' + tr.translate([info['comments']])[0])
        except Stop:
            fields.append('comments:' + info['comments'])
    if info.get('cover') and os.path.exists(info['cover']):
        fields.append('cover:' + info['cover'])
    args = ['set_metadata', str(new_id)]
    for f in fields:
        args += ['--field', f]
    calibredb(library, *args)
    return new_id, title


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
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        src = source_epub(info, tmp)
        if not src:
            log('  sin EPUB ni formato convertible (%s): se deja en la estantería'
                % ', '.join(info.get('formats') or []))
            return 'skip'
        out = os.path.join(tmp, 'traducido.epub')
        translate_epub(src, out, tr)
        new_id, title = add_translated(library, info, out, tr)
    log('  añadido como libro %d «%s» (%d caracteres enviados esta vez)'
        % (new_id, title, tr.sent))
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
        log('  %d. %s%s (%s/%s páginas, %s)%s' % (i, e['origen'], pct, e.get('hecho', 0),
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
    dst = (Path(output) if output else src.with_name(src.stem + SUFFIX + '.epub')).resolve()
    if dst == src:
        log('el archivo de salida no puede ser el mismo que el de entrada')
        return 2
    digest = hashlib.sha1(src.read_bytes()).hexdigest()[:16]
    work = WORK / ('archivo-' + digest)
    if reiniciar and work.exists():
        log('se descarta lo traducido antes y se empieza de cero')
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    previo = _leer_estado(work)
    tr = Translator(work / 'cache.json')
    if previo and tr.cache:
        log('continuando la traducción anterior (%s/%s páginas, %d fragmentos ya traducidos)'
            % (previo.get('hecho', 0), previo.get('total') or '?', len(tr.cache)))
    estado = {'origen': str(src), 'salida': str(dst),
              'hecho': (previo or {}).get('hecho', 0), 'total': (previo or {}).get('total'),
              'inicio': (previo or {}).get('inicio') or datetime.datetime.now().isoformat(timespec='seconds')}
    _guardar_estado(work, estado)

    def progreso(hecho, total):
        estado['total'] = total
        estado['hecho'] = max(hecho, estado.get('hecho') or 0)
        _guardar_estado(work, estado)

    log('traduciendo «%s» -> «%s»' % (src, dst))
    try:
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            epub = str(src)
            if src.suffix.lower() != '.epub':
                try:
                    epub = conversor.a_epub(src, tmp, CONVERSOR, log)
                except conversor.ConversionError as e:
                    log('no se puede traducir: %s' % e)
                    return 2
            out = os.path.join(tmp, 'traducido.epub')
            translate_epub(epub, out, tr, progreso)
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


def main():
    global MOTORES, RESPALDO, USAR_RESPALDO, WORK, CONVERSOR
    ap = argparse.ArgumentParser(
        description='Traduce libros del inglés al castellano: un archivo EPUB suelto, '
                    'un libro de Calibre o la estantería de Calibre-Web.')
    ap.add_argument('archivo', nargs='?',
                    help='libro a traducir (EPUB, o AZW3, MOBI, DOCX, ODT, FB2, RTF, HTML, TXT... '
                         'que se pasan antes a EPUB). Solo lee este archivo y crea el traducido: '
                         'no toca ninguna biblioteca')
    ap.add_argument('--conversor', choices=conversor.CONVERSORES,
                    help='herramienta para pasar a EPUB: auto (por defecto: Calibre si está; si no, '
                         'pandoc o mobi según el formato), calibre, pandoc o mobi')
    ap.add_argument('--herramientas', action='store_true',
                    help='muestra qué conversores hay instalados y qué formatos admite cada uno')
    ap.add_argument('-o', '--salida',
                    help='archivo de salida (por defecto «nombre (ES).epub» junto al original)')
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
    Translator.ENGINES = configurar_motores()
    log('motores: %s%s%s' % (' -> '.join(e[0] for e in Translator.ENGINES),
                             '' if USAR_RESPALDO else ' (sin respaldo gratuito)',
                             ' (límite de pago: %d caracteres)' % LIMITE_PAGO if LIMITE_PAGO else ''))
    if a.continuar is not None:
        return continuar(a.continuar)
    if a.archivo:
        return translate_file(a.archivo, a.salida, a.reiniciar)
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
            log('  parado: %s; se sigue la próxima noche' % e)
            return 1
        except Exception as e:  # un libro roto no debe parar a los demás
            errors += 1
            log('  error con el libro %d: %s' % (book_id, e))
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
