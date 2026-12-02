#!/usr/bin/env python3
"""Miniweb para revisar y corregir las fichas de personajes del traductor.

    python3 web.py [--puerto 8090]

Usa la misma base de datos que el traductor (TRADUCTOR_FICHAS, o personajes.db en
TRADUCTOR_WORK): lo que se corrige aquí se aplica en la siguiente traducción y nunca
lo sobrescribe un análisis nuevo. Solo librería estándar de Python.

  /                portada: fichas por serie o por libro
  /ficha?a=...     una ficha: narrador, narrador de cada capítulo y personajes
                   (género, alias, nombre traducido, si es un personaje)

Sin usuario ni contraseña: pensada para la red de casa o Tailscale, no para exponerla
a internet. Lleva un código en cada formulario para que otra web abierta en el mismo
navegador no pueda enviar cambios.
"""
import argparse
import hmac
import html
import os
import secrets
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fichas  # noqa: E402

GENEROS = ('femenino', 'masculino', 'desconocido')
PERSONAS = ('primera', 'tercera', 'varios')
ETIQUETAS = {'desconocido': 'indefinido'}   # lo que se ve; en la base sigue el valor
POCAS = 5          # personajes con menos menciones van plegados

ESTILO = """
:root{--f:#1d2433;--s:#5b6578;--b:#e4e7ee;--a:#3a5bd9;--fondo:#f7f8fb;--ok:#1f7a4a}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,sans-serif;color:var(--f);background:var(--fondo)}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;
 padding:12px 20px;background:#fff;border-bottom:1px solid var(--b);position:sticky;top:0;z-index:2}
header a{color:var(--f);text-decoration:none;font-weight:600}main{max-width:1100px;margin:0 auto;padding:20px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 10px}.sub{color:var(--s)}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--b);border-radius:8px;overflow:hidden}
th,td{padding:7px 9px;border-bottom:1px solid var(--b);text-align:left;vertical-align:middle}
th{font-size:12px;text-transform:uppercase;letter-spacing:.03em;color:var(--s);background:#fbfbfd}
tr:last-child td{border-bottom:0}td.n{text-align:right;font-variant-numeric:tabular-nums}
a{color:var(--a)}input[type=text],select{font:inherit;padding:4px 6px;border:1px solid var(--b);border-radius:6px;width:100%}
.usuario{font-size:11px;color:var(--ok);font-weight:600}.poco{display:none}.ver-pocos .poco{display:table-row}
.boton{font:inherit;padding:7px 14px;border-radius:8px;border:1px solid var(--a);background:var(--a);color:#fff;cursor:pointer}
.boton.sec{background:#fff;color:var(--a)}.guardar{position:sticky;bottom:0;padding:12px 0;background:var(--fondo);display:flex;gap:10px;align-items:center}
.aviso{padding:10px 14px;background:#e9f6ef;border:1px solid #bfe3cf;border-radius:8px;margin-bottom:14px}
.velo{padding:26px;text-align:center;background:#fff;border:1px dashed var(--b);border-radius:8px}
.oculto{display:none}label.chk{display:flex;gap:6px;align-items:center;white-space:nowrap}
.etiqueta{display:inline-block;padding:1px 7px;border-radius:10px;font-size:12px;background:#eef1f8;color:var(--s)}
.f{background:#fde8f1;color:#9b2c5c}.m{background:#e6effd;color:#2a52a8}
.interruptor{display:inline-flex;gap:8px;align-items:center;cursor:pointer;user-select:none}
.interruptor input{position:absolute;opacity:0;width:1px;height:1px}
.pista{position:relative;width:36px;height:20px;border-radius:10px;background:#c9ceda;transition:background .15s}
.pista::after{content:'';position:absolute;top:2px;left:2px;width:16px;height:16px;border-radius:50%;
 background:#fff;box-shadow:0 1px 2px rgba(0,0,0,.25);transition:transform .15s}
.interruptor input:checked+.pista{background:var(--a)}.interruptor input:checked+.pista::after{transform:translateX(16px)}
.interruptor input:focus-visible+.pista{outline:2px solid var(--a);outline-offset:2px}
.interruptor input:checked~.no,.interruptor input:not(:checked)~.si{display:none}
.interruptor .no{color:var(--s)}
@media (max-width:760px){.oc-movil{display:none}td,th{padding:6px}}
"""

