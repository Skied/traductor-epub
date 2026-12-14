# Traductor de EPUB (por comandos o con Calibre-Web)

*[Read in English](README.md)*

Traduce libros EPUB entre **más de 150 idiomas** (por defecto, del inglés al castellano;
ver [Idiomas](#idiomas)). Se puede usar de dos formas:

- **Por comandos**, para traducir un libro suelto (EPUB, AZW3, MOBI, DOCX…):
  `python3 traductor/traducir.py libro.epub`
  ([guía rápida](#traducir-un-libro-por-comandos-sin-docker)).
- **Con Calibre-Web o [Calibre-Web Automated](#con-calibre-web-automated) (en Docker)**:
  traduce los libros que pongas en la estantería **«Libros pendientes de traducir»** en
  cuanto los añades, y cada día a una hora fija retoma lo que se cortó.

Con Calibre-Web:

- Por defecto usa el traductor gratuito de Microsoft Edge y, si falla, el de Google, sin
  claves. Opcionalmente puede usar **DeepL**, **Google Cloud Translation** o los modelos de
  IA **Claude** y **ChatGPT** (de pago), con los gratuitos como respaldo.
- Añade la traducción a la biblioteca como un libro aparte, **«Título (ES)»** (o «(FR)»,
  «(PT-BR)»… según el idioma de destino), con ese idioma, la etiqueta `Translated` y los
  mismos autores, serie, editorial y etiquetas que el original (la sinopsis, traducida).
  Esos metadatos van también dentro del propio EPUB.
- Al terminar, saca el original de la estantería de pendientes, lo archiva y lo pasa a
  **«Libros traducidos»**.
- Guarda lo traducido en caché: si se corta (fin de la ventana nocturna, error de red),
  la pasada siguiente continúa donde lo dejó.
- Antes de traducir, añade un EPUB a los libros en el idioma de destino que solo tienen
  AZW3, MOBI, RTF… (los que no se pueden convertir reciben la etiqueta «Sin EPUB»).

## Puesta en marcha con Docker

```bash
cp .env.example .env      # y ajusta las rutas, PUID/PGID y la hora
docker compose up -d --build
docker compose logs -f
```

El contenedor necesita acceso de **lectura y escritura** a:

| En el anfitrión (`.env`) | En el contenedor | Para qué |
|---|---|---|
| `BIBLIOTECA` | `/biblioteca` | Biblioteca de Calibre (`metadata.db`) |
| `CALIBRE_WEB_CONFIG` | `/calibre-web` | `app.db` de Calibre-Web (estanterías) |
| volumen `datos` | `/datos` | Caché de traducciones |

`PUID`/`PGID` deben ser los del usuario dueño de esas carpetas (`ls -n` para verlos).

### Con Calibre-Web Automated

Funciona con [Calibre-Web Automated](https://github.com/crocodilestick/Calibre-Web-Automated)
(probado con la versión 4.0.8), que usa la misma biblioteca y las mismas estanterías. Además,
los libros traducidos pueden entrar **por su carpeta de importación** en vez de añadirse
directamente a la biblioteca, para que pasen por su proceso normal (revisión del EPUB,
búsqueda de metadatos, envío automático…).

En `.env`, apunta las rutas a las carpetas de Calibre-Web Automated y añade:

```bash
BIBLIOTECA=/ruta/a/calibre-library          # la que CWA monta en /calibre-library
CALIBRE_WEB_CONFIG=/ruta/a/config           # la que CWA monta en /config (tiene app.db)
COMPOSE_FILE=docker-compose.yml:docker-compose.cwa.yml
CARPETA_IMPORTACION=/ruta/a/cwa-book-ingest # la que CWA monta en /cwa-book-ingest
TRADUCTOR_CONVERTIR=0                       # CWA ya convierte a EPUB al importar
```

Cómo funciona:

- El EPUB traducido lleva dentro título, autores, etiquetas (con `Translated`), serie,
  editorial, sinopsis traducida e idioma, que CWA lee al importarlo.
- Se deja en la carpeta **de golpe** (se escribe con otro nombre y se renombra), así que CWA
  nunca ve un archivo a medias.
- Espera a que aparezca en la biblioteca (`TRADUCTOR_ESPERA_IMPORTACION`, 600 s por defecto)
  antes de mover el original a «Libros traducidos». Si tarda más, el libro se queda en
  pendientes y en la pasada siguiente se comprueba de nuevo, **sin traducirlo ni enviarlo
  otra vez**.
- Lleva un identificador `traductor:<idioma>-<id del original>` (p. ej. `es-42`) para
  reconocerlo aunque CWA le cambie el título al buscar metadatos, así que nunca se duplica.
- CWA guarda una copia de todo lo que importa en `config/processed_books`.

## Idiomas

`TRADUCTOR_ORIGEN` y `TRADUCTOR_DESTINO` (o `--de` y `--a` por comandos) eligen los idiomas.
Admite los mismos que ofrecen los motores en el plugin Ebook Translator de Calibre:
**156 en Edge, 194 en Google y 125 en DeepL**.

```bash
python3 traductor/traducir.py --idiomas              # lista completa y qué motor admite cada uno
python3 traductor/traducir.py libro.epub --a fr      # inglés -> francés
python3 traductor/traducir.py libro.epub --a pt-BR   # portugués de Brasil (pt-PT: de Portugal)
python3 traductor/traducir.py livre.epub --de auto   # detectar el idioma original
```

- Los códigos se escriben como en Google o BCP 47: `es`, `ca`, `eu`, `gl`, `fr`, `de`, `it`,
  `pt-BR`, `pt-PT`, `zh-CN` (chino simplificado), `zh-TW` (tradicional), `ja`, `ar`, `he`…
  Cada motor recibe el código en su propio formato (Edge `zh-Hans`, Google `iw` para el
  hebreo, DeepL `PT-BR`…).
- Si un motor de la lista no admite el idioma, se omite con un aviso y se usa el siguiente.
- `auto` (solo como origen) deja que el motor detecte el idioma del libro.
- El título lleva el código de destino (« (FR)», « (PT-BR)»…); `TRADUCTOR_SUFIJO` lo cambia.
- Para árabe, hebreo, persa, urdu… el EPUB se marca como escrito de derecha a izquierda.
- Un mismo libro se puede traducir a varios idiomas: cada traducción tiene su propia caché.
- La lista de idiomas (`traductor/idiomas.json`) se genera desde las fuentes oficiales de
  Microsoft, Google y DeepL con `python3 herramientas/actualizar_idiomas.py`.

## Motores de traducción

La lista de motores se forma en dos partes:

1. **`TRADUCTOR_MOTORES`**: los principales, en orden (pueden ser de pago o gratuitos).
2. **`TRADUCTOR_RESPALDO`**: los gratuitos que se añaden detrás, en el orden que pongas
   (`edge,google` o `google,edge`), para cuando los principales fallan o se quedan sin cuota.
   Con **`TRADUCTOR_USAR_RESPALDO=0`** no se usan: si se acaba la cuota, la traducción se para
   y sigue en la próxima pasada (útil si solo quieres la calidad de DeepL).

Si un motor falla varias veces, rechaza la clave o se queda sin cuota, el resto de la pasada
sigue con el siguiente; en la pasada siguiente se vuelve a empezar por el primero.

| Motor | Tipo | Necesita |
|---|---|---|
| `deepl` | De pago (o plan gratuito de 500 000 caracteres/mes) | `DEEPL_API_KEY` |
| `google-cloud` | De pago | `GOOGLE_API_KEY` con *Cloud Translation API* activada |
| `claude` | De pago, modelo de IA ([ver abajo](#motores-de-ia-claude-y-chatgpt)) | `ANTHROPIC_API_KEY` |
| `openai` (o `chatgpt`) | De pago, modelo de IA ([ver abajo](#motores-de-ia-claude-y-chatgpt)) | `OPENAI_API_KEY` |
| `edge` | Gratuito, no oficial | — |
| `google` | Gratuito, no oficial | — |

Ejemplos:

| Configuración | Orden resultante |
|---|---|
| *(por defecto)* | Edge → Google |
| `TRADUCTOR_MOTORES=deepl` | DeepL → Edge → Google |
| `TRADUCTOR_MOTORES=deepl` + `TRADUCTOR_RESPALDO=google,edge` | DeepL → Google → Edge |
| `TRADUCTOR_MOTORES=deepl,google-cloud` | DeepL → Google Cloud → Edge → Google |
| `TRADUCTOR_MOTORES=deepl` + `TRADUCTOR_USAR_RESPALDO=0` | Solo DeepL; si se acaba la cuota, se para |

- Las claves del plan gratuito de DeepL (terminan en `:fx`) usan su servidor gratuito
  automáticamente.
- `DEEPL_FORMALITY` elige el tratamiento: `less` (tú), `more` (usted) o `prefer_less` / `prefer_more`.
- `TRADUCTOR_LIMITE_PAGO` pone un tope de caracteres enviados a los motores de pago **en cada
  pasada**; al alcanzarlo se sigue con el siguiente motor. Una novela suele tener entre
  400 000 y 1 000 000 de caracteres.
- Un motor de pago sin clave se omite con un aviso en el registro.
- Lo ya traducido se guarda en caché, así que un libro cortado a medias no se vuelve a pagar.

### Motores de IA (Claude y ChatGPT)

Los modelos de IA suelen dar traducciones más naturales y literarias que los motores
clásicos, y traducen entre cualquier par de los [idiomas](#idiomas) admitidos. Son más lentos
y más caros.

```bash
TRADUCTOR_MOTORES=claude                  # Claude y, de respaldo, Edge -> Google
TRADUCTOR_MOTORES=openai,deepl            # ChatGPT, luego DeepL, luego los gratuitos
```

| Variable | Por defecto | Descripción |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | Clave de Claude ([console.anthropic.com](https://console.anthropic.com)) |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Modelo de Claude (p. ej. `claude-sonnet-5-5`, `claude-haiku-5-5`) |
| `CLAUDE_EFFORT` | `medium` | Esfuerzo de razonamiento: `low`, `medium`, `high`… |
| `OPENAI_API_KEY` | — | Clave de OpenAI |
| `OPENAI_MODEL` | `gpt-6.2-astra` | Modelo de OpenAI |

- Cada lote de hasta 25 fragmentos va en una petición, y la respuesta se pide con un
  esquema JSON fijo: siempre llega una traducción por fragmento y en orden. Si el modelo
  devuelve un número distinto, se repite el lote.
- Al modelo se le pide conservar intactas las etiquetas HTML, las entidades y los
  marcadores del traductor, y mantener nombres y tono coherentes.
- Con Claude Opus 5.5, Sonnet 5.5 o Fable, si el modelo rechaza un fragmento por sus filtros
  de seguridad, la API lo repite sola con otro modelo (`fallbacks`). Si aun así se niega, o
  fallan la clave o la cuota, la pasada sigue con el siguiente motor.
- **Coste:** cobran por token (unos 3–4 caracteres). Como orientación, una novela
  (~1 000 000 de caracteres) con `claude-opus-5-5` puede costar unos **8–12 $**; con
  `claude-haiku-5-5`, bastante menos de 1 $. Revisa los precios de cada proveedor y usa
  `TRADUCTOR_LIMITE_PAGO` para poner un tope.
- Usan los SDK oficiales: vienen en la imagen Docker; por comandos, instálalos con
  `pip install anthropic openai` (o `-r requirements.txt`).

## Uso manual

```bash
# una pasada ahora mismo (conversión + traducción de la estantería)
docker compose run --rm traductor ahora

# un libro concreto, sin tocar las estanterías (para probar)
docker compose run --rm traductor --book 123 --no-shelf
```

## Cuándo traduce

`vigilar.py` mira la estantería cada `TRADUCTOR_VIGILAR` segundos (30 por defecto):

- **En cuanto añades un libro** a «Libros pendientes de traducir» lanza una pasada, sin
  esperar a la noche. Si ya hay una en marcha, el libro se traduce al terminar esa.
- **Una vez al día, a `TRADUCTOR_HORA`**, hace la pasada diaria: continúa lo que se cortó
  por `TRADUCTOR_DURACION_MAX` y reintenta lo que falló. Los libros que fallan (p. ej. uno
  que solo está en PDF) no lanzan pasadas nuevas: se reintentan solo en la diaria.
- Con `TRADUCTOR_HORA=calibre-web` la hora diaria es la de inicio de las **tareas
  programadas de Calibre-Web** (*Administración → Tareas programadas → Hora de inicio*): se
  cambia desde allí, sin reiniciar nada. La duración de Calibre-Web (máximo 60 minutos)
  no se usa; la de la traducción sigue siendo `TRADUCTOR_DURACION_MAX`.

### Sin Docker (systemd)

En `systemd/` hay dos unidades: `traductor.service` hace una pasada y
`traductor-vigilante.service` la lanza cuando toca (va como root solo para poder arrancar
la otra; abre `app.db` en solo lectura). Con los `.py` de `traductor/` y la carpeta
`traductor/tipografias/` en `/opt/traductor`:

```bash
sudo cp systemd/traductor.service systemd/traductor-vigilante.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now traductor-vigilante.service
journalctl -u traductor-vigilante -u traductor -f     # ver qué hace
```

Las variables van en `/etc/traductor.env` (opcional). El vigilante usa por defecto la hora
de Calibre-Web.

## Variables

| Variable | Por defecto | Descripción |
|---|---|---|
| `TRADUCTOR_HORA` | `22:00` | Hora de la pasada diaria (`HH:MM` o `calibre-web`) |
| `TRADUCTOR_VIGILAR` | `30` | Segundos entre comprobaciones de la estantería |
| `TRADUCTOR_DURACION_MAX` | `5h30m` | Tiempo máximo por pasada |
| `TRADUCTOR_ORIGEN` | `en` | Idioma original (o `auto`) |
| `TRADUCTOR_DESTINO` | `es` | Idioma al que traducir |
| `TRADUCTOR_SUFIJO` | ` (ES)` | Lo que se añade al título (por defecto, el código de destino) |
| `TRADUCTOR_CONVERTIR` | `1` | `0` para no añadir EPUB a los libros en el idioma de destino |
| `TRADUCTOR_IMPORTACION` | — | Carpeta de importación (la pone `docker-compose.cwa.yml`) |
| `TRADUCTOR_ESPERA_IMPORTACION` | `600` | Segundos de espera a que se importe |
| `TRADUCTOR_MOTORES` | `edge,google` | Motores principales y orden (ver arriba) |
| `TRADUCTOR_RESPALDO` | `edge,google` | Gratuitos de respaldo y su orden |
| `TRADUCTOR_USAR_RESPALDO` | `1` | `0` para no usar el respaldo si se acaba la cuota |
| `DEEPL_API_KEY` | — | Clave de DeepL |
| `DEEPL_FORMALITY` | — | Tratamiento en DeepL |
| `GOOGLE_API_KEY` | — | Clave de Google Cloud Translation |
| `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `CLAUDE_EFFORT` | — | Claude ([motores de IA](#motores-de-ia-claude-y-chatgpt)) |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | — | ChatGPT ([motores de IA](#motores-de-ia-claude-y-chatgpt)) |
| `TRADUCTOR_LIMITE_PAGO` | `0` | Tope de caracteres de pago por pasada (0 = sin límite) |
| `TRADUCTOR_PERSONAJES` | `1` | `0` para traducir sin la ficha de personajes |
| `TRADUCTOR_FICHAS` | `<trabajo>/personajes.db` | Base de datos de personajes |
| `TRADUCTOR_CORRECCION_GENERO` | `1` | `0` para desactivar la corrección de la narradora (español) |
| `TRADUCTOR_FUENTES` | `tipografias/con-remates/` (Literata) | Carpeta con la fuente que sustituye a las incrustadas incompletas con remates ([ver](#bueno-saber)); `no` para no usarla |
| `TRADUCTOR_FUENTES_SIN_REMATES` | `tipografias/sin-remates/` (Source Sans 3) | Lo mismo para las fuentes sin remates (Arial, Verdana, Calibri...) |
| `TRADUCTOR_SHELF` | `Libros pendientes de traducir` | Estantería de entrada |
| `TRADUCTOR_DONE_SHELF` | `Libros traducidos` | Estantería de salida |
| `TZ` | `Europe/Madrid` | Zona horaria |

## Traducir un libro por comandos (sin Docker)

Para traducir un EPUB suelto no hace falta Calibre-Web ni Docker: solo Python 3 y `lxml`.
Por comandos **solo traduce**: lee tu archivo y crea uno nuevo traducido, sin tocar ninguna
biblioteca de Calibre. Ejecutado sin argumentos solo muestra la ayuda.

### 1. Instalar

**Linux (Debian/Ubuntu)**
```bash
sudo apt install python3 python3-venv pandoc
git clone https://github.com/Skied/traductor-epub.git
cd traductor-epub
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```
Después, usa `.venv/bin/python` en lugar de `python3` en los comandos de abajo.

**Windows** (con [Python](https://www.python.org/downloads/) instalado)
```powershell
winget install JohnMacFarlane.Pandoc
git clone https://github.com/Skied/traductor-epub.git
cd traductor-epub
py -m pip install -r requirements.txt
```

Para traducir **solo EPUB** basta con Python y `lxml`; pandoc y `mobi` sirven para los
demás formatos (ver [Otros formatos](#otros-formatos)).

### 2. Traducir

```bash
python3 traductor/traducir.py "Mi libro.epub"
```

En Windows, `py traductor\traducir.py "Mi libro.epub"`.

Crea **`Mi libro (ES).epub`** junto al original. Con `--a fr` crea `Mi libro (FR).epub`, y
así con cualquier [idioma](#idiomas). Más opciones:

```bash
# elegir el nombre del archivo traducido
python3 traductor/traducir.py "Mi libro.epub" -o "traducido.epub"

# usar DeepL (y los gratuitos si se acaba la cuota)
DEEPL_API_KEY="tu-clave" python3 traductor/traducir.py "Mi libro.epub" --motores deepl

# solo DeepL: si se acaba la cuota, se para en vez de seguir con los gratuitos
DEEPL_API_KEY="tu-clave" python3 traductor/traducir.py "Mi libro.epub" --motores deepl --sin-respaldo

# cambiar el orden de los gratuitos de respaldo
python3 traductor/traducir.py "Mi libro.epub" --respaldo google,edge

# ver todas las opciones
python3 traductor/traducir.py --help
```

En Windows (PowerShell), la clave se pone antes así: `$env:DEEPL_API_KEY="tu-clave"`.

### 3. Continuar una traducción que se cortó

Si se corta (`Ctrl+C`, sin red, cuota agotada con `--sin-respaldo`…), lo traducido no se
pierde:

```bash
# ver las traducciones a medias y cuánto llevan
python3 traductor/traducir.py --pendientes

# seguir con la última por donde se quedó
python3 traductor/traducir.py --continuar

# seguir con otra de la lista (la 2.ª, por ejemplo)
python3 traductor/traducir.py --continuar 2

# empezar un libro de cero, descartando lo traducido antes
python3 traductor/traducir.py "Mi libro.epub" --reiniciar
```

```text
$ python3 traductor/traducir.py --pendientes
traducciones a medias (la primera es la que retoma --continuar):
  1. /home/ana/libros/Mi libro.epub 33% (en -> es, 10/30 páginas, 2026-12-02T18:34:18)
     -> /home/ana/libros/Mi libro (ES).epub
```

Repetir el mismo comando del principio también continúa donde lo dejó, y `--continuar` usa
los mismos idiomas con los que empezó. Al retomar se pueden usar otros motores (por ejemplo,
`--continuar --motores deepl` cuando se renueve la cuota). Lo ya traducido se guarda en
`~/.cache/traductor-epub` y se borra al terminar.

### Otros formatos

Si el libro no es EPUB, se convierte antes a EPUB en una carpeta temporal (el original no se
toca) con lo que tengas instalado:

| Formato | Con Calibre | Sin Calibre |
|---|---|---|
| DOCX, ODT, FB2, RTF, HTML, TXT, Markdown | ✅ | ✅ con **pandoc** |
| AZW3, AZW (Kindle moderno) | ✅ | ✅ con la librería **`mobi`** |
| MOBI antiguo | ✅ | ✅ con **`mobi` + pandoc** (la maquetación puede quedar más simple) |
| PDF | ⚠️ resultado regular | ❌ |
| Libros con DRM | ❌ | ❌ |

Si está [Calibre](https://calibre-ebook.com/) instalado se usa Calibre; si no, pandoc o
`mobi` según el formato. Si falta la herramienta necesaria, el mensaje dice cuál instalar.

```bash
# qué conversores tienes instalados
python3 traductor/traducir.py --herramientas

# usar pandoc aunque tengas Calibre
python3 traductor/traducir.py "Mi libro.docx" --conversor pandoc
```

### Detección de personajes (experimental)

Primer paso para mantener el género de los personajes en la traducción. Es gratuita y
funciona en local (sin servicios externos), para libros en inglés:

```bash
python3 traductor/traducir.py "Mi libro.epub" --personajes
# o un libro de la biblioteca de Calibre (solo lo lee)
python3 traductor/traducir.py --book 123 --library "/ruta/biblioteca" --personajes
```

Muestra los personajes con sus alias, su género (masculino, femenino o desconocido) y un
grado de confianza, e indica si el libro está narrado en primera o tercera persona. No
traduce ni modifica nada.

- **Cómo:** los nombres son palabras con mayúscula que aparecen a mitad de frase y se
  repiten; el género sale de los tratamientos (Mr, Lady, King…) y de los pronombres de
  sujeto que siguen al nombre («Elena… she»). Se descartan lugares, adjetivos (Imperial…) y
  palabras corrientes. Tarda alrededor de un segundo por novela.
- **Dónde se guarda:** en una base de datos SQLite propia (`personajes.db` en la carpeta de
  trabajo, o `TRADUCTOR_FICHAS`), independiente de Calibre. Los personajes se comparten por
  **serie**: el segundo libro empieza con los del primero.
- **Correcciones:** cada dato recuerda si lo detectó el programa o lo corrigió una persona;
  un análisis nuevo nunca sobrescribe lo corregido, y en una serie un libro donde un
  personaje sale poco no pisa lo que otro libro dedujo con más pruebas.
- **Límites:** es una heurística. Se cuelan algunos gentilicios o planetas, no une a la misma
  persona con dos nombres («Oliver» y «Jole») y no puede deducir el género del narrador en
  primera persona (sí sugiere quién narra). El editor para corregir la ficha es el siguiente
  paso; de momento el género del narrador se puede fijar con `--narrador`:

```bash
python3 traductor/traducir.py "Mi libro.epub" --personajes --narrador femenino
```

### Género de los personajes al traducir

Al traducir se usa automáticamente la ficha del libro (si el libro no se ha analizado nunca,
se crea en ese momento). Los motores adivinan el género por el nombre, y con nombres
inventados o que valen para los dos géneros («Tej was tired») suelen elegir masculino. Por
eso, antes de enviar cada párrafo, el nombre de cada personaje con género conocido se cambia
por un **nombre sustituto** claramente femenino o masculino («Laura was tired»); al recibir la
traducción («Laura estaba cansada») se pone de vuelta el nombre real («Tej estaba cansada»), o
la traducción fijada en la ficha.

- Funciona con **todos los motores, también los gratuitos**. En una prueba con frases reales de
  personajes femeninos, Edge pasó de 1 adjetivo femenino y 4 masculinos a 4 femeninos y 1
  masculino; en 80 párrafos de una novela, ningún sustituto se alteró.
- Si un motor altera un sustituto, ese párrafo se vuelve a traducir sin él: nunca se pierde
  ni se inventa texto.
- Solo con idiomas de destino en alfabeto latino.
- El **narrador en primera persona** («I was tired») no se resuelve así: si su género está en
  la ficha, se envía como contexto a DeepL (`context`, que no se cobra) y a los motores de IA.
  Edge y Google no admiten contexto.
- **Varios narradores en primera persona** (uno por capítulo, como en muchas novelas
  románticas): si el título del capítulo es el nombre de un personaje («Revea», «Chapter 3 -
  Kaiden», «Epilogue: Revea») y el capítulo está en primera persona, ese personaje lo narra.
  Cada capítulo se traduce entonces con el género de su narrador como contexto, tomado de la
  ficha de ese personaje (si lo corriges una vez, vale para todos sus capítulos). Los nombres
  dentro de los diálogos no cuentan como pista de género (suelen ser vocativos: `"Come here,
  Revea," he said`), y los apodos se unen al nombre completo cuando son su principio («Luc» →
  «Luciano»).
- **Narradora en primera persona con motores gratuitos (español):** Edge y Google traducen «I
  was tired» como «estaba cansado». En los capítulos narrados por una mujer (según la ficha),
  una corrección por reglas arregla solo los casos seguros: un verbo inequívocamente de
  primera persona («estoy», «soy», «me siento», «me quedé», «yo estaba»…), hasta dos adverbios
  y un adjetivo o participio masculino («estoy cansado» → «estoy cansada», «me sentí tan
  estúpido» → «estúpida»). No toca gerundios, palabras invariables, sustantivos con artículo
  ni lo que dicen otros personajes en los diálogos (sí lo que dice la narradora: `"Estoy
  cansado", dije`). Prefiere dejar un caso sin corregir antes que introducir un error.
  `--ver-correcciones` lista todos los cambios; `TRADUCTOR_CORRECCION_GENERO=0` la desactiva.
- `--sin-personajes` (o `TRADUCTOR_PERSONAJES=0`) traduce sin usar la ficha.

### Revisar las fichas en el navegador (miniweb)

Una pequeña web para revisar y corregir las fichas de personajes (solo usa la biblioteca
estándar de Python, no hay que instalar nada):

```bash
python3 traductor/web.py                # http://<equipo>:8090
```

- Por cada libro o serie: **género** de cada personaje (femenino, masculino o indefinido), el
  **nombre traducido** (viene relleno con el mismo nombre; cámbialo para traducirlo) y si **es
  personaje** sí/no (lugares, marcas… detectados por error: dejan de usarse al traducir).
- El **narrador** del libro (persona, género, quién narra) y el **narrador de cada capítulo**
  cuando hay varios.
- Solo se guarda lo que cambias, y queda marcado como tuyo: un nuevo análisis del libro no lo
  sobrescribe. Las correcciones se aplican desde la siguiente traducción.
- **Modo sin spoilers** (activado por defecto, el navegador lo recuerda): la lista de
  personajes y los narradores de cada capítulo quedan ocultos hasta que pides verlos, para
  revisar un libro que aún no has leído sin descubrir quién aparece.
- **No pide usuario ni contraseña**: está pensada para la red de casa o una VPN como
  Tailscale, no para internet. Los formularios llevan un código para que otra web abierta en
  el mismo navegador no pueda enviar cambios.

| Variable | Por defecto | |
|---|---|---|
| `TRADUCTOR_WEB_HOST` / `TRADUCTOR_WEB_PUERTO` | `0.0.0.0` / `8090` | también `--host` / `--puerto` |
| `TRADUCTOR_FICHAS` | `$TRADUCTOR_WORK/personajes.db` | la base de datos de fichas |

### Bueno saber

- Una novela tarda entre **20 minutos y un par de horas**, según el motor y su longitud.
- **Se conserva el formato** (cursiva, negrita, saltos de línea, anclas de página): cada
  etiqueta del párrafo se envía como una etiqueta neutra numerada (`<x1>…</x1>`, `<x2/>`) sin
  atributos, que Edge, DeepL, Google Cloud y los motores de IA respetan como marca, y después
  se cambia por la original. (Enviar las etiquetas reales no funciona: Edge traduce nombres
  como `span` y atributos como `class`.) En pruebas con capítulos reales se conservaron 254 de
  254 etiquetas de formato.
- Si un motor pierde o altera una etiqueta (por ejemplo el Google gratuito), ese párrafo se
  traduce como antes, sin formato. Si aun así falla, se deja en el idioma original y se avisa
  en pantalla.
- **Letras capitulares** (la primera letra del capítulo en su propia etiqueta, pegada al resto
  de la palabra): se juntan con su palabra antes de traducir y después se vuelve a poner en
  la etiqueta la primera letra de la traducción. Si no, el motor ve «W» y «hen» por separado.
- **Fuentes incrustadas**: muchos EPUB traen fuentes recortadas a las letras del original (sin
  «Í», «Ú» ni «Ñ» en un libro en inglés), y el lector pinta «I´ndice» con la tilde al lado. Las
  fuentes a las que les falta alguna letra de la traducción se cambian por otra del mismo tipo,
  cada estilo por el suyo (normal, cursiva, negrita, negrita cursiva): las que tienen remates
  (Georgia, Times...) por la de `TRADUCTOR_FUENTES`, de serie
  [Literata](https://github.com/googlefonts/literata), y las que no (Arial, Verdana,
  Calibri...) por la de `TRADUCTOR_FUENTES_SIN_REMATES`, de serie
  [Source Sans 3](https://github.com/adobe-fonts/source-sans). Las dos tienen licencia OFL y
  están en `traductor/tipografias/`. Para usar otra, pon en una carpeta sus cuatro archivos
  `.ttf` u `.otf` e indica la ruta. Con `no` en una variable se usa la del otro tipo; con las dos
  en `no`, y siempre con las de ancho fijo, se quitan y el lector usa la suya. Incrusta solo
  fuentes cuya licencia lo permita.

## Pruebas

```bash
python3 -m unittest discover -s tests -v
```

Simulan las respuestas de los servicios: no se conectan a ninguno ni gastan cuota.

## Avisos

- En el modo Calibre-Web (Docker) escribe directamente en `app.db` de Calibre-Web y usa
  `calibredb` sobre la biblioteca.
- Los traductores de Edge y Google son servicios gratuitos no oficiales: pueden cambiar o
  limitar peticiones en cualquier momento.
- Las claves (DeepL, Google, Anthropic, OpenAI) van en `.env`, que está en `.gitignore`: no
  lo subas nunca.
- Los motores de pago facturan por carácter enviado; revisa sus precios y usa
  `TRADUCTOR_LIMITE_PAGO` si quieres un tope.

## Licencia

[MIT](LICENSE)
