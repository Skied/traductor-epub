"""Corrección por reglas del género de una narradora en primera persona (español).

Los motores sin contexto (Edge, Google) traducen «I was tired» como «estaba
cansado». En los capítulos narrados por una mujer se corrigen solo los casos
seguros: un verbo inequívocamente de primera persona del singular («estoy»,
«soy», «me siento», «me quedé», «yo estaba»...), hasta dos adverbios y un
adjetivo o participio masculino singular:

    estoy cansado          -> estoy cansada
    me sentí tan estúpido  -> me sentí tan estúpida
    soy trabajador         -> soy trabajadora

No se toca:
  - lo que va entre comillas (en esos capítulos también hablan otros personajes),
    salvo que la acotación sea de la narradora («...", dije», «—susurré»);
  - formas ambiguas sin «yo» («estaba» puede ser «él estaba»);
  - palabras invariables o que no son adjetivos («mejor», «bajo», «medio»...);
  - sustantivos con artículo («soy el mejor»).
Se prefiere dejar algún caso sin corregir antes que introducir errores.
"""
import re

VERBOS = [
    'estoy', 'estuve', 'soy', 'fui', 'sigo', 'seguí', 'parezco', 'quedé', 'acabé', 'terminé',
    'me siento', 'me sentí', 'me sentía', 'me encuentro', 'me encontraba', 'me encontré',
    'me quedo', 'me quedé', 'me quedaba', 'me pongo', 'me puse', 'me ponía', 'me vuelvo',
    'me volví', 'me veo', 'me vi', 'me veía', 'me mantuve', 'me mantengo', 'me notaba',
    'me noté', 'me desperté', 'me levanté', 'me acosté', 'me dormí',
    'yo estaba', 'yo era', 'yo parecía', 'yo seguía', 'yo también estaba', 'yo también era',
]
ADVERBIOS = ['muy', 'tan', 'demasiado', 'bastante', 'algo', 'un poco', 'realmente', 'ya',
             'todavía', 'aún', 'más', 'menos', 'casi', 'súper', 'super', 'completamente',
             'totalmente', 'absolutamente', 'increíblemente', 'tremendamente', 'profundamente',
             'terriblemente', 'extrañamente', 'perfectamente', 'bien', 'medio', 'otra vez']
# terminadas en -o que no son adjetivos o no cambian
NO_CAMBIAN = {'yo', 'no', 'como', 'pero', 'poco', 'mucho', 'algo', 'todo', 'medio', 'demasiado',
              'tanto', 'cuanto', 'bajo', 'dentro', 'fuera', 'encima', 'debajo', 'cerca', 'lejos',
              'luego', 'pronto', 'esto', 'eso', 'aquello', 'tipo', 'modo', 'caso', 'rato', 'punto',
              'claro', 'primero', 'cero', 'cuatro', 'cinco', 'ocho', 'mismo', 'adentro', 'afuera',
              'arriba', 'abajo', 'despacio', 'rápido', 'temprano', 'seguido', 'contigo', 'conmigo',
              'consigo', 'nada', 'nunca', 'siempre', 'justo', 'directo',
              # sustantivos que no cambian con el género
              'testigo', 'miembro', 'modelo', 'piloto', 'soldado', 'genio', 'objeto', 'ejemplo',
              'texto', 'centro', 'regalo', 'blanco', 'parto', 'caso', 'acto', 'efecto'}
# terminadas en -or que no tienen femenino en -ora
OR_INVARIABLES = {'mejor', 'peor', 'mayor', 'menor', 'superior', 'inferior', 'interior',
                  'exterior', 'anterior', 'posterior', 'ulterior', 'actor', 'emperador', 'color',
                  'amor', 'honor', 'error', 'favor', 'temor', 'calor', 'dolor', 'olor', 'valor',
                  'terror', 'horror', 'humor', 'sabor', 'rumor', 'tumor', 'motor', 'labor'}

# valen también para «él/ella»: solo se usan si el original deja claro que es la narradora
AMBIGUOS = ['estaba', 'era', 'parecía', 'seguía']

_ADV = r'(?:(?:%s)\s+){0,2}' % '|'.join(re.escape(a) for a in sorted(ADVERBIOS, key=len, reverse=True))


def _patron(verbos):
    v = '|'.join(re.escape(x).replace(r'\ ', r'\s+') for x in sorted(verbos, key=len, reverse=True))
    return re.compile(r'(?<![\wáéíóúñü])(%s)(\s+)(%s)([a-záéíóúñü]+)(?![\wáéíóúñü])' % (v, _ADV),
                      re.IGNORECASE)


