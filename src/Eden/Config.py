"""
Eden/Config.py
Everything that understands Eden's qt-config.ini input format.

Eden inherited its input system from yuzu. Each player's bindings live in the
[Controls] section as one key per Switch input:

    player_0_button_a\\default=false
    player_0_button_a="button:1,engine:sdl,guid:0300000000000000..,port:0"
    player_0_lstick\\default=false
    player_0_lstick="axis_x:0,axis_y:1,deadzone:0.150000,engine:sdl,guid:..,port:0,.."

A physical pad is identified by two fields inside every SDL binding:

    guid  SDL joystick GUID with the name-CRC bytes (2..3) zeroed
          (input_common/drivers/sdl_driver.cpp, GetGUID)
    port  index of the pad among the connected pads that share that GUID,
          in SDL enumeration order (SDLDriver::InitJoystick)

When several identical pads are connected (e.g. the virtual Xbox 360 pads that
Sunshine/Vibeshine creates for every Moonlight client) they all share one GUID
and only "port" tells them apart. That port shifts whenever the pads connect
in a different order - which is exactly the problem this launcher solves.

Three jobs:
    1. load_template()  - reuse Player 1's SDL mapping as the default profile
    2. load_profiles()  - discover Eden input profiles (config/input/*.ini)
    3. write_input()    - rewrite the player_N_* keys for a launch

Core never looks inside any of this; profile payloads are opaque to it.
"""

import glob
import os
import shutil

from Core.Log import log

from .Ini import IniFile, quote, unquote

SECTION = "Controls"
SYSTEM_SECTION = "System"
UI_SECTION = "UI"
APPLET_SECTION = "LibraryApplet"

# How a build turns off the controller applet (see write_input):
#   "ui"    [UI] disableControllerApplet (UISettings::controller_applet_disabled),
#           older Eden builds (still in September 2026)
#   "mode"  [LibraryApplet] controller_applet_mode = Disabled, newer Eden and
#           Eglantine (the UI option was removed)
APPLET_UI = "ui"
APPLET_MODE = "mode"
# Settings::AppletMode (common/settings_enums.h): HLE = 0, LLE = 1, Disabled = 2
APPLET_MODE_HLE = "0"
APPLET_MODE_DISABLED = "2"

# Settings::ConsoleMode (common/settings_enums.h): Handheld = 0, Docked = 1
CONSOLE_DOCKED = 1
MAX_PLAYERS = 8
# Built-in profiles, in selector order. The first is the default.
XBOX_PROFILE = "Xbox"          # A=A, B=B, X=X, Y=Y (by the label printed on the pad)
NINTENDO_PROFILE = "Nintendo"  # by position, like Eden's auto-map (Xbox B = Switch A)
DEFAULT_PROFILE = XBOX_PROFILE

# A built-in profile carries its face-button layout under this key. The four
# face buttons are then written from the pad's own SDL bindings at launch,
# never derived from the template: Eden saves qt-config.ini again on exit, so
# the template may already be in either layout.
LAYOUT_KEY = "@layout"

# Switch face button -> physical position on the pad
LAYOUTS = {
    "xbox":     {"button_a": "south", "button_b": "east", "button_x": "west", "button_y": "north"},
    "nintendo": {"button_a": "east", "button_b": "south", "button_x": "north", "button_y": "west"},
}

# Raw button indices of SDL's XInput driver, when SDL cannot report bindings
XINPUT_FACE_BUTTONS = {"south": 0, "east": 1, "west": 2, "north": 3}

# Settings::ControllerType::ProController
PRO_CONTROLLER = 0

# common/settings_input.cpp - NativeButton / NativeAnalog / NativeMotion::mapping
BUTTONS = (
    "button_a", "button_b", "button_x", "button_y", "button_lstick",
    "button_rstick", "button_l", "button_r", "button_zl", "button_zr",
    "button_plus", "button_minus", "button_dleft", "button_dup", "button_dright",
    "button_ddown", "button_slleft", "button_srleft", "button_home", "button_screenshot",
    "button_slright", "button_srright",
)
ANALOGS = ("lstick", "rstick")
MOTIONS = ("motionleft", "motionright")
MAPPING_KEYS = BUTTONS + ANALOGS + MOTIONS


