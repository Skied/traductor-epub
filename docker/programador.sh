#!/bin/bash
# Punto de entrada del contenedor.
#   (sin argumentos)  espera cada día a TRADUCTOR_HORA y hace una pasada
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

hora="${TRADUCTOR_HORA:-22:00}"
if ! date -d "$hora" >/dev/null 2>&1; then
    echo "TRADUCTOR_HORA no válida: '$hora' (formato HH:MM)"; exit 2
fi
echo "traductor listo: pasada diaria a las $hora (${TZ:-UTC})"
while true; do
    ahora=$(date +%s)
    objetivo=$(date -d "$hora" +%s)
    [ "$objetivo" -le "$ahora" ] && objetivo=$(date -d "tomorrow $hora" +%s)
    echo "próxima pasada: $(date -d "@$objetivo" '+%Y-%m-%d %H:%M')"
    sleep $((objetivo - ahora))
    echo "=== pasada $(date '+%Y-%m-%d %H:%M') ==="
    pasada
    echo "=== fin de la pasada (código $?) ==="
done
