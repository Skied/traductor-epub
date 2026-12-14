"""Fuentes incrustadas a las que les faltan letras del idioma de destino.

Muchos EPUB llevan sus fuentes recortadas a los caracteres que usa el libro original:
la Georgia de un libro en inglés puede tener «í» (de «naïve», «café»...) pero no «Í»,
«Ú» ni «Ñ». Al leer la traducción, el lector compone la letra que falta con la base y
una tilde suelta (U+0301) que la fuente sí tiene, sin saber dónde colocarla, y se ve
«I´ndice» o «U´ltimo». Las fuentes que no tienen todas las letras nuevas de la
traducción se cambian por una sustituta del mismo tipo: con remates (Literata, de serie)
o sin remates (Source Sans 3), y cada estilo por el suyo (normal, cursiva, negrita,
negrita cursiva). Si no hay sustituta, o la fuente es de ancho fijo, se quita su
@font-face y el lector usa la suya.
"""
import html
import os
import posixpath
import re
import struct
import unicodedata

EXTENSIONES = ('.ttf', '.otf')
CON, SIN = 'con-remates', 'sin-remates'
# familias sin remates conocidas, para las fuentes que no lo dicen (recortes de Word...)
_SIN_REMATES = re.compile(r'\b(?:sans|arial|helvetica|verdana|tahoma|calibri|aptos|segoe|trebuchet|'
                          r'candara|corbel|century gothic|futura|gill sans|franklin gothic|lucida grande|'
                          r'roboto|open sans|lato|montserrat|raleway|poppins|nunito|inter|ubuntu|'
                          r'oswald|play|avenir|myriad|frutiger|univers|din|grotesk|grotesque)\b', re.I)
_FONT_FACE = re.compile(r'@font-face\s*{[^{}]*}', re.I)
_URL = re.compile(r'url\(\s*([\'"]?)([^\'")]+)\1\s*\)', re.I)


def caracteres(xhtml):
    """Caracteres visibles del texto de una página (sin etiquetas)."""
    if isinstance(xhtml, bytes):
        xhtml = xhtml.decode('utf-8', 'replace')
    xhtml = re.sub(r'<head\b.*?</head>|<style\b.*?</style>', ' ', xhtml, flags=re.S | re.I)
    texto = html.unescape(re.sub(r'<[^>]+>', ' ', xhtml))
    return {c for c in texto if not c.isspace() and unicodedata.category(c)[0] != 'C'}


def _tablas(data):
    """{etiqueta: posición} de las tablas de una fuente TrueType/OpenType; None si no lo es."""
    if data[:4] not in (b'\x00\x01\x00\x00', b'OTTO', b'true'):
        return None
    n = struct.unpack('>H', data[4:6])[0]
    tablas = {}
    for i in range(n):
        tag, _, off, _ = struct.unpack('>4sIII', data[12 + 16 * i:28 + 16 * i])
        tablas[tag] = off
    return tablas


def estilo(data):
    """(negrita, cursiva, ancho_fijo) de una fuente, según sus tablas OS/2, head y post;
    None si no se puede leer."""
    try:
        tablas = _tablas(data)
        if not tablas:
            return None
        negrita = cursiva = fijo = False
        if b'OS/2' in tablas:
            o = tablas[b'OS/2']
            peso, = struct.unpack('>H', data[o + 4:o + 6])
            sel, = struct.unpack('>H', data[o + 62:o + 64])
            negrita, cursiva = peso >= 600 or bool(sel & 0x20), bool(sel & 0x01)
        elif b'head' in tablas:
            mac, = struct.unpack('>H', data[tablas[b'head'] + 44:tablas[b'head'] + 46])
            negrita, cursiva = bool(mac & 1), bool(mac & 2)
        if b'post' in tablas:
            fijo = bool(struct.unpack('>I', data[tablas[b'post'] + 12:tablas[b'post'] + 16])[0])
        return negrita, cursiva, fijo
    except struct.error:
        return None


def sin_remates(data):
    """True si la fuente dice ser sin remates, False si dice tenerlos, None si no lo dice
    (según la clase de familia y el PANOSE de su tabla OS/2)."""
    try:
        o = (_tablas(data) or {}).get(b'OS/2')
        if o is None:
            return None
        clase = data[o + 30]
        familia, remate = data[o + 32], data[o + 33]
    except IndexError:
        return None
    if clase == 8:
        return True
    if clase in (1, 2, 3, 4, 5, 7):
        return False
    if familia == 2 and remate >= 2:                         # PANOSE de texto latino
        return remate >= 11
    return None


def cmap(data):
    """Conjunto de códigos que tiene una fuente TrueType/OpenType; None si no se puede leer
    (otro formato, fuente ofuscada...)."""
    try:
        tablas = _tablas(data)
        if not tablas:
            return None
        base = tablas[b'cmap']
        num = struct.unpack('>H', data[base + 2:base + 4])[0]
        sub = {}
        for i in range(num):
            pid, eid, off = struct.unpack('>HHI', data[base + 4 + 8 * i:base + 12 + 8 * i])
            sub[(pid, eid)] = base + off
        codigos = set()
        for clave in [(3, 10), (0, 4), (0, 6), (3, 1), (0, 3), (0, 1), (0, 0)]:
            if clave not in sub:
                continue
            off = sub[clave]
            fmt = struct.unpack('>H', data[off:off + 2])[0]
            if fmt == 4:
                segs = struct.unpack('>H', data[off + 6:off + 8])[0] // 2
                fin = struct.unpack('>%dH' % segs, data[off + 14:off + 14 + 2 * segs])
                ini = struct.unpack('>%dH' % segs, data[off + 16 + 2 * segs:off + 16 + 4 * segs])
                delta = struct.unpack('>%dh' % segs, data[off + 16 + 4 * segs:off + 16 + 6 * segs])
                p_rango = off + 16 + 6 * segs
                rango = struct.unpack('>%dH' % segs, data[p_rango:p_rango + 2 * segs])
                for s in range(segs):
                    for c in range(ini[s], fin[s] + 1):
                        if c == 0xFFFF:
                            continue
                        if rango[s] == 0:
                            glifo = (c + delta[s]) & 0xFFFF
                        else:
                            p = p_rango + 2 * s + rango[s] + 2 * (c - ini[s])
                            glifo = struct.unpack('>H', data[p:p + 2])[0]
                            glifo = (glifo + delta[s]) & 0xFFFF if glifo else 0
                        if glifo:
                            codigos.add(c)
                return codigos
            if fmt == 12:
                grupos = struct.unpack('>I', data[off + 12:off + 16])[0]
                for g in range(grupos):
                    a, b, glifo = struct.unpack('>III', data[off + 16 + 12 * g:off + 28 + 12 * g])
                    codigos.update(range(a, b + 1) if glifo else range(a + 1, b + 1))
                return codigos
        return None
    except (KeyError, struct.error, IndexError):
        return None


