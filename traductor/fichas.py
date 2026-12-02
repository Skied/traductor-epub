"""Base de datos de fichas de personajes (SQLite), independiente de Calibre.

Los personajes se guardan por «ámbito»: la serie del libro si la tiene (así la
segunda parte hereda los de la primera) o el propio libro si no. Cada dato
recuerda si lo detectó el programa («auto») o lo corrigió una persona
(«usuario»): al volver a analizar, lo corregido nunca se sobrescribe.

Tablas:
  libros(clave, titulo, serie, indice, idioma, analizado)
  personajes(ambito, nombre, alias, genero, traducir, traduccion, menciones,
             confianza, origen)
  narradores(ambito, persona, genero, origen)
"""
import datetime
import json
import sqlite3
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS libros (
    clave      TEXT PRIMARY KEY,      -- calibre:<uuid biblioteca>:<id>  o  archivo:<resumen>
    titulo     TEXT,
    serie      TEXT,
    indice     TEXT,
    idioma     TEXT,
    analizado  TEXT
);
CREATE TABLE IF NOT EXISTS personajes (
    id         INTEGER PRIMARY KEY,
    ambito     TEXT NOT NULL,         -- serie:<nombre en minúsculas>  o  libro:<clave>
    nombre     TEXT NOT NULL,
    alias      TEXT NOT NULL DEFAULT '[]',   -- lista JSON
    genero     TEXT NOT NULL DEFAULT 'desconocido',
    traducir   INTEGER NOT NULL DEFAULT 0,    -- 0: se deja el nombre como está
    traduccion TEXT,                          -- nombre propuesto si traducir = 1
    menciones  INTEGER NOT NULL DEFAULT 0,
    confianza  REAL NOT NULL DEFAULT 0,
    origen     TEXT NOT NULL DEFAULT 'auto', -- auto | usuario
    UNIQUE (ambito, nombre)
);
CREATE TABLE IF NOT EXISTS narradores (
    ambito     TEXT PRIMARY KEY,
    persona    TEXT NOT NULL DEFAULT 'tercera',
    genero     TEXT NOT NULL DEFAULT 'desconocido',
    nombre     TEXT,                  -- personaje que narra (primera persona), si se sabe
    origen     TEXT NOT NULL DEFAULT 'auto'
);
CREATE TABLE IF NOT EXISTS capitulos (   -- libros con varios narradores en primera persona
    clave      TEXT NOT NULL,         -- libro
    archivo    TEXT NOT NULL,         -- documento del capítulo dentro del EPUB
    narrador   TEXT NOT NULL,         -- personaje que lo narra
    origen     TEXT NOT NULL DEFAULT 'auto',
    PRIMARY KEY (clave, archivo)
);
"""


def ahora():
    return datetime.datetime.now().isoformat(timespec='seconds')


def abrir(ruta):
    Path(ruta).parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(ruta), timeout=30)
    c.row_factory = sqlite3.Row
    c.executescript(ESQUEMA)
    return c


def ambito(clave, serie):
    return 'serie:' + serie.strip().lower() if serie and serie.strip() else 'libro:' + clave


def guardar_analisis(c, clave, titulo, serie, indice, idioma, resultado):
    """Guarda el resultado de personajes.analizar() sin pisar lo corregido a mano."""
    amb = ambito(clave, serie)
    with c:
        c.execute('INSERT INTO libros (clave, titulo, serie, indice, idioma, analizado) '
                  'VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(clave) DO UPDATE SET titulo = excluded.titulo, '
                  'serie = excluded.serie, indice = excluded.indice, idioma = excluded.idioma, '
                  'analizado = excluded.analizado',
                  (clave, titulo, serie, str(indice or ''), idioma, ahora()))
        for p in resultado['personajes']:
            fila = c.execute('SELECT id, origen, alias, genero, menciones, confianza FROM personajes '
                             'WHERE ambito = ? AND nombre = ?', (amb, p['nombre'])).fetchone()
            if fila is None:
                c.execute('INSERT INTO personajes (ambito, nombre, alias, genero, menciones, confianza) '
                          'VALUES (?, ?, ?, ?, ?, ?)',
                          (amb, p['nombre'], json.dumps(p['alias'], ensure_ascii=False),
                           p['genero'], p['menciones'], p['confianza']))
                continue
            menciones = max(fila['menciones'], p['menciones'])
            if fila['origen'] == 'usuario':
                c.execute('UPDATE personajes SET menciones = ? WHERE id = ?', (menciones, fila['id']))
                continue
            alias = sorted(set(json.loads(fila['alias'])) | set(p['alias']))
            # en una serie, un libro donde el personaje sale poco no debe pisar lo que
            # se dedujo con más pruebas en otro: el género solo cambia si hay más confianza
            mejor = fila['genero'] == 'desconocido' or p['confianza'] > fila['confianza']
            genero, confianza = (p['genero'], p['confianza']) if mejor else (fila['genero'], fila['confianza'])
            c.execute('UPDATE personajes SET alias = ?, genero = ?, menciones = ?, confianza = ? '
                      'WHERE id = ?', (json.dumps(alias, ensure_ascii=False), genero,
                                       menciones, confianza, fila['id']))
        n = resultado['narrador']
        fila = c.execute('SELECT origen FROM narradores WHERE ambito = ?', (amb,)).fetchone()
        if fila is None:
            c.execute('INSERT INTO narradores (ambito, persona, genero, nombre) VALUES (?, ?, ?, ?)',
                      (amb, n['persona'], n['genero'], n.get('posible_nombre')))
        elif fila['origen'] == 'auto':
            c.execute('UPDATE narradores SET persona = ?, genero = ?, nombre = ? WHERE ambito = ?',
                      (n['persona'], n['genero'], n.get('posible_nombre'), amb))
        # narrador de cada capítulo (es del libro, no de la serie)
        for archivo, narrador in (resultado.get('capitulos') or {}).items():
            c.execute('INSERT INTO capitulos (clave, archivo, narrador) VALUES (?, ?, ?) '
                      'ON CONFLICT(clave, archivo) DO UPDATE SET narrador = excluded.narrador '
                      "WHERE capitulos.origen = 'auto'", (clave, archivo, narrador))
    return amb


def ficha(c, clave, serie=''):
    """Ficha que usa un libro: personajes de su serie (o del libro) y narrador."""
    amb = ambito(clave, serie)
    personajes = [dict(r, alias=json.loads(r['alias'])) for r in c.execute(
        'SELECT nombre, alias, genero, traducir, traduccion, menciones, confianza, origen '
        'FROM personajes WHERE ambito = ? ORDER BY menciones DESC, nombre', (amb,))]
    fila = c.execute('SELECT persona, genero, nombre, origen FROM narradores WHERE ambito = ?',
                     (amb,)).fetchone()
    narrador = dict(fila) if fila else {'persona': 'tercera', 'genero': 'desconocido',
                                        'nombre': None, 'origen': 'auto'}
    capitulos = {r['archivo']: r['narrador'] for r in c.execute(
        'SELECT archivo, narrador FROM capitulos WHERE clave = ?', (clave,))}
    return {'ambito': amb, 'narrador': narrador, 'personajes': personajes, 'capitulos': capitulos}


def genero_de(f, nombre):
    """Género de un personaje de la ficha por su nombre o un alias."""
    bajo = (nombre or '').lower()
    for p in f['personajes']:
        if p['nombre'].lower() == bajo or bajo in (a.lower() for a in p['alias']):
            return p['genero']
    return 'desconocido'


def corregir_personaje(c, amb, nombre, **campos):
    """Corrección manual (la usarán la miniweb y las pruebas): marca el dato como «usuario»."""
    permitidos = {'genero', 'traducir', 'traduccion', 'alias'}
    cambios = {k: (json.dumps(v, ensure_ascii=False) if k == 'alias' else v)
               for k, v in campos.items() if k in permitidos}
    if not cambios:
        return
    sets = ', '.join('%s = ?' % k for k in cambios)
    with c:
        hecho = c.execute('UPDATE personajes SET %s, origen = \'usuario\' WHERE ambito = ? AND nombre = ?'
                          % sets, (*cambios.values(), amb, nombre)).rowcount
        if not hecho:
            c.execute('INSERT INTO personajes (ambito, nombre, origen) VALUES (?, ?, \'usuario\')',
                      (amb, nombre))
            c.execute('UPDATE personajes SET %s WHERE ambito = ? AND nombre = ?' % sets,
                      (*cambios.values(), amb, nombre))


def corregir_narrador(c, amb, persona=None, genero=None, nombre=None):
    with c:
        c.execute('INSERT INTO narradores (ambito, persona, genero, nombre, origen) '
                  'VALUES (?, ?, ?, ?, \'usuario\') '
                  'ON CONFLICT(ambito) DO UPDATE SET persona = COALESCE(?, persona), '
                  'genero = COALESCE(?, genero), nombre = COALESCE(?, nombre), origen = \'usuario\'',
                  (amb, persona or 'tercera', genero or 'desconocido', nombre, persona, genero, nombre))
