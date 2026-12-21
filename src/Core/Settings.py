"""
Core/Settings.py
The launcher's own settings file, "<Name>Launcher.ini" next to the launcher.

The file is created with commented defaults the first time the launcher runs,
so users can discover every option. Afterwards only single values change,
when an option is set from the launcher's settings screen (Settings.set):
the rest of the file - user edits, comments - is never rewritten.

    [Launcher]              generic options, read by Core
    [<Emulator>]            emulator options, text supplied by the adapter

A small JSON state file ("<Name>Launcher.state.json") next to it holds what
the launcher remembers: play time, favourites, achievements, icons, the
last game and players. A copy known to be good, written through to the disk
("....state.json.bak"), takes over if a power cut damages it.
"""

import json
import os
import threading

from .Log import log

LAUNCHER_SECTION = "Launcher"

# Button names accepted by kill_combo (see ControllerManagerSDL*.BUTTONS)
DEFAULT_KILL_COMBO = "back+lb+rb"

_DEFAULTS_EN = f"""\
; ============================================================================
;  Launcher settings
;  Lines starting with ';' are comments.
; ============================================================================

[{LAUNCHER_SECTION}]
; Interface language: auto (same as Windows), en, it
language = auto

; Rumble when a controller takes a player slot
; (1 pulse = Player 1, 2 pulses = Player 2, ...): true / false
rumble = true

; Interface sounds (players joining, confirmations, roulette): true / false
sounds = true
; Sound volume, 0 to 100
sound_volume = 70
; To replace a sound, put a .wav file with the same name in a "sounds"
; folder next to the launcher (join1..join8, blip1..blip8, select, back,
; move, toggle, launch, tick, win, trophy, leave, error)

; Back up a game's saves when it closes (and before it starts, if they
; changed in the meantime): true / false
backup_saves = true
; Backup folder (relative to the launcher, or a full path such as a
; OneDrive folder: %USERPROFILE%\\OneDrive\\Eden saves)
backup_dir = saves_backup
; Backups kept per game (the oldest are deleted)
backup_keep = 10

; Animated background: the blurred game art drifts slowly: true / false
background_motion = true
; The selected game's border and glow take the colour of its cover
; (false = always yellow)
dynamic_colors = true
; Colours: dark, or oled (pure black, no background picture)
theme = dark
; The game list: light (bright and colourful) or dark
grid_style = light
; Accent colour: violet, azure, mint, amber or rose
accent = violet
; Screen fades, cards popping in, the "let's go" screen before a game
animations = true
; The "let's go" screen stays in front of the emulator until the game is on
; screen (its loading screen and shaders included): true / false
loading_screen = true
; Dim the screen after this many minutes without input (0 = never)
idle_dim_minutes = 5
; Tell when a newer build is on GitHub (checked once a day): true / false
check_updates = true

; Buttons to hold together during a game to close the emulator.
; Buttons: a b x y back start lb rb ls rs up down left right, joined by '+'
kill_combo = {DEFAULT_KILL_COMBO}

; Game grid covers: pictures in this folder (next to the launcher), named
; after the Title ID or the game name, e.g.
;   covers\\0100152000022000.png   or   covers\\Mario Kart 8 Deluxe.jpg
covers_dir = covers
; Download missing banners (backgrounds) and icons from the eShop: true / false
download_art = true
; SteamGridDB API key (free: steamgriddb.com > Preferences > API) to
; download missing covers automatically. Empty = no downloads.
steamgriddb_api_key =

; Player count shown on the covers, when the eShop's is wrong: remove
; the ';' and write Title ID or game name = players
; [Players]
; 0100A8E016236000 = 4
; Kirby's Dream Buffet = 4
"""