# ============================================================================
# PARAM PACKAGES  (common/param_package.cpp)
# ============================================================================
def parse_params(text):
    """"a:1,b:2" -> [["a", "1"], ["b", "2"]], order preserved."""
    pairs = []
    for part in text.split(","):
        if not part:
            continue
        key, _, value = part.partition(":")
        pairs.append([key, value])
    return pairs


def serialize_params(pairs):
    return ",".join(f"{k}:{v}" for k, v in pairs)


def build_params(**values):
    """
    Serialize like Common::ParamPackage, whose std::map keeps keys sorted.
    Used only for the built-in fallback mapping.
    """
    return ",".join(f"{k}:{values[k]}" for k in sorted(values))


def retarget(param_text, guid, port):
    """
    Point one SDL binding at a different physical pad.

    Only "engine:sdl" bindings are touched: keyboard, mouse, UDP (cemuhook)
    or TAS bindings do not belong to a pad and are returned unchanged.
    "guid2" (the second half of a dual Joy-Con pair) collapses onto the same
    pad, since a launcher slot is always a single controller.
    """
    pairs = parse_params(param_text)
    if ["engine", "sdl"] not in pairs:
        return param_text
    for pair in pairs:
        if pair[0] in ("guid", "guid2"):
            pair[1] = guid
        elif pair[0] == "port":
            pair[1] = str(port)
    return serialize_params(pairs)


def is_sdl_mapping(mapping):
    return any(["engine", "sdl"] in parse_params(v) for v in mapping.values())


# ============================================================================
# GUID FORMATTING
# ============================================================================
def eden_guid(raw_hex):
    """
    Convert SDL's raw 32-char GUID string into Eden's pad GUID.

    SDLDriver's GetGUID() copies the 16 GUID bytes and zeroes bytes 2..3
    (the CRC of the device name), then Common::UUID::RawString() prints them
    as lowercase hex in byte order. Same rule for SDL2 and SDL3 builds.
    """
    raw_hex = raw_hex.lower()
    if len(raw_hex) < 32:
        return raw_hex
    return raw_hex[:4] + "0000" + raw_hex[8:32]


def guid_device(guid):
    """
    Vendor and product IDs inside a GUID (SDL layout: bus 0-3, crc 4-7,
    vendor 8-11, product 16-19, all little-endian hex).
    """
    return guid[8:12], guid[16:20]


def guids_in(values):
    """Every SDL pad GUID referenced by a set of bindings."""
    found = set()
    for value in values:
        pairs = parse_params(unquote(value))
        if ["engine", "sdl"] not in pairs:
            continue
        for key, guid in pairs:
            if key in ("guid", "guid2") and len(guid) == 32:
                found.add(guid.lower())
    return found


def reconcile_guid(guid, known):
    """
    Prefer the GUID Eden itself recorded for this controller model.

    The GUID also encodes which SDL driver (XInput, RawInput, WGI, HIDAPI)
    and which device version SDL saw. If the launcher's SDL ends up with a
    different one than Eden's, the bindings it writes would match nothing:
    the pads go dead and games open the controller applet. When exactly one
    GUID Eden already uses has the same vendor and product, that one wins.
    """
    if not known or guid in known:
        return guid
    same_model = {k for k in known if guid_device(k) == guid_device(guid)}
    if len(same_model) == 1:
        eden = same_model.pop()
        log("WARNING", "Launcher and Eden see different GUIDs for the same controller model - using Eden's",
            f"{guid} -> {eden}")
        return eden
    return guid