SCRIPT = """
const clave='traductorSinSpoilers';
function sinSpoilers(){return localStorage.getItem(clave)!=='0'}
function pintar(){const s=sinSpoilers();
 // toggle() con un valor que no es booleano alterna en vez de fijar: siempre true/false
 document.querySelectorAll('[data-spoiler]').forEach(e=>e.classList.toggle('oculto',!!(s&&!e.dataset.visto)));
 document.querySelectorAll('[data-velo]').forEach(e=>e.classList.toggle('oculto',!!(!s||e.dataset.visto)));
 const b=document.getElementById('modo');if(b)b.textContent='Sin spoilers: '+(s?'activado':'desactivado')}
function alternar(){localStorage.setItem(clave,sinSpoilers()?'0':'1');pintar()}
function mostrar(){document.querySelectorAll('[data-spoiler],[data-velo]').forEach(e=>e.dataset.visto=1);pintar()}
document.addEventListener('DOMContentLoaded',pintar);
"""


def esc(x):
    return html.escape('' if x is None else str(x), quote=True)


def pagina(titulo, cuerpo):
    botones = '<button id="modo" class="boton sec" type="button" onclick="alternar()">Sin spoilers</button>'
    return ('<!doctype html><html lang="es"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>%s · Traductor</title><style>%s</style><script>%s</script></head><body>'
            '<header><a href="/">Fichas de personajes</a>%s</header><main>%s</main></body></html>'
            % (esc(titulo), ESTILO, SCRIPT, botones, cuerpo))


def etiqueta_genero(g):
    return '<span class="etiqueta %s">%s</span>' % ({'femenino': 'f', 'masculino': 'm'}.get(g, ''), esc(g))


def nombre_final(p):
    """Cómo queda el nombre en la traducción: el fijado en la ficha o el mismo."""
    return p['traduccion'] if p['traducir'] and p['traduccion'] else p['nombre']


def opciones(valores, actual, vacio=None):
    out = ['<option value="">%s</option>' % esc(vacio)] if vacio is not None else []
    out += ['<option value="%s"%s>%s</option>' % (esc(v), ' selected' if v == actual else '', esc(ETIQUETAS.get(v, v)))
            for v in valores]
    return ''.join(out)