_DEFAULTS_IT = f"""\
; ============================================================================
;  Impostazioni del launcher
;  Le righe che iniziano con ';' sono commenti.
; ============================================================================

[{LAUNCHER_SECTION}]
; Lingua dell'interfaccia: auto (quella di Windows), it, en
language = auto

; Vibrazione di conferma quando un controller prende uno slot
; (1 impulso = Giocatore 1, 2 impulsi = Giocatore 2, ...): true / false
rumble = true

; Suoni dell'interfaccia (ingresso giocatori, conferme, roulette): true / false
sounds = true
; Volume dei suoni, da 0 a 100
sound_volume = 70
; Per cambiare un suono metti un file .wav con lo stesso nome nella cartella
; "sounds" accanto al launcher (join1..join8, blip1..blip8, select, back,
; move, toggle, launch, tick, win, trophy, leave, error)

; Backup dei salvataggi quando un gioco si chiude (e prima di avviarlo, se
; nel frattempo sono cambiati): true / false
backup_saves = true
; Cartella dei backup (relativa al launcher, oppure un percorso completo,
; es. una cartella di OneDrive: %USERPROFILE%\\OneDrive\\Salvataggi Eden)
backup_dir = saves_backup
; Quanti backup tenere per ogni gioco (i piu' vecchi vengono cancellati)
backup_keep = 10

; Sfondo animato: l'immagine sfocata del gioco si muove lentamente: true / false
background_motion = true
; Il bordo e il bagliore del gioco selezionato prendono il colore della sua
; copertina (false = sempre giallo)
dynamic_colors = true
; Colori: dark (scuro) oppure oled (nero puro, senza immagine di sfondo)
theme = dark
; La lista giochi: light (chiara e colorata) oppure dark (scura)
grid_style = light
; Colore d'accento: violet (viola), azure (azzurro), mint (menta), amber (ambra) o rose (rosa)
accent = violet
; Dissolvenze, schede che entrano, schermata "si parte" prima del gioco
animations = true
; La schermata "si parte" resta davanti all'emulatore finche' il gioco non e'
; sullo schermo (caricamento e shader compresi): true / false
loading_screen = true
; Oscura lo schermo dopo questi minuti senza input (0 = mai)
idle_dim_minutes = 5
; Avvisa quando su GitHub c'e' una build piu' nuova (una volta al giorno): true / false
check_updates = true

; Combinazione da tenere premuta durante il gioco per chiudere l'emulatore.
; Tasti: a b x y back start lb rb ls rs up down left right, uniti da '+'
kill_combo = {DEFAULT_KILL_COMBO}

; Copertine della lista giochi: immagini nella cartella indicata (accanto al
; launcher), chiamate con il Title ID o il nome del gioco, es.
;   covers\\0100152000022000.png   oppure   covers\\Mario Kart 8 Deluxe.jpg
covers_dir = covers
; Scarica dall'eShop i banner (sfondi) e le icone mancanti: true / false
download_art = true
; Chiave API di SteamGridDB (gratuita: steamgriddb.com > Preferences > API)
; per scaricare da sole le copertine mancanti. Vuoto = nessun download.
steamgriddb_api_key =

; Numero di giocatori mostrato sulle copertine, se quello dell'eShop e'
; sbagliato: togli il ';' e scrivi Title ID o nome del gioco = giocatori
; [Players]
; 0100A8E016236000 = 4
; Kirby's Dream Buffet = 4
"""


# The settings file is written once, in the Windows language: {"en", "it"}
LAUNCHER_DEFAULTS = {"en": _DEFAULTS_EN, "it": _DEFAULTS_IT}


def defaults_language():
    """Language of the comments in a new settings file."""
    from .I18n import detect_language
    return "it" if detect_language() == "it" else "en"


# What the state file must hold under each name; anything else found there is
# dropped on load instead of breaking the launcher later on
STATE_TYPES = {
    "play": dict, "favorites": list, "hidden": list, "sessions": list, "achievements": dict,
    "roulette_picks": dict, "avatars": list, "emulators": dict, "split": dict, "covers_not_found": list,
    "last_players": list, "running": dict,
}

# kill_combo names -> SDLManager button attribute
BUTTON_NAMES = {
    "a": "SDL_CONTROLLER_BUTTON_A",
    "b": "SDL_CONTROLLER_BUTTON_B",
    "x": "SDL_CONTROLLER_BUTTON_X",
    "y": "SDL_CONTROLLER_BUTTON_Y",
    "back": "SDL_CONTROLLER_BUTTON_BACK",
    "select": "SDL_CONTROLLER_BUTTON_BACK",
    "start": "SDL_CONTROLLER_BUTTON_START",
    "lb": "SDL_CONTROLLER_BUTTON_LEFT_SHOULDER",
    "rb": "SDL_CONTROLLER_BUTTON_RIGHT_SHOULDER",
    "ls": "SDL_CONTROLLER_BUTTON_LEFT_STICK",
    "rs": "SDL_CONTROLLER_BUTTON_RIGHT_STICK",
    "up": "SDL_CONTROLLER_BUTTON_DPAD_UP",
    "down": "SDL_CONTROLLER_BUTTON_DPAD_DOWN",
    "left": "SDL_CONTROLLER_BUTTON_DPAD_LEFT",
    "right": "SDL_CONTROLLER_BUTTON_DPAD_RIGHT",
}


