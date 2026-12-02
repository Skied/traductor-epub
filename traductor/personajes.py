"""Detección de personajes de un libro en inglés, sin servicios externos.

Heurísticas (gratuitas, en local):
  - Nombres: palabras con mayúscula que aparecen a mitad de frase y se repiten.
    Se descartan palabras comunes, días, meses... y los lugares (los que suelen
    ir detrás de «in», «at», «from»...). «Elena Vance» y «Elena» se agrupan.
  - Género: tratamientos (Mr, Mrs, Lady, King...) y pronombres que siguen al
    nombre en la misma frase («Elena ... she», «Marcus ... his»), o que abren la
    frase siguiente. Los pronombres de objeto (him/her) no cuentan: suelen
    referirse a otra persona.
  - Narrador: primera persona si abunda «I» fuera de los diálogos. Su género no se
    puede deducir de forma fiable: queda «desconocido» para que lo indiques tú.

El resultado es orientativo: se guarda en la base de datos de fichas y se puede
corregir a mano; lo corregido nunca se sobrescribe al volver a analizar.
"""
import re
import zipfile
from collections import Counter, defaultdict

from lxml import etree

MASC, FEM, DESC = 'masculino', 'femenino', 'desconocido'

TRATAMIENTOS = {
    'mr': MASC, 'mister': MASC, 'sir': MASC, 'lord': MASC, 'king': MASC, 'prince': MASC,
    'duke': MASC, 'count': MASC, 'baron': MASC, 'master': MASC, 'uncle': MASC,
    'monsieur': MASC, 'herr': MASC, 'señor': MASC, 'don': MASC, 'brother': MASC,
    'mrs': FEM, 'ms': FEM, 'miss': FEM, 'lady': FEM, 'queen': FEM, 'princess': FEM,
    'duchess': FEM, 'countess': FEM, 'baroness': FEM, 'mistress': FEM, 'madam': FEM,
    'madame': FEM, 'aunt': FEM, 'dame': FEM, 'señora': FEM, 'señorita': FEM, 'frau': FEM,
    'sister': FEM, 'emperor': MASC, 'empress': FEM, 'viceroy': MASC, 'vicereine': FEM,
    'pa': MASC, 'ma': FEM, 'mademoiselle': FEM, 'signora': FEM, 'signor': MASC,
    'baronne': FEM, 'marquis': MASC, 'marquess': MASC, 'marchioness': FEM, 'earl': MASC,
    'tsar': MASC, 'czar': MASC, 'tsarina': FEM, 'sultan': MASC, 'sultana': FEM,
    'mistress': FEM, 'grandmother': FEM, 'grandfather': MASC,
    # sin género, pero acompañan a nombres
    'admiral': None, 'ambassador': None, 'chief': None, 'auditor': None, 'regent': None,
    'minister': None, 'president': None, 'senator': None, 'judge': None, 'cousin': None,
    'armsman': None, 'ser': None, 'ensign': None, 'commodore': None, 'governor': None,
    'dr': None, 'doctor': None, 'captain': None, 'professor': None, 'detective': None,
    'officer': None, 'agent': None, 'general': None, 'colonel': None, 'major': None,
    'lieutenant': None, 'sergeant': None, 'commander': None, 'saint': None, 'st': None,
}
# palabras de parentesco que se usan como nombre propio («Mom said...»)
PARENTESCO = {'mom': FEM, 'mum': FEM, 'mother': FEM, 'mama': FEM, 'mommy': FEM, 'grandma': FEM,
              'granny': FEM, 'grandmother': FEM, 'grandmama': FEM, 'nana': FEM, 'mamma': FEM,
              'dad': MASC, 'father': MASC, 'papa': MASC, 'daddy': MASC, 'dada': MASC,
              'grandpa': MASC, 'grandfather': MASC, 'grandpapa': MASC}

COMUNES = set("""
i i'm i'd i'll i've me my mine myself you your yours yourself he him his himself she her hers herself
it its itself we us our ours ourselves they them their theirs themselves
the a an this that these those there here then than and but or nor so yet for if as at in on of to
from with without into onto upon over under about above below after before during since until while
when where why how what which who whom whose whatever whenever wherever however
yes no not oh ah hey hi hello goodbye bye well okay ok please thanks thank sorry
is was are were be been being am do did does done don't didn't doesn't have has had having
can could will would shall should may might must let let's
just still even maybe perhaps now never always often sometimes once again also too very
one two three four five six seven eight nine ten first second third last next other another
all some any each every both either neither none nothing something anything everything
someone anyone everyone nobody somebody anybody everybody
chapter part book prologue epilogue contents acknowledgments acknowledgements
monday tuesday wednesday thursday friday saturday sunday
january february march april may june july august september october november december
christmas easter god lord english french german spanish american british
mr mrs ms miss dr sir lady
""".split())