def incompletas(fuentes, nuevos):
    """{nombre: letras que le faltan} de las fuentes (nombre -> bytes) que no tienen
    todas las letras nuevas. Las que no se pueden leer se dejan como están."""
    # solo letras: para una comilla o un signo que falte el lector usa otra fuente y se ve
    # bien; una letra con tilde la compone con una tilde suelta mal colocada
    nuevos = {c for c in nuevos if unicodedata.category(c)[0] == 'L'}
    rotas = {}
    for nombre, data in fuentes.items():
        codigos = cmap(data)
        if codigos is None:
            continue
        faltan = ''.join(sorted(c for c in nuevos if ord(c) not in codigos))
        if faltan:
            rotas[nombre] = faltan
    return rotas


def sustitutas(carpeta):
    """{(negrita, cursiva): (nombre de archivo, bytes)} de las fuentes de la carpeta (sin las
    de ancho fijo). Vacío si la carpeta no existe o no tiene fuentes que se puedan leer."""
    out = {}
    if not carpeta or not os.path.isdir(carpeta):
        return out
    for nombre in sorted(os.listdir(carpeta)):
        if not nombre.lower().endswith(EXTENSIONES):
            continue
        with open(os.path.join(carpeta, nombre), 'rb') as f:
            data = f.read()
        e = estilo(data)
        if e and not e[2] and cmap(data):
            out.setdefault(e[:2], (nombre, data))
    return out


def elegir(disponibles, negrita, cursiva):
    """La sustituta del mismo estilo o, si no está, la más parecida (antes la cursiva que la negrita)."""
    for clave in [(negrita, cursiva), (False, cursiva), (negrita, False), (False, False)]:
        if clave in disponibles:
            return clave
    return next(iter(disponibles), None)


def _estilo_regla(regla, negrita, cursiva):
    """(negrita, cursiva) según font-weight y font-style de la regla; si no los dice, los de la fuente."""
    m = re.search(r'font-weight\s*:\s*([\w-]+)', regla, re.I)
    if m:
        v = m.group(1).lower()
        negrita = v in ('bold', 'bolder') or (v.isdigit() and int(v) >= 600)
    m = re.search(r'font-style\s*:\s*([\w-]+)', regla, re.I)
    if m:
        cursiva = m.group(1).lower() in ('italic', 'oblique')
    return negrita, cursiva


def tipo_regla(regla, sin):
    """CON o SIN: lo que dice la fuente (sin) o, si no lo dice, su nombre en la regla."""
    if sin is None:
        m = re.search(r'font-family\s*:\s*([^;}]*)', regla, re.I)
        sin = bool(m and _SIN_REMATES.search(m.group(1)))
    return SIN if sin else CON


def cambiar_font_face(css, ruta_css, cambios, opciones=None, usadas=None):
    """En el CSS (de ruta_css dentro del EPUB), cada @font-face de una fuente de cambios
    ({ruta en el EPUB: (negrita, cursiva, sin_remates) de la fuente, o None para quitarla})
    apunta a la sustituta de su tipo y estilo de opciones ({CON o SIN: {(negrita, cursiva):
    ruta en el EPUB}}; si no hay de su tipo, la del otro). Las elegidas, (tipo, clave), se
    añaden a usadas. Sin opciones, la regla se quita."""
    carpeta = posixpath.dirname(ruta_css)
    opciones = opciones or {}

    def cambiar(m):
        regla = m.group(0)
        for u in _URL.finditer(regla):
            ruta = posixpath.normpath(posixpath.join(carpeta, u.group(2).split('#')[0]))
            if ruta not in cambios:
                continue
            if cambios[ruta] is None:
                return ''
            negrita, cursiva, sin = cambios[ruta]
            tipo = tipo_regla(regla, sin)
            if not opciones.get(tipo):
                tipo = CON if tipo == SIN else SIN
            clave = elegir(opciones.get(tipo) or {}, *_estilo_regla(regla, negrita, cursiva))
            if clave is None:
                return ''
            if usadas is not None:
                usadas.add((tipo, clave))
            url = posixpath.relpath(opciones[tipo][clave], carpeta or '.')
            # src entero: quita las otras fuentes de la lista (local(), formatos...)
            return re.sub(r'(?<![\w-])src\s*:[^;}]*', 'src: url("%s")' % url, regla, count=1)
        return regla
    return _FONT_FACE.sub(cambiar, css)


def quitar_font_face(css, ruta_css, rotas):
    """Quita del CSS las reglas @font-face de las fuentes rotas."""
    return cambiar_font_face(css, ruta_css, {r: None for r in rotas})