def enumerate_pads(hardware, known_guids=None):
    """
    Attach Eden's (guid, port) to every pad of a fresh SDL scan.

    Port numbering mirrors SDLDriver::InitJoystick: the n-th pad seen with a
    given GUID gets port n. It counts across every connected pad, not only
    the assigned ones.

    Args:
        known_guids (set[str]): GUIDs found in Eden's own bindings, used to
                                correct a launcher/Eden GUID mismatch.

    Returns:
        list[dict]: {"path", "name", "guid", "port", "face_buttons"} in
                    enumeration order.
    """
    counters = {}
    pads = []
    for hw in hardware:
        guid = reconcile_guid(eden_guid(hw["guid"]), known_guids)
        port = counters.get(guid, 0)
        counters[guid] = port + 1
        pads.append({"path": hw["path"], "name": hw["name"], "guid": guid, "port": port,
                     "face_buttons": hw.get("face_buttons")})
    return pads


# ============================================================================
# FALLBACK MAPPING
# ============================================================================
def fallback_template(guid="0" * 32, port=0):
    """
    Built-in mapping for an XInput (Xbox 360 / Xbox One) pad on Windows, used
    only when Player 1 in qt-config.ini has no SDL mapping to copy.

    Raw joystick indices of SDL's XInput driver: buttons A B X Y LB RB Back
    Start LS RS Guide = 0..10, axes LX LY LT RX RY RT = 0..5, D-pad = hat 0.
    Like Eden's auto-map, Switch buttons follow the physical position
    (Switch A = east = Xbox B).

    Other drivers number their inputs differently, which is why mapping
    Player 1 once inside Eden is the recommended setup.
    """
    common = {"engine": "sdl", "guid": guid, "port": port}

    def button(index):
        return build_params(button=index, **common)

    def hat(direction):
        return build_params(hat=0, direction=direction, **common)

    def trigger(axis):
        return build_params(axis=axis, threshold="0.5", invert="+", **common)

    def stick(axis_x, axis_y):
        return build_params(axis_x=axis_x, axis_y=axis_y, deadzone="0.150000",
                            range="1.000000", offset_x="0.000000", offset_y="0.000000",
                            invert_x="+", invert_y="+", **common)

    motion = build_params(motion=0, **common)

    return {
        "button_a": button(1), "button_b": button(0),
        "button_x": button(3), "button_y": button(2),
        "button_lstick": button(8), "button_rstick": button(9),
        "button_l": button(4), "button_r": button(5),
        "button_zl": trigger(2), "button_zr": trigger(5),
        "button_plus": button(7), "button_minus": button(6),
        "button_dleft": hat("left"), "button_dup": hat("up"),
        "button_dright": hat("right"), "button_ddown": hat("down"),
        "button_slleft": button(4), "button_srleft": button(5),
        "button_home": button(10), "button_screenshot": "[empty]",
        "button_slright": button(4), "button_srright": button(5),
        "lstick": stick(0, 1), "rstick": stick(3, 4),
        "motionleft": motion, "motionright": motion,
    }


# ============================================================================
# TEMPLATE
# ============================================================================
def _read_mapping(items, prefix):
    """
    Collect one player's (or one profile's) bindings.

    A key whose "\\default" flag is true is ignored by Eden in favour of its
    keyboard default, so it is not part of the user's mapping.
    """
    mapping = {}
    for key in MAPPING_KEYS:
        full = prefix + key
        if items.get(full + "\\default", "true").strip().lower() == "true":
            continue
        if full in items:
            mapping[key] = unquote(items[full])
    return mapping


def load_template(ini):
    """
    Build the default profile from Player 1 of qt-config.ini.

    Reuses Player 1's bindings when they point at an SDL pad, so the user's
    own button layout, deadzones and motion settings survive. Otherwise the
    built-in XInput fallback is used.
    """
    items = ini.items(SECTION) if ini else {}
    mapping = _read_mapping(items, "player_0_")
    if mapping and is_sdl_mapping(mapping):
        log("INFO", "Default profile", "Player 1 mapping from qt-config.ini")
        return mapping

    log("WARNING", "Player 1 has no SDL mapping in qt-config.ini - using the built-in XInput layout")
    return fallback_template()


