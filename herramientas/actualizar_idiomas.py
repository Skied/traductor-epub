#!/usr/bin/env python3
"""Regenera traductor/idiomas.json con los idiomas que admite cada motor,
leídos de las fuentes oficiales de cada servicio:

  Edge (Microsoft)   https://api.cognitive.microsofttranslator.com/languages
  Google             https://cloud.google.com/translate/docs/languages (tabla NMT)
  DeepL              https://developers.deepl.com/docs/getting-started/supported-languages

Uso:  python3 herramientas/actualizar_idiomas.py
"""
import datetime
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

SALIDA = Path(__file__).resolve().parent.parent / 'traductor' / 'idiomas.json'


def get(url, **cabeceras):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0', **cabeceras})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode('utf-8', 'replace')


def microsoft():
    datos = json.loads(get('https://api.cognitive.microsofttranslator.com/languages'
                           '?api-version=3.0&scope=translation', **{'Accept-Language': 'es'}))
    return {code: info['name'] for code, info in datos['translation'].items()}


def google():
    pagina = get('https://cloud.google.com/translate/docs/languages?hl=en')
    inicio = pagina.find('id="nmt"')
    if inicio < 0:
        raise SystemExit('Google: no encuentro la sección «nmt» en la página')
    tabla = re.search(r'<table.*?</table>', pagina[inicio:], re.S).group(0)
    filas = re.findall(r'<tr>\s*<td>([^<]+)</td>\s*<td>\s*<code[^>]*>([a-zA-Z-]+)</code>', tabla)
    if len(filas) < 100:
        raise SystemExit('Google: solo %d idiomas; ¿ha cambiado la página?' % len(filas))
    return {code: html.unescape(nombre).strip() for nombre, code in filas}


def deepl():
    pagina = get('https://developers.deepl.com/docs/getting-started/supported-languages')
    filas = re.findall(r'\{code:`([A-Za-z-]+)`,name:`([^`]+)`,translation:(true|false),'
                       r'isVariant:(true|false),[^}]*?tagHandling:(true|false)', pagina)
    if len(filas) < 20:
        raise SystemExit('DeepL: solo %d idiomas; ¿ha cambiado la página?' % len(filas))
    origen, destino, nombres = set(), set(), {}
    for code, nombre, traduce, variante, html_ok in filas:
        # el traductor envía HTML (tag_handling=html): solo idiomas que lo admiten
        if traduce != 'true' or html_ok != 'true':
            continue
        destino.add(code)
        if variante != 'true':
            origen.add(code)
        nombres[code] = nombre
    return sorted(origen), sorted(destino), nombres


def main():
    ms, gg = microsoft(), google()
    dl_origen, dl_destino, dl_nombres = deepl()
    nombres = {c.lower(): n for c, n in ms.items()}        # en español (Microsoft)
    nombres_en = {}                                         # en inglés, como respaldo
    for fuente in (dl_nombres, gg):
        for code, nombre in fuente.items():
            nombres_en.setdefault(code.lower(), nombre)
    datos = {
        'generado': datetime.date.today().isoformat(),
        'fuentes': {
            'edge': 'https://api.cognitive.microsofttranslator.com/languages?api-version=3.0',
            'google': 'https://cloud.google.com/translate/docs/languages',
            'deepl': 'https://developers.deepl.com/docs/getting-started/supported-languages',
        },
        'edge': sorted(ms),
        'google': sorted(gg),
        'deepl': {'origen': dl_origen, 'destino': dl_destino},
        'nombres': dict(sorted(nombres.items())),
        'nombres_en': dict(sorted(nombres_en.items())),
    }
    SALIDA.write_text(json.dumps(datos, ensure_ascii=False, indent=1) + '\n', 'utf-8')
    print('%s: Edge %d, Google %d, DeepL %d origen / %d destino, %d nombres en español'
          % (SALIDA.name, len(ms), len(gg), len(dl_origen), len(dl_destino), len(nombres)))


if __name__ == '__main__':
    sys.exit(main())
