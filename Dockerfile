FROM debian:trixie-slim

# calibre aporta calibredb y ebook-convert; python3-lxml lo usa el traductor.
# tzdata para que la hora programada sea la local (variable TZ).
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        calibre python3 python3-lxml tzdata ca-certificates coreutils \
 && rm -rf /var/lib/apt/lists/*

# calibre funciona sin pantalla
ENV QT_QPA_PLATFORM=offscreen \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    TRADUCTOR_LIBRARY=/biblioteca \
    TRADUCTOR_APP_DB=/calibre-web/app.db \
    TRADUCTOR_WORK=/datos \
    TRADUCTOR_HORA=22:00 \
    TRADUCTOR_DURACION_MAX=5h30m \
    TRADUCTOR_CONVERTIR=1

WORKDIR /app
COPY traductor/ /app/
COPY docker/programador.sh /usr/local/bin/programador
RUN chmod 755 /usr/local/bin/programador /app/*.py \
 # la caché tiene que poder escribirla el usuario PUID:PGID con el que se ejecute
 # (los volúmenes nuevos heredan estos permisos)
 && mkdir -p /datos && chmod 1777 /datos

VOLUME ["/datos"]
ENTRYPOINT ["programador"]
# sin argumentos: espera cada día a TRADUCTOR_HORA y traduce.
# con argumentos: los pasa a traducir.py (p. ej. "--book 123 --no-shelf") o
# "ahora" para lanzar una pasada inmediata.