RE_CASO = _patron(VERBOS)
RE_CASO_AMPLIO = _patron(VERBOS + AMBIGUOS)
# en el original: «I was/felt...» y ningún otro sujeto con esos verbos
_COPULATIVOS = r"(?:was|felt|seemed|looked|kept|remained|grew|became|had been|'d been)"
RE_YO_ERA = re.compile(r"\bI\s+(?:\w+ly\s+)?%s\b|\bI'd been\b" % _COPULATIVOS)
RE_OTRO_ERA = re.compile(r"\b(?!I\b)[A-Za-z]+\s+%s\b" % _COPULATIVOS)
# sujeto explícito justo antes del verbo en español: «él estaba», «Kaiden estaba», «todo era»
SUJETOS = {'él', 'ella', 'usted', 'esto', 'eso', 'aquello', 'todo', 'nada', 'nadie', 'alguien',
           'algo', 'quien', 'que', 'cual', 'lo', 'la', 'le', 'se', 'ello', 'nosotros', 'tú', 'vos'}
# acotación de la narradora tras un diálogo: «dije», «le pregunté», «susurré», «digo»...
RE_ACOTACION_PROPIA = re.compile(
    r'^[\s,.:;]*(?:—\s*)?(?:le\s+|les\s+|me\s+|se\s+lo\s+|se\s+la\s+)?'
    r'(?:[a-záéíóúñ]+(?:é|í)|dije|hice|puse|traje|quise|supe|pude|vine|tuve|anduve|'
    r'digo|pregunto|susurro|respondo|grito|murmuro|contesto|añado)'
    r'(?![\wáéíóúñü])', re.IGNORECASE)
RE_PRIMERA_EN = re.compile(r"\b(?:I|I'm|I'd|I'll|I've|me|my|myself)\b|\bI’[a-z]+\b")


def femenino(palabra):
    """Femenino de un adjetivo o participio masculino singular, o None si no hay que cambiarlo."""
    w = palabra.lower()
    if w in NO_CAMBIAN or len(w) < 3:
        return None
    if w.endswith(('ando', 'iendo', 'yendo')):
        return None          # gerundio: «estoy pensando», «me quedé mirando»
    if w.endswith('o'):
        nueva = w[:-1] + 'a'
    elif w.endswith('or') and w not in OR_INVARIABLES:
        nueva = w + 'a'
    elif w.endswith('ón') and len(w) > 3:
        nueva = w[:-2] + 'ona'
    elif w.endswith('és') and w != 'cortés':
        nueva = w[:-2] + 'esa'
    else:
        return None
    return nueva[0].upper() + nueva[1:] if palabra[0].isupper() else nueva


def _tramos_dialogo(texto):
    """[(inicio, fin, es_de_la_narradora)] de lo que va entre comillas."""
    tramos = []
    for m in re.finditer(r'“[^”]*”|«[^»]*»|"[^"]*"', texto):
        propio = bool(RE_ACOTACION_PROPIA.match(texto[m.end():m.end() + 40]))
        tramos.append((m.start(), m.end(), propio))
    # diálogo con raya al principio del fragmento: «—Estoy cansado —dijo él.»
    if texto.lstrip().startswith('—') and not tramos:
        partes = re.split(r'\s—', texto, maxsplit=2)
        propio = len(partes) > 1 and bool(RE_ACOTACION_PROPIA.match(partes[1]))
        tramos.append((0, len(texto), propio))
    return tramos


def corregir(texto, ambiguos=False):
    """(texto corregido, [(antes, después)]) para un fragmento narrado por una mujer.
    Con ambiguos=True también «estaba», «era»... (el original confirma que es la narradora)."""
    tramos = _tramos_dialogo(texto)
    cambios = []

    def cambiar(m):
        if any(a <= m.start() < b and not propio for a, b, propio in tramos):
            return m.group(0)                       # lo dice otro personaje
        if m.group(1).lower() in AMBIGUOS:
            previa = re.findall(r'[\wáéíóúñü]+', texto[max(0, m.start() - 30):m.start()])
            if previa and (previa[-1].lower() in SUJETOS or previa[-1][0].isupper()):
                return m.group(0)                   # «él estaba», «Kaiden estaba»
        palabra = m.group(4)
        nueva = femenino(palabra)
        siguiente = texto[m.end():m.end() + 2]
        if palabra.lower() == 'solo':               # «estoy solo.» sí; «soy solo un...» no
            nueva = 'sola' if re.match(r'^\s*[.,;:!?…”»"]|^$', siguiente) else None
        if not nueva:
            return m.group(0)
        cambios.append((m.group(0), m.group(1) + m.group(2) + m.group(3) + nueva))
        return cambios[-1][1]

    return (RE_CASO_AMPLIO if ambiguos else RE_CASO).sub(cambiar, texto), cambios


def solo_la_narradora(src):
    """True si en el original los verbos copulativos solo los lleva «I» («I was tired»)."""
    limpio = src.replace('’', "'")
    return bool(RE_YO_ERA.search(limpio)) and not RE_OTRO_ERA.search(limpio)


def aplicar(origenes, traducciones):
    """Corrige las traducciones cuyo original está en primera persona. Devuelve
    (traducciones, [(antes, después)])."""
    salida, cambios = [], []
    for src, dst in zip(origenes, traducciones):
        if dst and RE_PRIMERA_EN.search(src):
            dst, c = corregir(dst, ambiguos=solo_la_narradora(src))
            cambios.extend(c)
        salida.append(dst)
    return salida, cambios