# ============================================================================
# PROFILES
# ============================================================================
def load_profiles(profiles_dir, template):
    """
    Load Eden input profiles (<config>/input/*.ini).

    Profiles are saved from Eden's Controls dialog; their [Controls] section
    holds the same keys as qt-config.ini without the "player_N_" prefix.
    Only SDL profiles are offered, since the launcher assigns physical pads.

    The two built-in profiles come first. Both take sticks, shoulders,
    D-pad, deadzones and motion from `template` (Player 1's mapping); their
    A/B/X/Y are set at launch from each pad's SDL bindings:
        "Xbox"      every button does what its Xbox label says (default)
        "Nintendo"  by position, like Eden's auto-map
    A profile file with the same name as a built-in one replaces it.

    Returns:
        dict: {"display name": mapping dict}, default first.
    """
    profiles = {
        XBOX_PROFILE: {**template, LAYOUT_KEY: "xbox"},
        NINTENDO_PROFILE: {**template, LAYOUT_KEY: "nintendo"},
    }

    if os.path.isdir(profiles_dir):
        for filepath in sorted(glob.glob(os.path.join(profiles_dir, "*.ini"))):
            name = os.path.splitext(os.path.basename(filepath))[0]
            try:
                mapping = _read_mapping(IniFile.load(filepath).items(SECTION), "")
            except Exception as e:
                log("WARNING", "Skipping unreadable profile", filepath)
                log("EXCEPTION", "Profile load exception", e)
                continue
            if not is_sdl_mapping(mapping):
                log("INFO", "Skipping non-SDL profile", name)
                continue
            # Keys the profile does not set fall back to the default layout
            profiles[name] = {**template, **mapping}

    log("INFO", "Profiles loaded", str(len(profiles)))
    return profiles


# ============================================================================
# WRITING THE LAUNCH CONFIG
# ============================================================================
def _bool(value):
    return "true" if value else "false"


def build_player_values(assignments, hardware, profiles, known_guids=None):
    """
    Compute every [Controls] key the launch needs to change.

    Players are packed in assignment order (Player 1, 2, ...). Slots beyond
    the assigned ones are disconnected so a stale mapping can never grab a
    pad. Unrelated keys (vibration, colors, hotkeys ...) are left alone.

    Returns:
        dict: {ini key: raw ini value}
    """
    if known_guids is None:
        known_guids = set()
        for profile in profiles.values():
            known_guids |= guids_in(profile.values())
    pads = enumerate_pads(hardware, known_guids)
    for pad in pads:
        log("INFO", "Controller", f"{pad['name']} | guid {pad['guid']} port {pad['port']} | {pad['path']}")
    values = {}
    player = 0

    for assignment in assignments:
        if player >= MAX_PLAYERS:
            break
        pad = next((p for p in pads if p["path"] == assignment["path"]), None)
        if not pad:
            log("WARNING", "Assigned controller vanished before launch", assignment["name"])
            continue

        profile = profiles.get(assignment["profile_key"]) or profiles[DEFAULT_PROFILE]
        log("INFO", f"Saving -> Player {player + 1} | {pad['name']} | "
                    f"guid {pad['guid']} port {pad['port']} | Profile: {assignment['profile_key']}")

        prefix = f"player_{player}_"
        values[prefix + "connected\\default"] = _bool(player == 0)
        values[prefix + "connected"] = "true"
        values[prefix + "type\\default"] = "true"
        values[prefix + "type"] = str(PRO_CONTROLLER)
        for key in MAPPING_KEYS:
            if key not in profile:
                continue
            values[prefix + key + "\\default"] = "false"
            values[prefix + key] = quote(retarget(profile[key], pad["guid"], pad["port"]))

        layout = LAYOUTS.get(profile.get(LAYOUT_KEY))
        if layout:
            face = pad["face_buttons"] or XINPUT_FACE_BUTTONS
            if not pad["face_buttons"]:
                log("WARNING", "SDL did not report face buttons, assuming XInput order", pad["name"])
            for key, position in layout.items():
                values[prefix + key + "\\default"] = "false"
                values[prefix + key] = quote(build_params(
                    button=face[position], engine="sdl", guid=pad["guid"], port=pad["port"]))
            log("INFO", f"Player {player + 1} face buttons", ", ".join(
                f"{key[-1].upper()}=raw {face[position]}" for key, position in layout.items()))
        player += 1

    for unused in range(player, MAX_PLAYERS):
        prefix = f"player_{unused}_"
        # The built-in default is "connected" for Player 1 only
        values[prefix + "connected\\default"] = _bool(unused != 0)
        values[prefix + "connected"] = "false"

    return values, player


