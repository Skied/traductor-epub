"""Nombres sustitutos: ayudan a los motores a acertar el género de los personajes.

Los motores adivinan el género por el nombre, y con nombres inventados o que
valen para los dos géneros («Tej was tired») suelen elegir masculino. Antes de
traducir, cada nombre de un personaje con género conocido se cambia por un
nombre claramente femenino o masculino («Laura was tired»); al recibir la
traducción («Laura estaba cansada») se pone de vuelta el nombre real («Tej
estaba cansada»), o la traducción que se haya fijado en la ficha.

Si el motor altera un sustituto, la restauración falla y ese fragmento se
vuelve a traducir sin sustituir: nunca se pierde ni se inventa texto.
Solo se usa con idiomas de destino en alfabeto latino.
"""
import re

import idiomas

# sin tildes en español (el motor no puede escribir «María» en lugar de «Maria») y sin
# nombres que también sean palabras corrientes («Rosa», «Clara», «Alba», «Pilar»)
FEMENINOS = ['Laura', 'Carmen', 'Paula', 'Marta', 'Julia', 'Sara', 'Irene', 'Elisa', 'Nuria',
             'Teresa', 'Silvia', 'Raquel', 'Susana', 'Isabel', 'Beatriz', 'Patricia', 'Cristina',
             'Natalia']
MASCULINOS = ['Carlos', 'Pedro', 'Pablo', 'Diego', 'Jorge', 'Mario', 'Hugo', 'Javier', 'Luis',
              'Manuel', 'Alberto', 'Fernando', 'Antonio', 'Francisco', 'Roberto', 'Sergio',
              'Alfonso', 'Enrique']

LATINOS = {'es', 'ca', 'gl', 'eu', 'pt', 'fr', 'it', 'ro', 'oc', 'an', 'ast', 'en', 'de', 'nl',
           'da', 'sv', 'no', 'nb', 'nn', 'is', 'fi', 'et', 'lv', 'lt', 'pl', 'cs', 'sk', 'sl',
           'hr', 'bs', 'hu', 'sq', 'mt', 'ga', 'cy', 'eo', 'la', 'tr', 'az', 'id', 'ms', 'tl',
           'fil', 'vi', 'sw', 'af', 'lb', 'fy', 'gd', 'br', 'co', 'ht', 'haw', 'mi', 'sm', 'so',
           'uz', 'tk', 'xh', 'zu', 'yo', 'ig', 'ha', 'st', 'sn', 'ny', 'mg', 'ceb', 'jv', 'su'}

TRATAMIENTOS = {'mr', 'mrs', 'ms', 'miss', 'sir', 'lady', 'lord', 'dr', 'king', 'queen', 'prince',
                'princess', 'captain', 'uncle', 'aunt', 'mister', 'madame', 'count', 'countess',
                'admiral', 'professor', 'general', 'emperor', 'empress', 'baron', 'baroness',
                'duke', 'duchess', 'cousin', 'ma', 'pa', 'ser', 'chief'}


class Sustituidor:
    def __init__(self, ficha, destino):
        self.idioma_valido = idiomas.base(destino) in LATINOS
        self.activo = self.idioma_valido
        self.fallos = 0           # fragmentos que se tuvieron que traducir sin sustituir
        self.usados = 0           # fragmentos con algún sustituto
        self.forma = {}           # forma en el texto -> (género, nombre final)
        reales = set()
        for p in (ficha or {}).get('personajes', []):
            genero = p.get('genero')
            final = p.get('traduccion') if p.get('traducir') and p.get('traduccion') else None
            if genero not in ('masculino', 'femenino') and not final:
                continue
            for forma in [p['nombre']] + list(p.get('alias') or []):
                # «Lord Ivan» no: se sustituye «Ivan» y el tratamiento se traduce normalmente
                if not forma or forma.split()[0].lower().rstrip('.') in TRATAMIENTOS:
                    continue
                reales.add(forma.lower())
                self.forma.setdefault(forma, (genero, final or forma))
        # los sustitutos no pueden coincidir con ningún personaje del libro
        self.femeninos = [n for n in FEMENINOS if n.lower() not in reales]
        self.masculinos = [n for n in MASCULINOS if n.lower() not in reales]
        formas = sorted(self.forma, key=len, reverse=True)
        self.patron = re.compile(r"(?<![\w'])(%s)(?![\w])" % '|'.join(map(re.escape, formas))) \
            if formas else None
        if not self.patron:
            self.activo = False

    def preparar(self, texto):
        """(texto con sustitutos, [(sustituto, nombre final), ...])"""
        if not self.activo or not self.patron:
            return texto, []
        bajo = texto.lower()
        libres = {'femenino': [n for n in self.femeninos if n.lower() not in bajo],
                  'masculino': [n for n in self.masculinos if n.lower() not in bajo]}
        asignados = {}
        mapa = []

        def cambiar(m):
            forma = m.group(1)
            genero, final = self.forma[forma]
            if genero not in libres:
                return final                      # sin género pero con traducción fijada
            if forma not in asignados:
                if not libres[genero]:
                    return forma                  # sin sustitutos libres: se deja tal cual
                asignados[forma] = libres[genero].pop(0)
                mapa.append((asignados[forma], final))
            return asignados[forma]

        nuevo = self.patron.sub(cambiar, texto)
        if mapa:
            self.usados += 1
        return nuevo, mapa

    @staticmethod
    def restaurar(traducido, mapa):
        """Pone los nombres reales; None si el motor ha alterado algún sustituto."""
        for sustituto, final in mapa:
            patron = re.compile(r'(?<!\w)%s(?!\w)' % re.escape(sustituto))
            if not patron.search(traducido):
                return None
            traducido = patron.sub(lambda m: final, traducido)
        return traducido


def traducir(tr, textos, sustituidor):
    """tr.translate() con nombres sustitutos; vuelve a traducir sin ellos lo que falle."""
    if not sustituidor or not sustituidor.activo:
        return tr.translate(textos)
    preparados = [sustituidor.preparar(t) for t in textos]
    salidas = tr.translate([p[0] for p in preparados])
    finales, fallidos = [], []
    for i, ((_, mapa), salida) in enumerate(zip(preparados, salidas)):
        restaurado = Sustituidor.restaurar(salida, mapa) if mapa else salida
        if restaurado is None:
            fallidos.append(i)
        finales.append(restaurado)
    if fallidos:
        sustituidor.fallos += len(fallidos)
        for i, t in zip(fallidos, tr.translate([textos[i] for i in fallidos])):
            finales[i] = t
    return finales
