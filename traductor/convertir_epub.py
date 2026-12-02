#!/usr/bin/env python3
"""Añade formato EPUB a los libros en español que no lo tienen (desde AZW3, MOBI o RTF).
Los que no se pueden convertir (solo DOC o PDF) reciben la etiqueta «Sin EPUB»."""
import json, os, subprocess, sys, tempfile
LIB = os.environ.get('TRADUCTOR_LIBRARY', '/srv/calibre/Mi Biblioteca')
ORDER = ('AZW3', 'MOBI', 'AZW', 'RTF', 'DOCX', 'FB2')

def db(*a):
    return subprocess.run(['calibredb', '--with-library', LIB, *a],
                          capture_output=True, text=True, check=True).stdout

books = json.loads(db('list', '--for-machine', '--fields', 'title,formats,tags',
                      '--search', 'languages:"=spa" and not formats:"=EPUB" and not tags:"=Sin EPUB"'))
print(len(books), 'libros sin EPUB', flush=True)
for b in books:
    fmts = {os.path.splitext(f)[1][1:].upper(): f for f in b['formats']}
    src = next((fmts[f] for f in ORDER if f in fmts), None)
    if src:
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, 'libro.epub')
            r = subprocess.run(['ebook-convert', src, out], capture_output=True, text=True)
            if r.returncode == 0 and os.path.exists(out):
                db('add_format', '--dont-replace', str(b['id']), out)
                print('ok', b['id'], b['title'], '<-', os.path.splitext(src)[1], flush=True)
                continue
            print('fallo', b['id'], b['title'], r.stderr.strip()[-200:], flush=True)
    tags = [t for t in b.get('tags') or []] + ['Sin EPUB']
    db('set_metadata', str(b['id']), '--field', 'tags:' + ','.join(dict.fromkeys(tags)))
    print('sin EPUB', b['id'], b['title'], sorted(fmts), flush=True)
# si a un libro marcado se le ha añadido después un EPUB, se le quita la marca
for b in json.loads(db('list', '--for-machine', '--fields', 'tags',
                       '--search', 'tags:"=Sin EPUB" and formats:"=EPUB"')):
    tags = [t for t in b['tags'] if t != 'Sin EPUB']
    db('set_metadata', str(b['id']), '--field', 'tags:' + ','.join(tags))
    print('ya tiene EPUB, se quita «Sin EPUB»:', b['id'], flush=True)
print('fin', flush=True)