class Miniweb:
    def __init__(self, ruta_db):
        self.ruta_db = ruta_db
        self.csrf = secrets.token_urlsafe(24)

    def db(self):
        return fichas.abrir(self.ruta_db)

    # ---------------------------------------------------------------- páginas

    def portada(self):
        c = self.db()
        try:
            ambitos = fichas.listar_ambitos(c)
        finally:
            c.close()
        if not ambitos:
            return pagina('Fichas', '<h1>Fichas de personajes</h1><p class="sub">Todavía no hay ninguna: '
                          'se crean al traducir un libro o con <code>--personajes</code>.</p>')
        filas = []
        for g in ambitos:
            narrador = ('%d narradores (uno por capítulo)' % g['narradores'] if g['narradores'] > 1
                        else '%s persona%s' % (g['persona'], ', ' + g['genero_narrador']
                                                if g['persona'] == 'primera' else ''))
            filas.append('<tr><td><a href="/ficha?a=%s">%s</a><div class="sub">%s</div></td>'
                         '<td class="n">%d</td><td class="n oc-movil">%d</td><td class="oc-movil">%s</td></tr>' % (
                             urllib.parse.quote(g['ambito']), esc(g['titulo']),
                             'Serie · %d libros' % len(g['libros']) if g['serie'] else 'Libro',
                             g['personajes'], g['con_genero'], esc(narrador)))
        return pagina('Fichas', '<h1>Fichas de personajes</h1><p class="sub">%d fichas. Lo que corrijas se usa '
                      'en la siguiente traducción de cualquier libro de la serie.</p>'
                      '<table><tr><th>Serie o libro</th><th class="n">Personajes</th>'
                      '<th class="n oc-movil">Con género</th><th class="oc-movil">Narrador</th></tr>%s</table>'
                      % (len(ambitos), ''.join(filas)))

    def ficha(self, amb, guardados=None):
        c = self.db()
        try:
            f = fichas.ficha_ambito(c, amb)
        finally:
            c.close()
        if not f['libros']:
            return None
        titulo = f['libros'][0]['serie'] or f['libros'][0]['titulo']
        libros = ''.join('<li>%s%s</li>' % ('#%s · ' % esc(l['indice']) if l['indice'] else '', esc(l['titulo']))
                         for l in f['libros'])
        n = f['narrador']
        # en los desplegables, los personajes y también los narradores ya guardados (aunque luego
        # se marcaran como «no es un personaje»), para no perderlos al guardar
        nombres = {p['nombre'] for p in f['personajes'] if not p['ignorar']}
        nombres |= {cap['narrador'] for l in f['libros'] for cap in l['capitulos']}
        if n.get('nombre'):
            nombres.add(n['nombre'])
        nombres = sorted(nombres, key=str.lower)
        aviso = ('<div class="aviso">Guardado: %d cambios. Se aplicarán en la siguiente traducción.</div>'
                 % guardados) if guardados is not None else ''

        narrador = ('<h2>Narrador</h2><table><tr><th>Persona</th><th>Género</th><th>Quién narra</th></tr>'
                    '<tr><td><select name="n_persona">%s</select></td><td><select name="n_genero">%s</select></td>'
                    '<td data-spoiler><select name="n_nombre">%s</select></td>'
                    '<td data-velo class="sub">oculto</td></tr></table>' % (
                        opciones(PERSONAS, n['persona']), opciones(GENEROS, n['genero']),
                        opciones(nombres, n.get('nombre') or '', '—')))
        capitulos = ''
        for l in f['libros']:
            if not l['capitulos']:
                continue
            filas = ''.join('<tr><td>%s</td><td><select name="cap|%s|%s">%s</select></td></tr>' % (
                esc(cap['archivo'].rsplit('/', 1)[-1]), esc(l['clave']), esc(cap['archivo']),
                opciones(nombres, cap['narrador'], '— nadie —')) for cap in l['capitulos'])
            capitulos += ('<details><summary>%s · %d capítulos con narrador</summary><table>'
                          '<tr><th>Capítulo</th><th>Lo narra</th></tr>%s</table></details>'
                          % (esc(l['titulo']), len(l['capitulos']), filas))
        if capitulos:
            capitulos = ('<h2>Narrador de cada capítulo</h2><div data-spoiler>%s</div>'
                         '<div data-velo class="velo"><p>Oculto por el modo sin spoilers.</p>'
                         '<button type="button" class="boton" onclick="mostrar()">Mostrar</button></div>' % capitulos)

        filas, ignorados, pocos = [], [], 0
        for p in f['personajes']:
            clase = ''
            if p['menciones'] < POCAS and not p['ignorar'] and p['origen'] != 'usuario':
                clase, pocos = ' class="poco"', pocos + 1
            fila = ('<tr%s><td><strong>%s</strong>%s<input type="hidden" name="p%d" value="1"></td>'
                    '<td><select name="p%d_genero">%s</select></td>'
                    '<td class="oc-movil"><input type="text" name="p%d_alias" value="%s"></td>'
                    '<td><input type="text" name="p%d_traduccion" value="%s"></td>'
                    '<td class="n oc-movil">%d</td><td class="n oc-movil">%s</td>'
                    '<td><label class="interruptor"><input type="checkbox" name="p%d_personaje"%s>'
                    '<span class="pista"></span><span class="si">sí</span><span class="no">no</span></label></td></tr>' % (
                        clase, esc(p['nombre']),
                        ' <span class="usuario">corregido</span>' if p['origen'] == 'usuario' else '',
                        p['id'], p['id'], opciones(GENEROS, p['genero']), p['id'], esc(', '.join(p['alias'])),
                        p['id'], esc(nombre_final(p)),
                        p['menciones'], '%d%%' % round(100 * p['confianza']) if p['genero'] != 'desconocido' else '—',
                        p['id'], '' if p['ignorar'] else ' checked'))
            (ignorados if p['ignorar'] else filas).append(fila)
        cabecera = ('<tr><th>Personaje</th><th>Género</th><th class="oc-movil">Alias</th>'
                    '<th>Nombre traducido</th><th class="n oc-movil">Menciones</th>'
                    '<th class="n oc-movil">Confianza</th><th>Es personaje</th></tr>')
        personajes = ('<h2>Personajes</h2><div data-spoiler id="lista"><table>%s%s</table>%s%s</div>'
                      '<div data-velo class="velo"><p>%d personajes ocultos por el modo sin spoilers.</p>'
                      '<button type="button" class="boton" onclick="mostrar()">Mostrar personajes</button></div>' % (
                          cabecera, ''.join(filas),
                          ('<p><button type="button" class="boton sec" onclick="document.getElementById(\'lista\')'
                           '.classList.toggle(\'ver-pocos\')">Mostrar u ocultar %d personajes con menos de %d '
                           'menciones</button></p>' % (pocos, POCAS)) if pocos else '',
                          ('<details><summary>%d marcados como «no es un personaje»</summary><table>%s%s</table>'
                           '</details>' % (len(ignorados), cabecera, ''.join(ignorados))) if ignorados else '',
                          len(filas)))
        cuerpo = ('<h1>%s</h1><ul class="sub">%s</ul>%s<form method="post" action="/ficha">'
                  '<input type="hidden" name="csrf" value="%s"><input type="hidden" name="a" value="%s">'
                  '%s%s%s<div class="guardar"><button class="boton">Guardar cambios</button>'
                  '<span class="sub">Solo se guarda lo que cambies.</span></div></form>' % (
                      esc(titulo), libros, aviso, esc(self.csrf), esc(amb), narrador, capitulos, personajes))
        return pagina(titulo, cuerpo)

    # ---------------------------------------------------------------- guardar

    def guardar(self, datos):
        amb = datos.get('a', [''])[0]
        c = self.db()
        cambios = 0
        try:
            f = fichas.ficha_ambito(c, amb)
            for p in f['personajes']:
                k = 'p%d' % p['id']
                if k not in datos:
                    continue                       # no estaba en el formulario
                nuevo = {
                    'genero': datos.get(k + '_genero', [p['genero']])[0],
                    'alias': [a.strip() for a in datos.get(k + '_alias', [''])[0].split(',') if a.strip()],
                    'ignorar': 0 if k + '_personaje' in datos else 1,     # casilla desmarcada = no es
                }
                if nuevo['genero'] not in GENEROS:
                    nuevo['genero'] = p['genero']
                distinto = {campo: v for campo, v in nuevo.items() if v != p[campo]}
                # el nombre traducido viene relleno con el propio nombre: solo es una traducción
                # si es distinto (y vacío vuelve a dejarlo igual)
                final = datos.get(k + '_traduccion', [''])[0].strip() or p['nombre']
                if final != nombre_final(p):
                    distinto.update(traducir=0, traduccion=None) if final == p['nombre'] else \
                        distinto.update(traducir=1, traduccion=final)
                if distinto:
                    fichas.corregir_personaje(c, amb, p['nombre'], **distinto)
                    cambios += 1
            n = f['narrador']
            persona = datos.get('n_persona', [n['persona']])[0]
            genero = datos.get('n_genero', [n['genero']])[0]
            nombre = datos.get('n_nombre', [n.get('nombre') or ''])[0] or None
            if persona in PERSONAS and genero in GENEROS and \
                    (persona, genero, nombre) != (n['persona'], n['genero'], n.get('nombre')):
                with c:
                    c.execute("INSERT INTO narradores (ambito, persona, genero, nombre, origen) "
                              "VALUES (?, ?, ?, ?, 'usuario') ON CONFLICT(ambito) DO UPDATE SET "
                              "persona = excluded.persona, genero = excluded.genero, nombre = excluded.nombre, "
                              "origen = 'usuario'", (amb, persona, genero, nombre))
                cambios += 1
            for l in f['libros']:
                for cap in l['capitulos']:
                    k = 'cap|%s|%s' % (l['clave'], cap['archivo'])
                    if k in datos and datos[k][0] != cap['narrador']:
                        fichas.corregir_capitulo(c, l['clave'], cap['archivo'], datos[k][0])
                        cambios += 1
        finally:
            c.close()
        return amb, cambios