PREP_LUGAR = {'in', 'at', 'from', 'into', 'near', 'across', 'through', 'toward', 'towards',
              'inside', 'outside', 'around', 'to', 'on', 'leave', 'left', 'visit', 'visited'}

# solo pronombres de sujeto y reflexivos: «his» y «her» suelen referirse a otra persona
# («Cordelia took his hand»), y contar uno sin el otro sesgaría hacia un género
PRON_M = {'he': 1.0, 'himself': 1.5}
PRON_F = {'she': 1.0, 'herself': 1.5}
SUJETO = {'he': MASC, 'she': FEM}

PALABRA = r"[A-ZÀ-Þ][a-zà-ÿ]+(?:['’][A-Za-zà-ÿ]+)?(?:-[A-ZÀ-Þ]?[a-zà-ÿ]+)?"
RE_NOMBRE = re.compile(r"\b(%s(?:\s+%s){0,2})\b" % (PALABRA, PALABRA))
RE_FRASES = re.compile(r'(?<=[.!?…])["”’»)\]]*\s+')
RE_TOKEN = re.compile(r"[A-Za-zÀ-ÿ']+")
RE_DIALOGO = re.compile(r'["“][^"”]*["”]|‘[^’]*’(?=\W|$)|«[^»]*»')

BLOQUES = {'p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'blockquote', 'td', 'dd'}


# ------------------------------------------------------------ lectura del EPUB

def _local(tag):
    return tag.rsplit('}', 1)[-1].lower() if isinstance(tag, str) else ''


def parrafos_epub(ruta):
    """Párrafos de texto del libro, en orden de lectura."""
    z = zipfile.ZipFile(ruta)
    cont = etree.fromstring(z.read('META-INF/container.xml'))
    opf_path = cont.find('.//{*}rootfile').get('full-path')
    base = opf_path.rsplit('/', 1)[0] + '/' if '/' in opf_path else ''
    opf = etree.fromstring(z.read(opf_path))
    items = {it.get('id'): it.get('href') for it in opf.iter('{*}item')}
    orden = [items[r.get('idref')] for r in opf.iter('{*}itemref') if r.get('idref') in items]
    parser = etree.XMLParser(recover=True, resolve_entities=False, huge_tree=True)
    nombres = set(z.namelist())
    for href in orden:
        ruta_doc = base + href.split('#')[0]
        if ruta_doc not in nombres:
            continue
        raiz = etree.fromstring(z.read(ruta_doc), parser)
        if raiz is None:
            continue
        for el in raiz.iter():
            if _local(el.tag) in BLOQUES and not any(_local(h.tag) in BLOQUES for h in el):
                texto = ' '.join(''.join(el.itertext()).split())
                if texto:
                    yield texto


def metadatos_epub(ruta):
    """(título, serie, número en la serie) leídos del OPF, si los tiene."""
    z = zipfile.ZipFile(ruta)
    cont = etree.fromstring(z.read('META-INF/container.xml'))
    opf = etree.fromstring(z.read(cont.find('.//{*}rootfile').get('full-path')))
    titulo = next((t.text for t in opf.iter('{http://purl.org/dc/elements/1.1/}title') if t.text), '')
    metas = {m.get('name'): m.get('content') for m in opf.iter('{*}meta') if m.get('name')}
    serie = metas.get('calibre:series') or ''
    indice = metas.get('calibre:series_index') or ''
    if not serie:
        for m in opf.iter('{*}meta'):
            if m.get('property') == 'belongs-to-collection' and m.text:
                serie = m.text.strip()
    return titulo.strip(), serie.strip(), indice


# ----------------------------------------------------------------- análisis

RE_ABREVIATURA = re.compile(r'\b(Mr|Mrs|Ms|Mx|Dr|St|Jr|Sr|Prof|Capt|Lt|Col|Gen|Sgt)\.')


def _frases(parrafo):
    # «Mr. Darcy» no es fin de frase
    return [f for f in RE_FRASES.split(RE_ABREVIATURA.sub(r'\1', parrafo)) if f.strip()]


def _inicio_frase(frase, pos):
    """True si la palabra en «pos» abre la frase o un diálogo (tras comillas, raya o dos puntos)."""
    antes = frase[:pos].rstrip()
    return not antes or antes[-1] in '"“‘«—–:(' or not re.search(r'[A-Za-zÀ-ÿ0-9]', antes)


def _separar_tratamiento(nombre):
    partes = nombre.split()
    if len(partes) > 1 and partes[0].lower().rstrip('.') in TRATAMIENTOS:
        return partes[0].lower().rstrip('.'), ' '.join(partes[1:])
    return None, nombre


def analizar(parrafos, minimo=3):
    """Devuelve {'narrador': {...}, 'personajes': [...], 'lugares': [...]}"""
    menciones = Counter()          # nombre -> veces
    a_mitad = Counter()            # veces a mitad de frase (prueba de nombre propio)
    lugar = Counter()              # veces tras preposición de lugar
    genero = defaultdict(lambda: [0.0, 0.0])   # nombre -> [masc, fem]
    tratamientos = defaultdict(Counter)
    minusculas = Counter()         # palabra -> veces escrita en minúscula (palabra común)
    yo_narracion = terceras = palabras = 0

    for parrafo in parrafos:
        parrafo = parrafo.replace('’', "'").replace('‘', "'") if '’' in parrafo else parrafo
        minusculas.update(t for t in RE_TOKEN.findall(parrafo) if t.islower())
        fuera = RE_DIALOGO.sub(' ', parrafo)
        toks = [t.lower() for t in RE_TOKEN.findall(fuera)]
        palabras += len(toks)
        yo_narracion += sum(1 for t in toks if t in ('i', "i'm", "i'd", "i'll", "i've"))
        terceras += sum(1 for t in toks if t in ('he', 'she'))
        frases = _frases(parrafo)
        for i, frase in enumerate(frases):
            encontrados = []
            for m in RE_NOMBRE.finditer(frase):
                trat, nombre = _separar_tratamiento(m.group(1))
                # posesivo y contracciones: «Ivan's» -> «Ivan», «It's» -> «It»
                nombre = re.sub(r"'s$", '', nombre)
                # recorta palabras comunes del principio («Then Elena» -> «Elena»)
                partes = nombre.split()
                while partes and partes[0].lower() in COMUNES:
                    partes.pop(0)
                if not partes:
                    continue
                nombre = ' '.join(partes)
                if nombre.lower() in COMUNES and nombre.lower() not in PARENTESCO:
                    continue
                inicio = _inicio_frase(frase, m.start()) and trat is None and len(partes) == len(m.group(1).split())
                menciones[nombre] += 1
                if not inicio:
                    a_mitad[nombre] += 1
                if trat:
                    tratamientos[nombre][trat] += 1
                antes = RE_TOKEN.findall(frase[:m.start()])
                tras_prep = bool(antes) and antes[-1].lower() in PREP_LUGAR
                if tras_prep:
                    lugar[nombre] += 1
                encontrados.append((m.end(), nombre, tras_prep))
            # pronombres tras cada nombre, hasta el siguiente nombre de la frase
            for j, (fin, nombre, tras_prep) in enumerate(encontrados):
                if tras_prep:
                    continue      # «On Barrayar, she...»: el pronombre no es del lugar
                hasta = encontrados[j + 1][0] if j + 1 < len(encontrados) else len(frase)
                tramo = RE_DIALOGO.sub(' ', frase[fin:hasta])
                for t in RE_TOKEN.findall(tramo):
                    t = t.lower()
                    if t in PRON_M:
                        genero[nombre][0] += PRON_M[t]
                        break
                    if t in PRON_F:
                        genero[nombre][1] += PRON_F[t]
                        break
            # «Elena entró. She sat down.» -> la frase siguiente empieza por pronombre
            if len({n for _, n, _ in encontrados}) == 1 and not encontrados[0][2] and i + 1 < len(frases):
                sig = RE_TOKEN.findall(RE_DIALOGO.sub(' ', frases[i + 1]))
                if sig and sig[0].lower() in SUJETO:
                    idx = 0 if SUJETO[sig[0].lower()] == MASC else 1
                    genero[encontrados[0][1]][idx] += 1.0

    def comun(n):
        # una palabra que en el libro aparece en minúscula tanto como con mayúscula a mitad
        # de frase es una palabra corriente («Good», «Though»), no un nombre
        primera = n.split()[0]
        return minusculas[primera.lower()] >= max(2, a_mitad[n])

    def limpiar(n):
        # quita palabras corrientes delante: «Though Ivan» -> «Ivan», «Said Simon» -> «Simon»
        partes = n.split()
        while len(partes) > 1 and minusculas[partes[0].lower()] >= 2:
            partes.pop(0)
        return ' '.join(partes)

    # junta las menciones de «Though Ivan» con las de «Ivan»
    for n in list(menciones):
        limpio = limpiar(n)
        if limpio != n:
            for cont in (menciones, a_mitad, lugar):
                cont[limpio] += cont.pop(n, 0)
            genero[limpio][0] += genero[n][0]
            genero[limpio][1] += genero[n][1]
            tratamientos[limpio].update(tratamientos.pop(n, {}))

    # palabras que encabezan muchos nombres compuestos («Imperial Service», «Imperial Court»)
    encabeza = defaultdict(set)
    for n in menciones:
        partes = n.split()
        if len(partes) > 1:
            encabeza[partes[0]].add(n)

    def pronombres(n):
        return sum(genero[n]) / menciones[n] if menciones[n] else 0.0

    candidatos = [n for n, c in menciones.items()
                  if c >= minimo and (n.lower() in PARENTESCO or (a_mitad[n] >= 1 and not comun(n)))]
    # lugares y otros nombres: casi nunca llevan «he»/«she» detrás, y además van tras
    # preposiciones de lugar («on Barrayar») o encabezan muchos compuestos («Imperial ...»)
    otros = sorted(n for n in candidatos
                   if n not in tratamientos and n.lower() not in PARENTESCO
                   and pronombres(n) < 0.08
                   and (lugar[n] / menciones[n] >= 0.2 or len(encabeza[n]) >= 4))
    lugares = otros
    personas = [n for n in candidatos if n not in otros]

    # agrupa «Elena Vance» con «Elena» y «Vance». Los nombres compuestos se unen a un
    # personaje aunque salgan pocas veces (el nombre completo suele aparecer una sola vez)
    sueltos = {n for n in personas if len(n.split()) == 1}
    grupos = {n: {n} for n in sueltos}
    for n in sorted((x for x in menciones if len(x.split()) > 1 and x not in lugares),
                    key=lambda x: -menciones[x]):
        partes = n.split()
        # se une al nombre de pila («Ivan Xav», «Alys Vorpatril»); si no, al apellido
        destino = partes[0] if partes[0] in sueltos else partes[-1] if partes[-1] in sueltos else None
        if destino:
            grupos[destino].add(n)
        elif n in personas:
            grupos[n] = {n}
    resultado = []
    for principal, miembros in grupos.items():
        total = sum(menciones[m] for m in miembros)
        m_ = sum(genero[m][0] for m in miembros)
        f_ = sum(genero[m][1] for m in miembros)
        trats = Counter()
        for m in miembros:
            trats.update(tratamientos[m])
        generos_trat = {TRATAMIENTOS.get(t) for t in trats} - {None}
        familia = len(generos_trat) > 1      # «Lord» y «Lady Vorpatril»: apellido de varios
        if not familia:
            for t, c in trats.items():
                g = TRATAMIENTOS.get(t)
                if g == MASC:
                    m_ += 3 * c
                elif g == FEM:
                    f_ += 3 * c
        clave = principal.lower()
        # parentesco o tratamiento usado como nombre («Mom», «the Vicereine»)
        fijo = PARENTESCO.get(clave) or TRATAMIENTOS.get(clave)
        if fijo == MASC:
            m_ += 10
        elif fijo == FEM:
            f_ += 10
        evidencia = m_ + f_
        puntos = (m_ - f_) / evidencia if evidencia else 0.0
        if familia:
            gen = DESC
        elif evidencia >= 2 and puntos >= 0.3:
            gen = MASC
        elif evidencia >= 2 and puntos <= -0.3:
            gen = FEM
        else:
            gen = DESC
        confianza = round(min(1.0, evidencia / 8) * abs(puntos), 2) if gen != DESC else 0.0
        # el nombre más usado del grupo como principal (p. ej. «Elena» frente a «Elena Vance»)
        nombre = max(miembros, key=lambda x: (menciones[x], len(x)))
        alias = sorted(m for m in miembros if m != nombre)
        alias += sorted('%s %s' % (t.title(), nombre) for t in trats if t not in ('st',))
        resultado.append({'nombre': nombre, 'alias': alias, 'genero': gen,
                          'confianza': confianza, 'menciones': total})
    resultado.sort(key=lambda p: -p['menciones'])

    primera = palabras and yo_narracion > max(20, 0.5 * terceras)
    narrador = {'persona': 'primera' if primera else 'tercera', 'genero': DESC}
    if primera:
        # el narrador en primera persona aparece mucho (los demás le nombran) pero casi
        # nunca con «he»/«she» detrás: el primero de la lista que cumpla eso es un buen candidato
        for p in resultado[:5]:
            ev = sum(sum(genero[m]) for m in [p['nombre']] + p['alias'] if m in genero)
            if p['menciones'] >= 20 and ev / p['menciones'] < 0.05:
                narrador['posible_nombre'] = p['nombre']
                break
    return {'narrador': narrador, 'personajes': resultado, 'lugares': lugares}


def analizar_epub(ruta, minimo=3):
    return analizar(parrafos_epub(ruta), minimo)