def docked_values():
    """[System] keys that put Eden in docked (TV) mode, the built-in default."""
    return {
        "use_docked_mode\\default": "true",
        "use_docked_mode": str(CONSOLE_DOCKED),
    }


def controller_applet_values(disabled):
    """
    [UI] keys for UISettings::controller_applet_disabled ("disableControllerApplet",
    default false). Disabled, a game's "connect your controllers" request is
    answered at once with the current players instead of opening Eden's
    controller dialog, which cannot be used with a gamepad.
    """
    return {
        "disableControllerApplet\\default": "false" if disabled else "true",
        "disableControllerApplet": "true" if disabled else "false",
    }


# Settings::ConfirmStop (common/settings_enums.h): Ask_Always = 0,
# Ask_Based_On_Game = 1, Ask_Never = 2
CONFIRM_STOP_NEVER = "2"


def confirm_stop_values():
    """
    [UI] keys for UISettings::confirm_before_stopping ("confirmStop", default
    Ask_Always) set to Ask_Never: closing the emulator's window then stops
    the game and exits instead of opening an "Are you sure?" dialog that a
    gamepad cannot answer - which is what lets the launcher close it cleanly.
    """
    return {
        "confirmStop\\default": "false",
        "confirmStop": CONFIRM_STOP_NEVER,
    }


def pause_in_background_values():
    """
    [UI] keys for UISettings::pause_when_in_background, default false: the
    game pauses while another window has the keyboard - the launcher's close
    menu - and goes on when Eden's gets it back (OnAppFocusStateChanged).
    """
    return {
        "pauseWhenInBackground\\default": "false",
        "pauseWhenInBackground": "true",
    }


def custom_input_titles(config_dir):
    """
    Title IDs of the games whose per-game configuration (config/custom/
    <TITLEID>.ini) carries its own input profile: Config::ReadPlayerValues
    uses the global players - the ones the launcher writes - only while
    player_N_profile_name is empty, so for these games the launcher's
    assignment is ignored.

    Returns:
        set[str]: upper-case title IDs.
    """
    folder = os.path.join(config_dir, "custom")
    titles = set()
    try:
        names = os.listdir(folder)
    except OSError:
        return titles
    for name in names:
        stem, extension = os.path.splitext(name)
        if extension.lower() != ".ini" or len(stem) != 16:
            continue
        try:
            items = IniFile.load(os.path.join(folder, name)).items(SECTION)
        except Exception:
            continue
        for key, value in items.items():
            if key.endswith("_profile_name") and "\\" not in key and unquote(value).strip():
                titles.add(stem.upper())
                break
    return titles


ORIGINAL_SUFFIX = ".before-EdenLauncher"


def keep_original(config_file):
    """
    Copy qt-config.ini to qt-config.ini.before-EdenLauncher the first time
    the launcher changes it, so Eden's own settings can always be compared
    or restored by hand. Never overwritten afterwards.
    """
    backup = config_file + ORIGINAL_SUFFIX
    if os.path.exists(backup) or not os.path.isfile(config_file):
        return
    try:
        shutil.copy2(config_file, backup)
        log("INFO", "Original qt-config.ini kept", backup)
    except OSError as e:
        log("WARNING", "Could not copy the original qt-config.ini", e)