def servidor(app, host, puerto):
    class Manejador(BaseHTTPRequestHandler):
        server_version = 'traductor-web'

        def log_message(self, fmt, *args):
            sys.stderr.write('%s %s\n' % (self.address_string(), fmt % args))

        def formulario(self):
            largo = int(self.headers.get('Content-Length') or 0)
            if largo > 5_000_000:
                return None
            return urllib.parse.parse_qs(self.rfile.read(largo).decode('utf-8'), keep_blank_values=True)

        def responder(self, codigo, cuerpo='', tipo='text/html; charset=utf-8', extra=None):
            datos = cuerpo.encode('utf-8')
            self.send_response(codigo)
            self.send_header('Content-Type', tipo)
            self.send_header('Content-Length', str(len(datos)))
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'same-origin')
            self.send_header('Cache-Control', 'no-store')
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(datos)

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            q = urllib.parse.parse_qs(url.query)
            if url.path == '/':
                return self.responder(200, app.portada())
            if url.path == '/ficha':
                guardados = int(q['ok'][0]) if q.get('ok', [''])[0].isdigit() else None
                html_ficha = app.ficha(q.get('a', [''])[0], guardados)
                if html_ficha:
                    return self.responder(200, html_ficha)
            self.responder(404, pagina('No encontrado', '<h1>No encontrado</h1><p><a href="/">Volver</a></p>'))

        def do_POST(self):
            ruta = urllib.parse.urlsplit(self.path).path
            datos = self.formulario()
            if datos is None:
                return self.responder(413, 'Demasiado grande', 'text/plain; charset=utf-8')
            if ruta != '/ficha':
                return self.responder(404, 'No encontrado', 'text/plain; charset=utf-8')
            if not hmac.compare_digest(datos.get('csrf', [''])[0], app.csrf):
                return self.responder(403, 'Formulario caducado o de otra página: vuelve a cargar la ficha.',
                                      'text/plain; charset=utf-8')
            amb, cambios = app.guardar(datos)
            self.responder(303, '', extra={'Location': '/ficha?a=%s&ok=%d' % (urllib.parse.quote(amb), cambios)})

    return ThreadingHTTPServer((host, puerto), Manejador)


def main():
    ap = argparse.ArgumentParser(description='Miniweb para corregir las fichas de personajes.')
    ap.add_argument('--host', default=os.environ.get('TRADUCTOR_WEB_HOST', '0.0.0.0'))
    ap.add_argument('--puerto', type=int, default=int(os.environ.get('TRADUCTOR_WEB_PUERTO', '8090')))
    a = ap.parse_args()
    ruta = os.environ.get('TRADUCTOR_FICHAS') or str(Path(os.environ.get('TRADUCTOR_WORK', '/var/lib/traductor'))
                                                      / 'personajes.db')
    s = servidor(Miniweb(ruta), a.host, a.puerto)
    print('miniweb en http://%s:%d (fichas: %s)' % (a.host, a.puerto, ruta), flush=True)
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
