#!/bin/bash
# Punto de entrada del contenedor.
#   (sin argumentos)  vigila la estantería: hace una pasada en cuanto se añade un libro
#                     y otra cada día a TRADUCTOR_HORA (HH:MM o calibre-web)
#   ahora             hace una pasada inmediata y termina
#   <otros>           se pasan tal cual a traducir.py (p. ej. --book 123 --no-shelf)
set -u

# "5h30m", "90m", "2h", "45s" o un número de segundos -> segundos
a_segundos() {
    local resto="$1" total=0
    if [[ "$resto" =~ ^[0-9]+$ ]]; then echo "$resto"; return 0; fi
    while [[ "$resto" =~ ^([0-9]+)([hms])(.*)$ ]]; do
        case "${BASH_REMATCH[2]}" in
            h) total=$((total + BASH_REMATCH[1] * 3600)) ;;
            m) total=$((total + BASH_REMATCH[1] * 60)) ;;
            s) total=$((total + BASH_REMATCH[1])) ;;
        esac
        resto="${BASH_REMATCH[3]}"
    done
    [ -z "$resto" ] && [ "$total" -gt 0 ] && echo "$total"
}

DURACION=$(a_segundos "${TRADUCTOR_DURACION_MAX:-5h30m}") || DURACION=""
if [ -z "$DURACION" ]; then
    echo "TRADUCTOR_DURACION_MAX no válida: '${TRADUCTOR_DURACION_MAX}' (ejemplos: 5h30m, 90m, 2h)"; exit 2
fi

pasada() {
    # prioridad baja para no molestar a lo demás que corra en el equipo
    if [ "${TRADUCTOR_CONVERTIR:-1}" = "1" ]; then
        # EPUB para los libros en español que no lo tienen; si falla, se traduce igual
        nice -n 10 python3 /app/convertir_epub.py || echo "aviso: convertir_epub.py terminó con error"
    fi
    # ventana máxima: si no ha terminado, se corta y sigue en la próxima pasada
    timeout --signal=TERM --kill-after=60 "$DURACION" \
        nice -n 10 python3 /app/traducir.py --estanteria
    local rc=$?
    [ $rc -eq 124 ] && echo "se alcanzó TRADUCTOR_DURACION_MAX: continúa en la próxima pasada"
    return $rc
}

if [ $# -gt 0 ]; then
    if [ "$1" = "ahora" ]; then
        pasada
        exit $?
    fi
    exec python3 /app/traducir.py "$@"
fi

# vigilar.py lanza «programador ahora» (una pasada) cuando toca; valida TRADUCTOR_HORA
exec python3 /app/vigilar.py --ejecutar "programador ahora"
