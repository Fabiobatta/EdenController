"""
Core/AppShared.py
Constants and small helpers shared by LauncherApp's parts (Core/App*.py).
"""


MAX_PLAYERS = 8
POLL_INTERVAL_MS = 16

# Confirmation rumble: one pulse per player number
RUMBLE_STRENGTH = 0.75
RUMBLE_PULSE_MS = 160
RUMBLE_GAP_MS = 170

# Game grid navigation: first repeat after a short hold, then continuous
NAV_REPEAT_DELAY = 0.35
NAV_REPEAT_RATE = 0.07
STICK_THRESHOLD = 0.6

# Roulette feedback on every pad
TICK_RUMBLE = (0.25, 25)
WIN_RUMBLE = (0.8, 450)

SORT_MODES = ("recent", "az", "most")
ALERT_GUARD_S = 0.6         # dialogs ignore buttons this long after they open
MIN_SESSION_S = 10          # shorter runs (crash at boot...) are not play time
SPLASH_MS = 1700            # the "let's go" screen before a game starts (its last part: the exit)
SPLASH_LAUNCH_MS = 1100     # ...when it stays until the game is on screen: the emulator starts sooner
LOADING_POLL_S = 0.25       # how often the emulator's windows are looked at while the game loads
LOADING_MAX_S = 150         # the launch screen gives way after this long, loaded or not
CLOSE_TIMEOUT_S = 8.0       # the emulator gets this long to close by itself (Eden itself waits up to 5 s for
                            # a game that is saving; Sunshine / Vibeshine end the launcher after 10)
CLOSE_ASK_AGAIN_S = 1.2     # the host closing the launcher asks the emulator too: ask again only after this
SESSION_SAVE_S = 120        # play time is noted this often during a game, in case the PC goes off
PADS_GONE_S = 2.5           # in a game, every controller gone for this long: the stream dropped
RELEASE_MAX_S = 0.8         # back to the game once the buttons are released, at most this much later
SEAT_PULSE_DELAY_MS = 420   # swapping places: the pulses wait for the last of several quick presses
QUICK_EXIT_S = 20           # an emulator gone this soon after a launch...
INSTANT_EXIT_S = 5          # ...is reported if it failed, or closed sooner than this
IDLE_DIM_CHOICES = ("0", "2", "5", "10", "20")
MAX_LOOP_ERRORS_LOGGED = 5

# What the close menu reports as held (diagnostics for stuck buttons):
# (glyph, SDLManager button attribute), in display order
HELD_BUTTONS = (
    ("a", "SDL_CONTROLLER_BUTTON_A"), ("b", "SDL_CONTROLLER_BUTTON_B"),
    ("x", "SDL_CONTROLLER_BUTTON_X"), ("y", "SDL_CONTROLLER_BUTTON_Y"),
    ("lb", "SDL_CONTROLLER_BUTTON_LEFT_SHOULDER"), ("rb", "SDL_CONTROLLER_BUTTON_RIGHT_SHOULDER"),
    ("ls", "SDL_CONTROLLER_BUTTON_LEFT_STICK"), ("rs", "SDL_CONTROLLER_BUTTON_RIGHT_STICK"),
    ("back", "SDL_CONTROLLER_BUTTON_BACK"), ("start", "SDL_CONTROLLER_BUTTON_START"),
)
DPAD_BUTTONS = ("SDL_CONTROLLER_BUTTON_DPAD_UP", "SDL_CONTROLLER_BUTTON_DPAD_DOWN",
                "SDL_CONTROLLER_BUTTON_DPAD_LEFT", "SDL_CONTROLLER_BUTTON_DPAD_RIGHT")
TRIGGER_PRESSED = 0.5
HELD_POLL_S = 0.1
DIALOG_POLL_S = 0.5                # how often the emulator's windows are checked for a dialog
LOW_BATTERY = 15                   # % under which a player is told to charge their controller
BATTERY_POLL_S = 20.0              # controller batteries are read this often

# kill_combo button names -> button picture
COMBO_GLYPHS = {"select": "back", "up": "dpad", "down": "dpad", "left": "dpad", "right": "dpad"}


def match_reconnects(waiting, free_pads):
    """
    Which newly available pad takes which waiting player slot.

    A pad with the slot's old device path wins; otherwise the slot goes to a
    pad of the same model (GUID), the slot that has waited longest first.
    Identical virtual pads (Sunshine / Vibeshine) cannot be told apart, so
    for them "same model" is the best possible match.

    Args:
        waiting   (list[dict]): waiting assignments, oldest first ("path", "guid").
        free_pads (list[dict]): connected pads not used by any player ("path", "guid").

    Returns:
        list[tuple[dict, dict]]: (assignment, pad) pairs.
    """
    pairs, pads, slots = [], list(free_pads), list(waiting)
    for slot in list(slots):
        pad = next((p for p in pads if p["path"] == slot["path"]), None)
        if pad:
            pairs.append((slot, pad))
            pads.remove(pad)
            slots.remove(slot)
    for slot in slots:
        pad = next((p for p in pads if p["guid"] == slot.get("guid")), None)
        if pad:
            pairs.append((slot, pad))
            pads.remove(pad)
    return pairs


def match_last_players(last, pads):
    """
    Which connected pad takes which seat of the last session: the same
    device first, then the same model, then any other pad, in the order
    they connected.

    Args:
        last (list[dict]): the seats, Player 1 first ("path", "guid").
        pads (list[dict]): the connected pads ("path", "guid").

    Returns:
        list[dict | None]: a pad per seat, None when there is none left.
    """
    seats, left = [None] * len(last), list(pads)
    same = (lambda seat, pad: pad["path"] == seat.get("path") and pad["guid"] == seat.get("guid"),
            lambda seat, pad: pad["guid"] == seat.get("guid"),
            lambda seat, pad: True)
    for fits in same:
        for i, seat in enumerate(last):
            pad = next((p for p in left if fits(seat, p)), None) if seats[i] is None else None
            if pad:
                seats[i] = pad
                left.remove(pad)
    return seats


def _int(text, default):
    try:
        return int(str(text).strip())
    except ValueError:
        return default
