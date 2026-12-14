# EPUB translator (command line or with Calibre-Web)

*[Leer en español](README.es.md)*

Translates EPUB books between **150+ languages** (English → Spanish by default; see
[Languages](#languages)). It can be used in two ways:

- **From the command line**, to translate a single book (EPUB, AZW3, MOBI, DOCX…):
  `python3 traductor/traducir.py book.epub`
  ([quick guide](#translating-a-book-from-the-command-line-without-docker)).
- **With Calibre-Web or [Calibre-Web Automated](#with-calibre-web-automated) (in Docker)**:
  it translates the books you put on the **"Libros pendientes de traducir"** ("books to
  translate") shelf as soon as you add them, and resumes anything cut short at a fixed time
  every day.

With Calibre-Web:

- By default it uses the free Microsoft Edge translator and, if that fails, Google's, with no
  keys. Optionally it can use **DeepL**, **Google Cloud Translation** or the AI models
  **Claude** and **ChatGPT** (paid), with the free ones as a fallback.
- It adds the translation to the library as a separate book, **"Title (ES)"** (or "(FR)",
  "(PT-BR)"… depending on the target language), with that language, the `Translated` tag and
  the same authors, series, publisher and tags as the original (and its description,
  translated). That metadata is also embedded in the EPUB itself.
- When done, it removes the original from the "to translate" shelf, archives it and moves it
  to **"Libros traducidos"** ("translated books").
- Translations are cached: if a run is cut short (end of the nightly window, network error),
  the next run picks up where it left off.
- Before translating, it adds an EPUB to books in the target language that only have AZW3,
  MOBI, RTF… (books that can't be converted get the "Sin EPUB" tag).

The shelf names are configurable (`TRADUCTOR_SHELF`, `TRADUCTOR_DONE_SHELF`). The tool's own
messages are in Spanish.

## Running with Docker

```bash
cp .env.example .env      # then set the paths, PUID/PGID and the time
docker compose up -d --build
docker compose logs -f
```

The container needs **read and write** access to:

| On the host (`.env`) | In the container | What for |
|---|---|---|
| `BIBLIOTECA` | `/biblioteca` | Calibre library (`metadata.db`) |
| `CALIBRE_WEB_CONFIG` | `/calibre-web` | Calibre-Web's `app.db` (shelves) |
| `datos` volume | `/datos` | Translation cache |

`PUID`/`PGID` must be those of the user who owns those folders (`ls -n` shows them).

### With Calibre-Web Automated

It works with [Calibre-Web Automated](https://github.com/crocodilestick/Calibre-Web-Automated)
(tested with version 4.0.8), which uses the same library and shelves. In addition, translated
books can come in **through its ingest folder** instead of being added straight to the
library, so they go through its normal pipeline (EPUB fixer, metadata fetch, auto-send…).

In `.env`, point the paths to Calibre-Web Automated's folders and add:

```bash
BIBLIOTECA=/path/to/calibre-library          # the one CWA mounts at /calibre-library
CALIBRE_WEB_CONFIG=/path/to/config           # the one CWA mounts at /config (has app.db)
COMPOSE_FILE=docker-compose.yml:docker-compose.cwa.yml
CARPETA_IMPORTACION=/path/to/cwa-book-ingest # the one CWA mounts at /cwa-book-ingest
TRADUCTOR_CONVERTIR=0                        # CWA already converts to EPUB on ingest
```

How it works:

- The translated EPUB carries its title, authors, tags (including `Translated`), series,
  publisher, translated description and language, which CWA reads on ingest.
- It is placed in the folder **all at once** (written under another name and then renamed),
  so CWA never sees a half-written file.
- It waits for the book to show up in the library (`TRADUCTOR_ESPERA_IMPORTACION`, 600 s by
  default) before moving the original to "Libros traducidos". If it takes longer, the book
  stays on the "to translate" shelf and is checked again on the next run, **without
  translating or sending it again**.
- It carries a `traductor:<language>-<original id>` identifier (e.g. `es-42`) so it is
  recognised even if CWA changes its title when fetching metadata, so it is never duplicated.
- CWA keeps a copy of everything it ingests in `config/processed_books`.

## Languages

`TRADUCTOR_ORIGEN` and `TRADUCTOR_DESTINO` (or `--de` and `--a` on the command line) choose
the languages. It supports the same ones the engines offer in Calibre's Ebook Translator
plugin: **156 in Edge, 194 in Google and 125 in DeepL**.

```bash
python3 traductor/traducir.py --idiomas              # full list and which engine supports each
python3 traductor/traducir.py book.epub --a fr       # English -> French
python3 traductor/traducir.py book.epub --a pt-BR    # Brazilian Portuguese (pt-PT: European)
python3 traductor/traducir.py livre.epub --de auto   # detect the original language
```

- Codes are written as in Google or BCP 47: `es`, `ca`, `eu`, `gl`, `fr`, `de`, `it`, `pt-BR`,
  `pt-PT`, `zh-CN` (simplified Chinese), `zh-TW` (traditional), `ja`, `ar`, `he`… Each engine
  receives the code in its own format (Edge `zh-Hans`, Google `iw` for Hebrew, DeepL `PT-BR`…).
- If an engine in the list doesn't support the language, it is skipped with a warning and the
  next one is used.
- `auto` (source only) lets the engine detect the book's language.
- The title gets the target code (" (FR)", " (PT-BR)"…); `TRADUCTOR_SUFIJO` changes it.
- For Arabic, Hebrew, Persian, Urdu… the EPUB is marked as right-to-left.
- The same book can be translated into several languages: each translation has its own cache.
- The language list (`traductor/idiomas.json`) is generated from Microsoft's, Google's and
  DeepL's official sources with `python3 herramientas/actualizar_idiomas.py`.

## Translation engines

The engine list is built in two parts:

1. **`TRADUCTOR_MOTORES`**: the main ones, in order (paid or free).
2. **`TRADUCTOR_RESPALDO`**: free engines appended after them, in the order you set
   (`edge,google` or `google,edge`), for when the main ones fail or run out of quota.
   With **`TRADUCTOR_USAR_RESPALDO=0`** they are not used: if the quota runs out, translation
   stops and continues on the next run (useful if you only want DeepL's quality).

If an engine fails several times, rejects the key or runs out of quota, the rest of the run
continues with the next one; the next run starts again from the first.

| Engine | Type | Needs |
|---|---|---|
| `deepl` | Paid (or free plan, 500,000 characters/month) | `DEEPL_API_KEY` |
| `google-cloud` | Paid | `GOOGLE_API_KEY` with *Cloud Translation API* enabled |
| `claude` | Paid, AI model ([see below](#ai-engines-claude-and-chatgpt)) | `ANTHROPIC_API_KEY` |
| `openai` (or `chatgpt`) | Paid, AI model ([see below](#ai-engines-claude-and-chatgpt)) | `OPENAI_API_KEY` |
| `edge` | Free, unofficial | — |
| `google` | Free, unofficial | — |

Examples:

| Configuration | Resulting order |
|---|---|
| *(default)* | Edge → Google |
| `TRADUCTOR_MOTORES=deepl` | DeepL → Edge → Google |
| `TRADUCTOR_MOTORES=deepl` + `TRADUCTOR_RESPALDO=google,edge` | DeepL → Google → Edge |
| `TRADUCTOR_MOTORES=deepl,google-cloud` | DeepL → Google Cloud → Edge → Google |
| `TRADUCTOR_MOTORES=deepl` + `TRADUCTOR_USAR_RESPALDO=0` | DeepL only; stops when the quota runs out |

- DeepL free-plan keys (ending in `:fx`) use its free server automatically.
- `DEEPL_FORMALITY` chooses the tone: `less` (informal), `more` (formal) or
  `prefer_less` / `prefer_more`.
- `TRADUCTOR_LIMITE_PAGO` caps the characters sent to paid engines **per run**; once reached,
  it continues with the next engine. A novel usually has 400,000 to 1,000,000 characters.
- A paid engine without a key is skipped with a warning in the log.
- Translated text is cached, so a book cut short is not paid for twice.

### AI engines (Claude and ChatGPT)

AI models usually give more natural, literary translations than classic engines, and they
translate between any pair of the supported [languages](#languages). They are slower and
more expensive.

```bash
TRADUCTOR_MOTORES=claude                  # Claude, then Edge -> Google as fallback
TRADUCTOR_MOTORES=openai,deepl            # ChatGPT, then DeepL, then the free ones
```

| Variable | Default | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | Claude key ([console.anthropic.com](https://console.anthropic.com)) |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Claude model (e.g. `claude-sonnet-5-5`, `claude-haiku-5-5`) |
| `CLAUDE_EFFORT` | `medium` | Reasoning effort: `low`, `medium`, `high`… |
| `OPENAI_API_KEY` | — | OpenAI key |
| `OPENAI_MODEL` | `gpt-6.2-astra` | OpenAI model |

- Each batch of up to 25 fragments goes in one request, and the answer is requested with a
  fixed JSON schema, so there is always one translation per fragment, in order. If a model
  returns the wrong number of translations, the batch is retried.
- The model is told to keep HTML tags, entities and the tool's placeholders untouched, and
  to keep names and tone consistent.
- With Claude Opus 5.5, Sonnet 5.5 or Fable, if the model declines a fragment because of its
  safety filters, the API automatically retries it with another model (`fallbacks`). If it
  still refuses, or the key or quota fails, the run moves on to the next engine.
- **Cost:** they bill per token (roughly 3–4 characters). As a rough guide, a novel
  (~1,000,000 characters) with `claude-opus-5-5` can cost around **$8–12**; with
  `claude-haiku-5-5`, well under $1. Check the providers' prices and use
  `TRADUCTOR_LIMITE_PAGO` to cap spending.
- They use the official SDKs: they are included in the Docker image; from the command line,
  install them with `pip install anthropic openai` (or `-r requirements.txt`).

## Manual use

```bash
# one run right now (conversion + translating the shelf)
docker compose run --rm traductor ahora

# a specific book, without touching the shelves (for testing)
docker compose run --rm traductor --book 123 --no-shelf
```

## When it translates

`vigilar.py` checks the shelf every `TRADUCTOR_VIGILAR` seconds (30 by default):

- **As soon as you add a book** to the "to translate" shelf it starts a run, without
  waiting for the night. If a run is already going, the book is translated when it ends.
- **Once a day, at `TRADUCTOR_HORA`**, it does the daily run: it resumes whatever was cut
  short by `TRADUCTOR_DURACION_MAX` and retries what failed. Books that fail (e.g. one that
  only exists as a PDF) don't start new runs: they're only retried in the daily one.
- With `TRADUCTOR_HORA=calibre-web` the daily time is the start time of **Calibre-Web's
  scheduled tasks** (*Admin → Scheduled Tasks → Start time*), so you change it there,
  without restarting anything. Calibre-Web's duration (60 minutes at most) is not used;
  the translation's limit is still `TRADUCTOR_DURACION_MAX`.

### Without Docker (systemd)

`systemd/` has two units: `traductor.service` does one run and
`traductor-vigilante.service` starts it when due (it runs as root only so it can start the
other one; it opens `app.db` read-only). With the `.py` files from `traductor/` and the
`traductor/tipografias/` folder in `/opt/traductor`:

```bash
sudo cp systemd/traductor.service systemd/traductor-vigilante.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now traductor-vigilante.service
journalctl -u traductor-vigilante -u traductor -f     # watch what it does
```

Variables go in `/etc/traductor.env` (optional). The watcher uses Calibre-Web's time by
default.

## Variables

| Variable | Default | Description |
|---|---|---|
| `TRADUCTOR_HORA` | `22:00` | Time of the daily run (`HH:MM` or `calibre-web`) |
| `TRADUCTOR_VIGILAR` | `30` | Seconds between shelf checks |
| `TRADUCTOR_DURACION_MAX` | `5h30m` | Maximum time per run |
| `TRADUCTOR_ORIGEN` | `en` | Original language (or `auto`) |
| `TRADUCTOR_DESTINO` | `es` | Language to translate into |
| `TRADUCTOR_SUFIJO` | ` (ES)` | Added to the title (by default, the target code) |
| `TRADUCTOR_CONVERTIR` | `1` | `0` to not add EPUBs to books in the target language |
| `TRADUCTOR_IMPORTACION` | — | Ingest folder (set by `docker-compose.cwa.yml`) |
| `TRADUCTOR_ESPERA_IMPORTACION` | `600` | Seconds to wait for the ingest |
| `TRADUCTOR_MOTORES` | `edge,google` | Main engines and their order (see above) |
| `TRADUCTOR_RESPALDO` | `edge,google` | Free fallback engines and their order |
| `TRADUCTOR_USAR_RESPALDO` | `1` | `0` to not use the fallback when the quota runs out |
| `DEEPL_API_KEY` | — | DeepL key |
| `DEEPL_FORMALITY` | — | DeepL tone |
| `GOOGLE_API_KEY` | — | Google Cloud Translation key |
| `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `CLAUDE_EFFORT` | — | Claude ([AI engines](#ai-engines-claude-and-chatgpt)) |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | — | ChatGPT ([AI engines](#ai-engines-claude-and-chatgpt)) |
| `TRADUCTOR_LIMITE_PAGO` | `0` | Cap on paid characters per run (0 = no cap) |
| `TRADUCTOR_PERSONAJES` | `1` | `0` to translate without the character sheet |
| `TRADUCTOR_FICHAS` | `<work>/personajes.db` | Character database |
| `TRADUCTOR_CORRECCION_GENERO` | `1` | `0` to turn off the female-narrator correction (Spanish) |
| `TRADUCTOR_FUENTES` | `tipografias/con-remates/` (Literata) | Folder with the font that replaces incomplete embedded serif fonts ([see](#good-to-know)); `no` to not use it |
| `TRADUCTOR_FUENTES_SIN_REMATES` | `tipografias/sin-remates/` (Source Sans 3) | The same for sans-serif fonts (Arial, Verdana, Calibri...) |
| `TRADUCTOR_SHELF` | `Libros pendientes de traducir` | Input shelf |
| `TRADUCTOR_DONE_SHELF` | `Libros traducidos` | Output shelf |
| `TZ` | `Europe/Madrid` | Time zone |

## Translating a book from the command line (without Docker)

Translating a single EPUB needs neither Calibre-Web nor Docker: just Python 3 and `lxml`.
From the command line it **only translates**: it reads your file and creates a new translated
one, without touching any Calibre library. Run with no arguments, it only shows the help.

### 1. Install

**Linux (Debian/Ubuntu)**
```bash
sudo apt install python3 python3-venv pandoc
git clone https://github.com/Skied/traductor-epub.git
cd traductor-epub
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```
Then use `.venv/bin/python` instead of `python3` in the commands below.

**Windows** (with [Python](https://www.python.org/downloads/) installed)
```powershell
winget install JohnMacFarlane.Pandoc
git clone https://github.com/Skied/traductor-epub.git
cd traductor-epub
py -m pip install -r requirements.txt
```

To translate **EPUB only**, Python and `lxml` are enough; pandoc and `mobi` are for other
formats (see [Other formats](#other-formats)).

### 2. Translate

```bash
python3 traductor/traducir.py "My book.epub"
```

On Windows, `py traductor\traducir.py "My book.epub"`.

It creates **`My book (ES).epub`** next to the original. With `--a fr` it creates
`My book (FR).epub`, and so on for any [language](#languages). More options:

```bash
# choose the name of the translated file
python3 traductor/traducir.py "My book.epub" -o "translated.epub"

# use DeepL (and the free engines if the quota runs out)
DEEPL_API_KEY="your-key" python3 traductor/traducir.py "My book.epub" --motores deepl

# DeepL only: stop when the quota runs out instead of falling back to the free engines
DEEPL_API_KEY="your-key" python3 traductor/traducir.py "My book.epub" --motores deepl --sin-respaldo

# change the order of the free fallback engines
python3 traductor/traducir.py "My book.epub" --respaldo google,edge

# see all options
python3 traductor/traducir.py --help
```

On Windows (PowerShell), set the key first like this: `$env:DEEPL_API_KEY="your-key"`.

### 3. Resuming an interrupted translation

If it is interrupted (`Ctrl+C`, no network, quota exhausted with `--sin-respaldo`…), the
translated text is not lost:

```bash
# list unfinished translations and their progress
python3 traductor/traducir.py --pendientes

# resume the latest one where it left off
python3 traductor/traducir.py --continuar

# resume another one from the list (the 2nd, for example)
python3 traductor/traducir.py --continuar 2

# start a book from scratch, discarding what was translated before
python3 traductor/traducir.py "My book.epub" --reiniciar
```

```text
$ python3 traductor/traducir.py --pendientes
traducciones a medias (la primera es la que retoma --continuar):
  1. /home/ana/books/My book.epub 33% (en -> es, 10/30 páginas, 2026-12-02T18:34:18)
     -> /home/ana/books/My book (ES).epub
```

Running the original command again also resumes where it left off, and `--continuar` uses
the same languages the translation started with. You can switch engines when resuming (e.g.
`--continuar --motores deepl` once the quota renews). Translated text is kept in
`~/.cache/traductor-epub` and deleted when finished.

### Other formats

If the book isn't an EPUB, it is first converted to EPUB in a temporary folder (the original
is not touched) with whatever you have installed:

| Format | With Calibre | Without Calibre |
|---|---|---|
| DOCX, ODT, FB2, RTF, HTML, TXT, Markdown | ✅ | ✅ with **pandoc** |
| AZW3, AZW (modern Kindle) | ✅ | ✅ with the **`mobi`** library |
| Old MOBI | ✅ | ✅ with **`mobi` + pandoc** (layout may be simpler) |
| PDF | ⚠️ mediocre results | ❌ |
| DRM-protected books | ❌ | ❌ |

If [Calibre](https://calibre-ebook.com/) is installed it is used; otherwise pandoc or `mobi`,
depending on the format. If the required tool is missing, the message says what to install.

```bash
# which converters you have installed
python3 traductor/traducir.py --herramientas

# use pandoc even if Calibre is installed
python3 traductor/traducir.py "My book.docx" --conversor pandoc
```

### Character detection (experimental)

A first step towards keeping characters' gender consistent in the translation. It is free and
runs locally (no external service), for books in English:

```bash
python3 traductor/traducir.py "My book.epub" --personajes
# or a book from the Calibre library (read only)
python3 traductor/traducir.py --book 123 --library "/path/library" --personajes
```

It lists the characters with their aliases, gender (masculine, feminine or unknown) and a
confidence level, and tells whether the book is narrated in first or third person. It
neither translates nor modifies anything.

- **How:** names are capitalised words that appear mid-sentence and repeat; gender comes from
  titles (Mr, Lady, King…) and from the subject pronouns that follow the name ("Elena…
  she"). Places, adjectives (Imperial…) and common words are filtered out. It takes about a
  second per novel.
- **Storage:** an SQLite database of its own (`personajes.db` in the work folder, or
  `TRADUCTOR_FICHAS`), independent of Calibre. Characters are shared by the **whole series**:
  the second book starts with those of the first.
- **Corrections:** each entry records whether it was detected or corrected by a person; a new
  analysis never overwrites a correction, and in a series a book where a character barely
  appears doesn't overwrite what another book deduced with more evidence.
- **Limits:** it is a heuristic. Some demonyms or planets slip through, the same person under
  two names ("Oliver" and "Jole") is not merged, and the first-person narrator's gender
  can't be deduced (it suggests who narrates). An editor to correct the sheet is the next
  step; for now the narrator's gender can be set with `--narrador`:

```bash
python3 traductor/traducir.py "My book.epub" --personajes --narrador femenino
```

### Character gender when translating

When translating, the book's sheet is used automatically (it is created on the fly if the
book was never analysed). Engines guess gender from names, and with invented or unisex names
("Tej was tired") they usually pick masculine. So, before sending each paragraph, the name of
every character with a known gender is swapped for a clearly feminine or masculine **stand-in
name** ("Laura was tired"); when the translation comes back ("Laura estaba cansada") the real
name is put back ("Tej estaba cansada"), or the translation set in the sheet.

- It works with **every engine, free ones included**. In a test with real sentences about
  female characters, Edge went from 1 feminine and 4 masculine adjectives to 4 feminine and 1
  masculine; on 80 paragraphs of a novel, no stand-in was altered.
- If an engine alters a stand-in, that paragraph is translated again without it: no text is
  ever lost or invented.
- Only for target languages written in the Latin alphabet.
- The **first-person narrator** ("I was tired") can't be solved this way: if its gender is set
  in the sheet, it is sent as context to DeepL (`context`, which is not billed) and to the AI
  engines. Edge and Google don't accept context.
- **Several first-person narrators** (one per chapter, as in many romance novels): if chapter
  titles are a character's name ("Revea", "Chapter 3 - Kaiden", "Epilogue: Revea") and the
  chapter is in first person, that character narrates it. Each chapter is then translated with
  its own narrator's gender as context, taken from that character's entry in the sheet (correct
  a character once and it applies to all their chapters). Names inside dialogue are not used
  as gender evidence (they are usually vocatives: `"Come here, Revea," he said`), and nicknames
  are merged with the full name when they are its beginning ("Luc" → "Luciano").
- **Female first-person narrator with free engines (Spanish):** Edge and Google translate "I
  was tired" as "estaba cansado". In chapters narrated by a woman (according to the sheet), a
  rule-based correction fixes only the safe cases: an unambiguous first-person verb ("estoy",
  "soy", "me siento", "me quedé", "yo estaba"…), up to two adverbs and a masculine adjective
  or participle ("estoy cansado" → "estoy cansada", "me sentí tan estúpido" → "estúpida"). It
  skips gerunds, invariable words, nouns with an article and anything other characters say in
  dialogue (it does correct the narrator's own lines: `"Estoy cansado", dije`). It prefers to
  miss a case rather than introduce an error. `--ver-correcciones` lists every change;
  `TRADUCTOR_CORRECCION_GENERO=0` turns it off.
- `--sin-personajes` (or `TRADUCTOR_PERSONAJES=0`) translates without using the sheet.

### Reviewing the sheets in the browser (mini web)

A small web page to review and correct the character sheets (Python standard library only,
nothing to install):

```bash
python3 traductor/web.py                # http://<host>:8090
```

- For each book or series: **gender** of each character (feminine, masculine or undefined),
  the **translated name** (filled in with the same name; change it to translate it), and
  **is a character** yes/no (places, brands… detected by mistake: they are no longer used
  when translating).
- The **narrator** of the book (person, gender, who narrates it) and the **narrator of each
  chapter** when there are several.
- Only what you change is saved, and it is marked as yours: a new analysis of the book won't
  overwrite it. Corrections are applied from the next translation onwards.
- **Spoiler-free mode** (on by default, remembered by the browser): the character list and the
  chapter narrators stay hidden until you ask to see them, so reviewing a book you haven't
  read yet doesn't reveal who appears in it.
- It has **no login**: it is meant for your home network or a VPN such as Tailscale, not for
  the internet. Forms carry a token so another website open in the same browser can't send
  changes.

| Variable | Default | |
|---|---|---|
| `TRADUCTOR_WEB_HOST` / `TRADUCTOR_WEB_PUERTO` | `0.0.0.0` / `8090` | also `--host` / `--puerto` |
| `TRADUCTOR_FICHAS` | `$TRADUCTOR_WORK/personajes.db` | the sheets database |

### Good to know

- A novel takes between **20 minutes and a couple of hours**, depending on the engine and its
  length.
- **Formatting is kept** (italics, bold, line breaks, page anchors): each tag in a paragraph is
  sent as a numbered neutral tag (`<x1>…</x1>`, `<x2/>`) with no attributes, which Edge, DeepL,
  Google Cloud and the AI engines keep as markup, and it is swapped back for the original one
  afterwards. (Sending the real tags doesn't work: Edge translates names like `span` and
  attributes like `class`.) In tests with real chapters, 254 of 254 formatting tags survived.
- If an engine loses or alters a tag (the free Google engine, for example), that paragraph is
  translated the old way, without formatting. If even that fails, it is left in the original
  language and a warning is shown.
- **Drop caps** (the chapter's first letter in its own tag, stuck to the rest of the word) are
  joined to their word before translating, and the first letter of the translation is put
  back in the tag afterwards. Otherwise the engine sees "W" and "hen" separately.
- **Embedded fonts**: many EPUBs ship fonts cut down to the original's letters (no "Í", "Ú" or
  "Ñ" in an English book), and readers draw "I´ndice" with the accent beside the letter. Fonts
  missing any letter of the translation are replaced with one of the same kind, each style with
  its own (regular, italic, bold, bold italic): serif fonts (Georgia, Times...) with the one in
  `TRADUCTOR_FUENTES`, by default [Literata](https://github.com/googlefonts/literata), and
  sans-serif ones (Arial, Verdana, Calibri...) with the one in `TRADUCTOR_FUENTES_SIN_REMATES`,
  by default [Source Sans 3](https://github.com/adobe-fonts/source-sans). Both are OFL-licensed
  and live in `traductor/tipografias/`. To use another, put its four `.ttf` or `.otf` files in
  a folder and give its path. With `no` in one variable the other kind is used; with both set
  to `no`, and always for monospaced fonts, they are removed and the reader uses its own. Only
  embed fonts whose licence allows it.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

They simulate the services' responses: they don't connect to any of them or use any quota.

## Notes

- In Calibre-Web mode (Docker) it writes directly to Calibre-Web's `app.db` and uses
  `calibredb` on the library.
- The Edge and Google translators are free, unofficial services: they may change or
  rate-limit requests at any time.
- API keys (DeepL, Google, Anthropic, OpenAI) go in `.env`, which is in `.gitignore`: never
  commit it.
- Paid engines bill per character sent; check their prices and use `TRADUCTOR_LIMITE_PAGO`
  if you want a cap.

## License

[MIT](LICENSE)