def parse_combo(text, sdl):
    """
    "back+lb+rb" -> [button constants]. Unknown names are logged and the
    default combo is used, so a typo can never leave the user without a way
    to close a frozen emulator.
    """
    names = [n.strip().lower() for n in (text or "").split("+") if n.strip()]
    unknown = [n for n in names if n not in BUTTON_NAMES]
    if not names or unknown:
        if unknown:
            log("WARNING", "Unknown kill_combo buttons, using default", ", ".join(unknown))
        names = DEFAULT_KILL_COMBO.split("+")
    return [getattr(sdl, BUTTON_NAMES[n]) for n in names]


def _parse(text):
    """
    Minimal INI parser: {section: {key: value}}; section and key names are
    case-insensitive, comments are whole lines starting with ';' or '#'.
    """
    sections = {}
    current = sections.setdefault("", {})
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in ";#":
            continue
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1].strip().lower(), {})
            continue
        if "=" not in line:
            continue
        # No trailing comments: ';' separates folder lists
        key, value = line.split("=", 1)
        current[key.strip().lower()] = value.strip().strip('"')
    return sections


def set_in_text(text, section, key, value):
    """
    `text` of an INI file with `key` of `section` set to `value`, every other
    line untouched: the key's line is replaced, or added at the end of its
    section, or the section is added at the end of the file. value=None
    removes the key's line instead.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    wanted, current = section.strip().lower(), ""
    section_end = None                  # index after the section's last non-blank line
    for i, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip().lower()
            if current == wanted:
                section_end = i + 1
            continue
        if current != wanted or not line:
            continue
        section_end = i + 1
        if line[0] in ";#" or "=" not in line:
            continue
        if line.split("=", 1)[0].strip().lower() == key.lower():
            if value is None:
                del lines[i]
            else:
                lines[i] = f"{raw.split('=', 1)[0].rstrip()} = {value}".rstrip()
            return newline.join(lines) + newline
    if value is None:
        return text
    entry = f"{key} = {value}".rstrip()
    if section_end is None:
        lines += ([""] if lines and lines[-1].strip() else []) + [f"[{section}]", entry]
    else:
        lines.insert(section_end, entry)
    return newline.join(lines) + newline


class Settings:
    """The settings file (read, and single values set), plus the persistent state."""

    def __init__(self, sections=None, path=None):
        self.sections = sections or {}
        self.path = path
        self.state_path = None
        self.state = {}
        self.state_recovered = False        # the state file was damaged: read from its copy
        self.read_only = False              # nothing is written any more (a new build has taken over)
        self._state_lock = threading.Lock()
        self._copy_lock = threading.Lock()
        self._copied = None                 # what the .bak copy holds

    # ------------------------------------------------------------------
    # Typed getters
    # ------------------------------------------------------------------
    def get(self, section, key, default=""):
        value = self.sections.get(section.lower(), {}).get(key.lower())
        return default if value is None or value == "" else value

    def get_bool(self, section, key, default=False):
        value = self.get(section, key, None)
        if value is None:
            return default
        return value.strip().lower() in ("1", "true", "yes", "on", "si", "sì")

    def get_list(self, section, key, separator=";"):
        return [item.strip() for item in self.get(section, key, "").split(separator) if item.strip()]

    def get_int(self, section, key, default=0):
        try:
            return int(str(self.get(section, key, default)).strip())
        except ValueError:
            return default

    def set(self, section, key, value):
        """
        Change one option (value=None: remove it), in memory and in the
        settings file (only that line of the file changes). A file that
        cannot be written is logged; the new value still applies until the
        launcher closes.
        """
        if value is None:               # remove the option
            self.sections.get(section.lower(), {}).pop(key.lower(), None)
        else:
            value = str(value)
            self.sections.setdefault(section.lower(), {})[key.lower()] = value
        if not self.path:
            return
        try:
            try:
                # newline="": the file keeps its own line endings
                with open(self.path, "r", encoding="utf-8-sig", newline="") as f:
                    text = f.read()
            except OSError:
                text = ""
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(set_in_text(text, section, key, value))
            os.replace(tmp, self.path)
        except Exception as e:
            log("WARNING", "Could not save the setting", f"{section}.{key}: {e}")

    # ------------------------------------------------------------------
    # State (last game, ...) - best effort
    # ------------------------------------------------------------------
    def save_state(self, **values):
        """Merge values into the state file. Safe to call from any thread."""
        with self._state_lock:
            self.state.update(values)
            if self.state_path and not self.read_only:
                _write_json(self.state_path, self.state)

    def keep_state(self):
        """
        Refresh the .bak copy of the state file, in the background: called
        when the launcher starts and after something worth keeping (a game
        played). Waiting for the disk takes a while, which is why the state
        file itself is written without.
        """
        if self.state_path and not self.read_only:
            threading.Thread(target=self._write_copy, name="state-copy").start()

    def _write_copy(self):
        with self._copy_lock:
            with self._state_lock:
                text = json.dumps(self.state, ensure_ascii=False, indent=2)
            if text != self._copied and _write_text(self.state_path + COPY_SUFFIX, text, durable=True):
                self._copied = text

    # ------------------------------------------------------------------
    # Caches (library scan results, ...) - disposable, best effort
    # ------------------------------------------------------------------
    def _cache_path(self, name):
        if not self.state_path:
            return None
        return self.state_path.replace(".state.json", f".{name}.json")

    def load_cache(self, name):
        path = self._cache_path(name)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def save_cache(self, name, data):
        path = self._cache_path(name)
        if path:
            _write_json(path, data, indent=None)


COPY_SUFFIX = ".bak"
DAMAGED_SUFFIX = ".damaged"


def _write_text(path, text, durable=False):
    """Write a file atomically; failures are logged, never raised. durable: only return once it is on the disk."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            if durable:
                f.flush()
                os.fsync(f.fileno())
        os.replace(tmp, path)
        return True
    except Exception as e:
        log("WARNING", "Could not write", f"{path}: {e}")
        return False