def controller_applet_mode_values(disabled, current):
    """
    [LibraryApplet] keys for Settings::controller_applet_mode, on builds
    that have no [UI] option any more.

    Turning the applet back on only undoes the launcher's own "Disabled":
    a user's choice of HLE or LLE is left alone.

    Args:
        current (str): the value in qt-config.ini now ("" if absent).
    """
    if disabled:
        return {
            "controller_applet_mode\\default": "false",
            "controller_applet_mode": APPLET_MODE_DISABLED,
        }
    if current == APPLET_MODE_DISABLED:
        return {
            "controller_applet_mode\\default": "true",
            "controller_applet_mode": APPLET_MODE_HLE,
        }
    return {}


def write_input(config_file, assignments, hardware, profiles, force_docked=False,
                disable_controller_applet=None, applet_scheme=APPLET_UI, never_confirm_stop=False,
                pause_in_background=False):
    """
    Rewrite the player_N_* keys of qt-config.ini for this launch.

    Only those keys are replaced - every other line of the user's settings
    is preserved as-is.

    Args:
        force_docked (bool): Also switch Eden to docked (TV) mode, which games
                             need to accept more than one controller.
        disable_controller_applet (bool | None): Set Eden's "Disable controller
                             applet" option; None leaves it untouched.
        applet_scheme (str): APPLET_UI or APPLET_MODE - which setting this
                             build reads (Eden.applet_scheme() finds out).
        never_confirm_stop (bool): Also turn off the "are you sure you want
                             to close?" dialog (confirm_stop_values).
        pause_in_background (bool): Also make Eden pause the game while its
                             window is not in front (pause_in_background_values).
    """
    if not assignments:
        log("INFO", "No controllers assigned - leaving qt-config.ini untouched")
        return

    try:
        ini = IniFile.load(config_file) if os.path.exists(config_file) else IniFile()
    except Exception as e:
        log("EXCEPTION", "Could not read qt-config.ini, Eden will use the old config", e)
        return

    # GUIDs Eden recorded itself: every SDL binding already in [Controls]
    # (players, including ones mapped in Eden's dialog or controller applet)
    # plus those in the profiles
    known = guids_in(ini.items(SECTION).values())
    for profile in profiles.values():
        known |= guids_in(profile.values())

    values, written = build_player_values(assignments, hardware, profiles, known)
    if written == 0:
        log("WARNING", "No assigned controller is connected - leaving qt-config.ini untouched")
        return

    ini.set_many(SECTION, values)
    if force_docked:
        ini.set_many(SYSTEM_SECTION, docked_values())
        log("INFO", "Console mode", "docked (TV)")
    if disable_controller_applet is not None:
        if applet_scheme == APPLET_MODE:
            current = unquote(ini.items(APPLET_SECTION).get("controller_applet_mode", "")).strip()
            values = controller_applet_mode_values(disable_controller_applet, current)
            if values:
                ini.set_many(APPLET_SECTION, values)
        else:
            ini.set_many(UI_SECTION, controller_applet_values(disable_controller_applet))
        log("INFO", "Controller applet", ("disabled" if disable_controller_applet else "enabled")
            + f" ({applet_scheme})")
    if never_confirm_stop:
        ini.set_many(UI_SECTION, confirm_stop_values())
    if pause_in_background:
        ini.set_many(UI_SECTION, pause_in_background_values())
    keep_original(config_file)
    try:
        os.makedirs(os.path.dirname(config_file), exist_ok=True)
        ini.save(config_file)
        log("INFO", "qt-config.ini updated", f"{written} player(s)")
    except Exception as e:
        log("EXCEPTION", "Config write failed, Eden will use the old config", e)
