"""Conversión a EPUB de los formatos que no lo son, con lo que haya instalado.

Herramientas, por orden de preferencia (modo «auto»):
  calibre   ebook-convert: todos los formatos (incluido PDF)
  pandoc    DOCX, ODT, FB2, RTF, HTML, Markdown y TXT
  mobi      librería de Python «mobi»: AZW3/AZW (Kindle moderno) y MOBI antiguo
            (el MOBI antiguo sale como HTML y necesita además pandoc para pasar a EPUB)

Solo trabaja en la carpeta temporal que se le indique: no toca el original ni
ninguna biblioteca de Calibre.
"""
import os
import shutil
import subprocess
from pathlib import Path

PANDOC = {  # extensión -> formato de entrada de pandoc
    '.docx': 'docx', '.odt': 'odt', '.fb2': 'fb2', '.rtf': 'rtf',
    '.html': 'html', '.htm': 'html', '.xhtml': 'html',
    '.md': 'markdown', '.markdown': 'markdown', '.txt': 'markdown',
}
KINDLE = {'.azw3', '.azw', '.mobi', '.kf8', '.prc'}
CONVERSORES = ('auto', 'calibre', 'pandoc', 'mobi')


class ConversionError(Exception):
    pass


def disponibles():
    """Qué herramientas hay instaladas."""
    try:
        import mobi  # noqa: F401
        hay_mobi = True
    except ImportError:
        hay_mobi = False
    return {'calibre': bool(shutil.which('ebook-convert')),
            'pandoc': bool(shutil.which('pandoc')),
            'mobi': hay_mobi}


def _calibre(src, out):
    r = subprocess.run(['ebook-convert', str(src), str(out)], capture_output=True, text=True)
    if r.returncode or not out.exists():
        raise ConversionError('Calibre no pudo convertirlo: %s' % (r.stderr or r.stdout).strip()[-300:])


def _pandoc(src, out, formato, tmp):
    # título e idioma por defecto (los del propio documento tienen prioridad)
    meta = Path(tmp) / 'metadatos.yaml'
    titulo = src.stem.replace('"', "'")
    meta.write_text('title: "%s"\nlang: en\n' % titulo, 'utf-8')
    cmd = ['pandoc', str(src), '-f', formato, '-t', 'epub', '-o', str(out),
           '--metadata-file', str(meta)]
    if formato == 'html':
        cmd.insert(1, '--resource-path=%s' % src.parent)   # imágenes junto al HTML
    # sin la «página de título» que pandoc añade por su cuenta; las versiones
    # antiguas no conocen la opción y se repite sin ella
    r = subprocess.run(cmd + ['--epub-title-page=false'], capture_output=True, text=True)
    if r.returncode and 'epub-title-page' in (r.stderr or ''):
        r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode or not out.exists():
        msg = (r.stderr or r.stdout).strip()[-300:]
        if formato == 'rtf' and 'Unknown input format' in msg:
            msg = 'tu versión de pandoc no lee RTF (hace falta pandoc 3.1 o posterior)'
        raise ConversionError('pandoc no pudo convertirlo: %s' % msg)


def _mobi(src, out, tmp, hay_pandoc):
    import mobi
    try:
        carpeta, extraido = mobi.extract(str(src))
    except Exception as e:  # DRM, archivo dañado...
        raise ConversionError('no se pudo abrir el libro Kindle (¿tiene DRM?): %s' % e)
    try:
        extraido = Path(extraido)
        if extraido.suffix.lower() == '.epub':
            shutil.copyfile(extraido, out)
            return
        # MOBI antiguo: «mobi» lo deja en HTML; pandoc lo pasa a EPUB
        if not hay_pandoc:
            raise ConversionError('es un MOBI antiguo: para pasarlo a EPUB hace falta además '
                                  'pandoc (o Calibre)')
        _pandoc(extraido, out, 'html', tmp)
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)


def a_epub(src, tmp, conversor='auto', log=print):
    """Convierte src a EPUB dentro de la carpeta tmp y devuelve la ruta del EPUB."""
    src = Path(src)
    ext = src.suffix.lower()
    out = Path(tmp) / 'origen.epub'
    hay = disponibles()
    if conversor not in CONVERSORES:
        raise ConversionError('conversor desconocido «%s» (válidos: %s)' % (conversor, ', '.join(CONVERSORES)))

    if conversor == 'auto':
        if hay['calibre']:
            orden = ['calibre']
        elif ext in KINDLE:
            orden = ['mobi']
        elif ext in PANDOC:
            orden = ['pandoc']
        else:
            orden = []
    else:
        orden = [conversor]

    if not orden:
        if ext == '.pdf':
            raise ConversionError('los PDF solo se pueden convertir con Calibre (y el resultado suele '
                                  'ser regular): instálalo desde https://calibre-ebook.com/')
        raise ConversionError('no sé convertir «%s» sin Calibre (instálalo desde '
                              'https://calibre-ebook.com/)' % ext)

    herramienta = orden[0]
    if not hay[herramienta]:
        como = {'calibre': 'instala Calibre: https://calibre-ebook.com/',
                'pandoc': 'instala pandoc: https://pandoc.org/installing.html',
                'mobi': 'instala la librería: pip install mobi'}[herramienta]
        raise ConversionError('para convertir «%s» hace falta %s (%s)' % (ext, herramienta, como))
    if herramienta == 'pandoc' and ext not in PANDOC:
        raise ConversionError('pandoc no convierte «%s» (sí: %s)' % (ext, ', '.join(sorted(PANDOC))))
    if herramienta == 'mobi' and ext not in KINDLE:
        raise ConversionError('«mobi» solo convierte libros Kindle (%s)' % ', '.join(sorted(KINDLE)))

    log('  convirtiendo %s a EPUB con %s' % (ext, herramienta))
    if herramienta == 'calibre':
        _calibre(src, out)
    elif herramienta == 'pandoc':
        _pandoc(src, out, PANDOC[ext], tmp)
    else:
        _mobi(src, out, tmp, hay['pandoc'])
    return str(out)