def _write_json(path, data, indent=2):
    try:
        text = json.dumps(data, ensure_ascii=False, indent=indent)
    except (TypeError, ValueError) as e:
        log("WARNING", "Could not write", f"{path}: {e}")
        return False
    return _write_text(path, text)


def _clean_state(state):
    """`state` without the entries of the wrong type (a hand edit, another version)."""
    clean = {}
    for name, value in state.items():
        expected = STATE_TYPES.get(name)
        if expected and value is not None and not isinstance(value, expected):
            log("WARNING", "Dropped from the state file", f"{name}: not a {expected.__name__}")
            continue
        clean[name] = value
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)      # noqa: E731
    played = clean.get("play") or {}
    if any(not isinstance(v, list) or not all(number(n) for n in v) for v in played.values()):
        clean["play"] = {k: v for k, v in played.items() if isinstance(v, list) and all(number(n) for n in v)}
    return clean


def load_state(path):
    """
    The state file, or its .bak copy when it is missing or damaged (the
    damaged one is kept as .damaged).

    Returns:
        (dict, bool): the state, and whether it came from the copy.
    """
    damaged = False
    for candidate in (path, path + COPY_SUFFIX):
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                state = json.load(f)
            if not isinstance(state, dict):
                raise ValueError("not a JSON object")
        except FileNotFoundError:
            continue
        except Exception as e:
            log("WARNING", "Could not read", f"{candidate}: {e}")
            if candidate == path:
                damaged = True
            continue
        if candidate != path:
            log("WARNING", "State recovered from its copy", candidate)
            if damaged:
                _keep_damaged(path)
        return _clean_state(state), candidate != path
    if damaged:
        _keep_damaged(path)
    return {}, False


def _keep_damaged(path):
    try:
        os.replace(path, path + DAMAGED_SUFFIX)
    except OSError as e:
        log("WARNING", "Could not set the damaged file aside", e)


def load_settings(directory, launcher_name, emulator_defaults="", language=None):
    """
    Load "<launcher_name>.ini" from `directory`, creating it with defaults if
    it does not exist. Never fails: an unreadable file means defaults.
    """
    path = os.path.join(directory, f"{launcher_name}.ini")
    language = language or defaults_language()
    if isinstance(emulator_defaults, dict):
        emulator_defaults = emulator_defaults.get(language) or emulator_defaults.get("en", "")
    defaults = LAUNCHER_DEFAULTS[language] + ("\n" + emulator_defaults if emulator_defaults else "")

    if not os.path.exists(path):
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(defaults)
            log("INFO", "Settings file created", path)
        except Exception as e:
            log("WARNING", "Could not create settings file, using defaults", e)

    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            text = f.read()
        log("INFO", "Settings", path)
    except Exception:
        text = defaults

    # Options missing from an older file still get their defaults
    sections = _parse(defaults)
    for section, values in _parse(text).items():
        sections.setdefault(section, {}).update(values)

    settings = Settings(sections, path)
    settings.state_path = os.path.join(directory, f"{launcher_name}.state.json")
    settings.state, settings.state_recovered = load_state(settings.state_path)
    return settings
