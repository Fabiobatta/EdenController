"""
Core/AppLaunch.py
Starting and closing the emulator: the launch screen and the game loading
behind it, the emulator's dialogs, the close menu, writing the controller
configuration (a part of LauncherApp, see Core/App.py).

Eden pauses the game by itself while the launcher is in front of it
(Eden/Config.pause_in_background_values), so every screen shown over a game
goes through _cover_game() and _uncover_game(): they take the front, give
it back, and keep the time in between out of the play time.
"""

import os
import sys
import time

from .Backup import backup_saves
from .I18n import t
from .Log import log
from .Process import (answer_dialog, bring_to_front, find_dialogs, foreground_owner, game_shown, launch,
                      request_close, take_front)
from .Ui import COLOR, SPLASH_EXIT_MS, player_color, split_layout, split_mode
from .AppShared import (CLOSE_ASK_AGAIN_S, CLOSE_TIMEOUT_S, INSTANT_EXIT_S, LOADING_MAX_S, LOADING_POLL_S,
                        PADS_GONE_S, QUICK_EXIT_S, RELEASE_MAX_S, SPLASH_LAUNCH_MS, SPLASH_MS)


class LaunchMixin:

    # ========================================================================
    # PROCESS MANAGEMENT
    # ========================================================================
    def quit(self):
        self.emu.cleanup()
        self.root.destroy()

    def on_host_close(self):
        """
        The launcher's window was asked to close: "Quit app" in Moonlight
        (Sunshine and Vibeshine send WM_CLOSE to every window of the app and
        end what is left after 10 seconds), or Alt+F4. The emulator dies with
        the launcher, so let it close first, then note the play time and go.
        """
        if self._leaving:
            return
        self._leaving = True
        log("INFO", "Asked to close", "waiting for the emulator" if self.process else "nothing is running")
        if not self.process:
            self._exit_launcher()
        elif self.closing:
            self.closing["then"] = self._exit_launcher
        else:
            self._close_emulator(self._exit_launcher, asked=True)

    def _close_emulator(self, then, asked=False):
        """
        Close the running emulator the gentle way - the same as its window's
        X button, so it stops the game and saves its settings - and call
        then() once it is gone. It gets CLOSE_TIMEOUT_S; an emulator that is
        frozen (or asks for confirmation) is killed after that.

        Args:
            asked (bool): the host is probably closing it already: only ask
                          if it is still there a little later.
        """
        self.ui.close_alert()
        self._resuming = None
        if not self.process:
            then()
            return
        name = (self.running_emu or self.emu).display_name
        now = time.monotonic()
        if asked:
            self.closing = {"deadline": now + CLOSE_TIMEOUT_S, "then": then, "ask_at": now + CLOSE_ASK_AGAIN_S}
        elif request_close(self.process):
            log("INFO", f"{name} asked to close")
            self.closing = {"deadline": now + CLOSE_TIMEOUT_S, "then": then}
            self.ui.show_toast(t("toast_closing", name=name), COLOR["ACCENT"])
        else:
            self.process.kill()
            log("INFO", f"{name} killed (no window to close)")
            self._closed(then)

    def _poll_closing(self):
        closing = self.closing
        if self.process and self.process.poll() is None:
            now = time.monotonic()
            if now >= closing.get("ask_at", float("inf")):
                del closing["ask_at"]
                request_close(self.process)
            if now < closing["deadline"]:
                return
            self.process.kill()
            log("WARNING", "The emulator did not close in time - killed")
        else:
            log("INFO", "The emulator closed by itself")
        self.closing = None
        self._closed(closing["then"])

    def _closed(self, then):
        self.process = None
        if self._loading or self.ui._splash is not None:
            self._end_loading()
        self._game_over()
        then()
        self.report_low_batteries()

    def _game_over(self):
        """However the game ended: play time, saves, sounds."""
        self.end_session()
        self._away_since = self._resuming = self._pads_gone = None
        self._had_pads = False
        if not self._leaving:
            self.sounds.resume()

    def kill_and_quit(self):
        """Close the emulator and exit the launcher (close menu -> Desktop)."""
        self._close_emulator(self._exit_launcher)

    def kill_and_restart(self):
        """Close the emulator and go back to the player cards (close menu -> Launcher)."""
        def restart():
            self.assignments = []           # fresh assignment
            self.show_players()
            self.root.deiconify()
        self._close_emulator(restart)

    def kill_and_pick(self):
        """Close the emulator and go back to the game grid, same players (close menu -> Another game)."""
        def pick():
            self.show_games()
            self.root.deiconify()
        self._close_emulator(pick)

    def _check_process(self):
        """React to the emulator exiting by itself."""
        code = self.process.poll()
        if code is None:
            return False
        emulator = self.running_emu or self.emu
        elapsed = time.monotonic() - self.launched_at
        self.process = None
        if self._loading or self.ui._splash is not None:
            self._end_loading()             # gone while loading: no launch screen left behind
        self._game_over()
        self.root.deiconify()
        log("INFO", f"{emulator.display_name} exited", f"code {code} after {elapsed:.0f} s")

        # Gone right after the launch: a game that did not start. Say so,
        # with what the emulator's own log says about it.
        failed = elapsed < QUICK_EXIT_S and (code != 0 or elapsed < INSTANT_EXIT_S)
        back_to_grid = bool(self.picker and self.games)
        if failed:
            errors = emulator.last_errors()
            log("WARNING", "The game did not start", " | ".join(errors) or "no errors in the emulator's log")
            self.sounds.play("error")
            self._alert_then = None if back_to_grid else self._exit_launcher
            self.ui.show_alert(
                "GAME_FAILED", name=emulator.display_name,
                text=t("alert_failed_text", name=emulator.display_name, seconds=max(1, int(elapsed))),
                lines=errors or [t("alert_failed_no_errors", name=emulator.display_name)])
        if back_to_grid:
            # Picked from the game grid: offer it again, same players
            self.show_games()
            self.report_low_batteries()
        elif not failed:
            self._exit_launcher()           # emulator closed normally
        return False

    def _exit_launcher(self):
        """The process ends once the saves being backed up are written (Core/Backup.Worker)."""
        self.emu.cleanup()
        self.root.withdraw()
        self.root.quit()
        sys.exit()

    def _close_failed_alert(self):
        then, self._alert_then = self._alert_then, None
        self.ui.close_alert()
        if then:
            then()

    # ========================================================================
    # OVER A RUNNING GAME
    # ========================================================================
    def _cover_game(self):
        """The launcher in front of the game, which pauses."""
        self.root.deiconify()
        try:
            take_front(int(self.root.wm_frame(), 16))
        except ValueError:
            pass
        if self._away_since is None:
            self._away_since = time.monotonic()

    def _uncover_game(self, front=True):
        """
        The game goes on: the front goes back to the emulator (front=False:
        to one of its dialogs, by the caller). While the game loads, the
        launch screen stays over it.
        """
        if self._away_since is not None:
            away, self._away_since = time.monotonic() - self._away_since, None
            if self.session:
                self.session["away"] += away
            if self._loading:
                self._loading["since"] += away
        if front:
            bring_to_front(self.process)        # first, while the launcher may still hand the front over
        if not self._loading:
            self.root.withdraw()

    def _open_close_menu(self):
        """The kill combo: close menu over the paused game."""
        self._cover_game()
        self._held, self._held_next = None, 0.0
        buttons = [("a", "alert_kill_launcher")]
        if self.picker and self.games:
            buttons.append(("x", "alert_kill_games"))
        buttons += [("y", "alert_kill_desktop"), ("b", "alert_kill_cancel")]
        self.ui.show_alert("KILL_CONFIRM", buttons=tuple(buttons),
                           name=(self.running_emu or self.emu).display_name)

    def _resume_game(self):
        """Back to the game once every button is released: the press that closes the menu is not for it."""
        if self._resuming is None:
            self._resuming = time.monotonic() + RELEASE_MAX_S

    def _finish_resume(self, now):
        if now < self._resuming and any(self.held_buttons(pad["ctrl"]) for pad in self.pads.values()):
            return
        self._resuming = None
        self.ui.close_alert()
        self._uncover_game()

    def _watch_pads(self, now):
        """
        Every controller gone during a game: the stream dropped, or they all
        fell asleep. Pause until somebody is back.
        """
        if self.pads:
            self._had_pads, self._pads_gone = True, None
        elif self._had_pads and self.assignments:
            if self._pads_gone is None:
                self._pads_gone = now
            elif now - self._pads_gone >= PADS_GONE_S:
                log("INFO", "Every controller is gone - the game waits")
                self._had_pads, self._pads_gone = False, None
                self._cover_game()
                self._held = None
                self.ui.show_alert("RECONNECT", name=(self.running_emu or self.emu).display_name)

    def _watch_front(self):
        """
        Nothing of the launcher is meant to be over the game: the emulator
        must have the front, or it stays paused. Another program that took
        it is left alone (the close menu gives it back).
        """
        if foreground_owner(self.process) in ("launcher", "nobody"):
            bring_to_front(self.process)

    # ========================================================================
    # THE EMULATOR'S DIALOGS
    # ========================================================================
    def _watch_dialogs(self):
        """
        A dialog of the emulator (Eden's "Game Requires Firmware", an error)
        waits for a mouse click: show it over the launcher and let the
        players answer it with A (OK) or B (Cancel).
        """
        emulator = self.running_emu or self.emu
        dialogs = [d for d in find_dialogs(self.process, emulator.window_names()) if d[0] not in self._dialogs_seen]
        if not dialogs:
            return
        hwnd, title = dialogs[0]
        self._dialogs_seen.add(hwnd)
        self._dialog = (hwnd, title)
        log("INFO", f"{emulator.display_name} opened a dialog", title)
        self._cover_game()
        self.ui.show_alert("EMU_DIALOG", name=emulator.display_name, lines=[f"«{title}»"])

    def _answer_dialog(self, accept):
        dialog, self._dialog = self._dialog, None
        self.ui.close_alert()
        if self.process:
            self._uncover_game(front=False)
        if dialog:
            answer_dialog(dialog[0], accept)
            log("INFO", "Dialog answered", f"{'OK' if accept else 'Cancel'}: {dialog[1]}")

    def launch_game(self, game, from_roulette=False, firmware_checked=False):
        """Show who plays where for a moment, then start the game."""
        log("INFO", "Game selected", game["path"])
        self.roulette.close()
        self.menu.close()
        if game.get("nx2") and not self.emulator_for(game).supports_nx2():
            # Eden cannot boot a Switch 2 game: say which emulator it needs instead of failing
            log("WARNING", "No Switch 2 emulator for", game["title"])
            self.sounds.play("error")
            self._alert_then = None
            self.ui.show_alert("GAME_FAILED", title=t("nx2_missing_title"), text=t("nx2_missing_text"),
                               lines=[game["title"]])
            return
        if not firmware_checked and self.emulator_for(game).needs_firmware(game):
            # Eden would stop at a mouse-only "Game Requires Firmware" dialog
            name = self.emulator_for(game).display_name
            self.sounds.play("error")
            self.confirm(t("fw_title"), t("fw_text", game=game["title"], name=name),
                         lambda: self.launch_game(game, from_roulette, firmware_checked=True),
                         buttons=(("a", "fw_anyway"), ("b", "alert_back")))
            return
        self.sounds.play("launch")
        self._mode_before_splash = "PLAYERS" if self.mode == "PLAYERS" else "GAMES"
        self.mode = "SPLASH"
        self.update_hints()
        self.back_up(game)                  # usually nothing to do: it was done when the game last closed
        if not self.ui.animations:
            self._launch_now(game, from_roulette)
            return
        emulator = self.emulator_for(game)
        players = [player_color(i) for i in range(len(self.assignments))]
        icons = [self.avatar_of(i) for i in range(len(self.assignments))]
        mode = split_mode(game, ((self.emu.settings.state or {}).get("split") or {}).get(self.game_key(game)))
        self.ui.set_backdrop(game)
        self.ui.show_splash(game, players, split_layout(len(players), mode),
                            emulator.display_name if len(self.emu.variants) > 1 else None,
                            icons=icons, starting=emulator.display_name)
        if self.ui.splash_waits:
            self.ui.splash_ms = SPLASH_LAUNCH_MS    # the screen stays: the cover goes only when the game shows
            self._splash_job = self.root.after(SPLASH_LAUNCH_MS, self._launch_now, game, from_roulette)
        else:
            self.ui.splash_ms = SPLASH_MS
            self._splash_job = self.root.after(SPLASH_MS, self._launch_now, game, from_roulette)
            self._exit_job = self.root.after(SPLASH_MS - SPLASH_EXIT_MS, self._splash_exit)

    def _splash_exit(self):
        self._exit_job = None
        self.ui.splash_exit()

    def cancel_splash(self):
        """B on the "let's go" screen: do not start after all."""
        if self._splash_job:
            self.root.after_cancel(self._splash_job)
            self._splash_job = None
        if self._exit_job:
            self.root.after_cancel(self._exit_job)
            self._exit_job = None
        self.ui.hide_splash()
        self.sounds.play("back")
        if self._mode_before_splash == "PLAYERS":
            self.show_players()
        else:
            self.show_games()

    def back_up(self, game):
        """Zip the game's saves if they changed, on the background thread."""
        if self.backup_keep <= 0:
            return
        emulator, keep = self.emulator_for(game), self.backup_keep

        def work():
            root, folders = emulator.save_folders(game)
            return backup_saves(game, root, folders, self.backup_dir, keep, strict=True)

        def done(_path, error):
            if error:
                self._backup_error = str(error)     # told once the launcher is on screen
        self.saves.submit(work, done)

    def _launch_now(self, game, from_roulette=False):
        """Start the game - once its saves are backed up: the emulator is about to change them."""
        if self.saves.busy:
            self._splash_job = self.root.after(30, self._launch_now, game, from_roulette)
            return
        self._splash_job = None
        emulator = self.emulator_for(game)
        self.mode = "GAMES"
        waits = self.ui.splash_waits and self.ui._splash is not None and self.ui.animations
        if not self.force_launch(emulator.game_command(game["path"]), emulator, keep_splash=waits):
            return
        self.start_session(game, from_roulette)
        if not self._loading:
            self.ui.hide_splash()

    # ------------------------------------------------------------------
    # The launch screen over the emulator until the game is on screen
    # ------------------------------------------------------------------
    def _watch_loading(self, now):
        loading = self._loading
        if now < loading["next"]:
            return
        loading["next"] = now + LOADING_POLL_S
        if game_shown(self.process):
            log("INFO", "The game is on screen", f"after {now - loading['since']:.1f} s")
            self._reveal_game()
        elif now - loading["since"] > LOADING_MAX_S:
            log("WARNING", "The game did not show in time - showing the emulator anyway")
            self._reveal_game()

    def _reveal_game(self):
        """The game drew its first frame: the cover sinks into the dark, then the emulator is in front."""
        self._loading = None
        self.ui.splash_exit()
        self.root.after(SPLASH_EXIT_MS + 40, self._step_aside)

    def _step_aside(self):
        if not self.process or self._loading:
            return
        # The emulator first, while the launcher is still the foreground window: Windows lets
        # only the foreground program hand the front to another one
        bring_to_front(self.process)
        self._end_loading()
        self.root.withdraw()

    def _end_loading(self):
        """The launch screen is no longer kept over the emulator."""
        self._loading = None
        try:
            self.root.attributes("-topmost", False)
        except Exception:
            pass
        self.ui.hide_splash()

    def resume_last_game(self, instance_id):
        """Y on the player cards: straight back into the last game."""
        last = self._last_game() if self.picker and self.games_loaded else None
        if not last:
            return
        if not self.assignments:
            self.assign_player(instance_id)     # whoever pressed Y plays
        self.launch_game(last)

    # ========================================================================
    # CONFIG GENERATION & LAUNCH
    # ========================================================================
    def scan_hardware(self):
        """
        Fresh SDL enumeration performed immediately before writing the config.

        Critical: the subsystem is torn down and re-initialized so the pads are
        enumerated in the same OS order the emulator itself will see.

        Returns:
            list[dict]: [{"path", "guid", "name", "face_buttons"}, ...] in
                        enumeration order. "guid" is the raw 32-char SDL hex
                        string; turning it into an emulator-specific id is the
                        emulator's job. "face_buttons" is SDLManager.face_buttons().
        """
        sdl = self.sdl

        # Path-less pads keep their keys across the re-initialisation
        previous = {}
        for instance_id in self._pad_order:
            pad = self.pads[instance_id]
            if not pad["raw_path"]:
                previous.setdefault(pad["guid"], []).append(pad["path"])

        # Close all existing controller handles; sync_pads() reopens them later
        for pad in self.pads.values():
            sdl.SDL_GameControllerClose(pad["ctrl"])
        self.pads.clear()
        self._pad_order = []
        self._not_gamepads.clear()

        # Reinitialize SDL2/SDL3 for fresh enumeration
        sdl.SDL_QuitSubSystem(sdl.SDL_INIT_JOYSTICK | sdl.SDL_INIT_GAMECONTROLLER)
        sdl.SDL_Init()

        pads, order = {}, []
        for open_id, instance_id in sdl.SDL_GetJoystickInstanceIDs():
            if not sdl.SDL_IsGameController(open_id):
                continue
            ctrl = sdl.SDL_GameControllerOpen(open_id)
            if not ctrl:
                continue
            pads[instance_id] = self._describe(ctrl)
            order.append(instance_id)
        self._assign_keys(pads, order, previous)
        carried = {}
        for instance_id in order:
            if not pads[instance_id]["raw_path"]:
                carried.setdefault(pads[instance_id]["guid"], []).append(pads[instance_id]["path"])
        self._carried_keys = carried            # for sync_pads() reopening them

        hardware = []
        for instance_id in order:
            pad = pads[instance_id]
            try:
                face = sdl.face_buttons(pad["ctrl"])
            except Exception as e:
                log("WARNING", "Could not read face button bindings", e)
                face = None
            hardware.append({"path": pad["path"], "guid": pad["guid"], "name": pad["name"],
                             "face_buttons": face})
            sdl.SDL_GameControllerClose(pad["ctrl"])
        return hardware

    def check_launch(self):
        """Validate assignment state before launching."""
        if len(self.assignments) == 0:
            self.ui.show_alert("LAUNCH")  # Warn about no controllers
        else:
            self.proceed()

    def proceed(self):
        """After the player cards: the game grid if there is one, else launch."""
        if self.picker:
            self.show_games()
        else:
            self.force_launch()

    def force_launch(self, cmd_args=None, emulator=None, keep_splash=False):
        """
        Write the controller configuration and start the emulator.

        Args:
            cmd_args (list[str] | None): Command line to run. Defaults to the
                emulator's command with this launcher's own arguments (e.g. a
                game path from Playnite) passed straight through.
            emulator (Emulator | None): one of self.emu.variants; the main
                emulator when not given.

        Returns:
            bool: False when it could not be started (the launcher says so).
        """
        emulator = emulator or self.emu
        if not os.path.exists(emulator.exe):
            log("ERROR", "Executable not found", emulator.exe)
            self._launch_failed(t("error_missing_title"), t("error_missing_text"), emulator.exe)
            return False
        emulator.ensure_ready(self.emu)
        playing = [a for a in self.assignments if not a.get("waiting")]
        if len(playing) < len(self.assignments):
            log("WARNING", "Starting without the players whose controller is still disconnected",
                ", ".join(f"P{i + 1}" for i, a in enumerate(self.assignments) if a.get("waiting")))
        if playing:
            self.emu.settings.save_state(last_players=self.seats_to_keep())
        emulator.write_input_config(playing, self.scan_hardware())

        if cmd_args is None:
            cmd_args = emulator.command(sys.argv)
        log("INFO", "Launching", str(cmd_args))
        if keep_splash:
            # The launch screen stays in front of the emulator while it loads the game
            self.root.attributes("-topmost", True)
            self.root.lift()
        else:
            self.root.withdraw()  # Hide launcher window
        self.ui.set_dim(False)

        try:
            self.process = launch(cmd_args, emulator.env or self.emu.env)
        except Exception as e:
            log("EXCEPTION", "Launch failed", e)
            self._launch_failed(t("error_launch_title"), t("error_launch_text", name=emulator.display_name), str(e))
            return False
        self.running_emu = emulator
        self.launched_at = time.monotonic()
        self._dialogs_seen = set()
        self._away_since = self._resuming = self._pads_gone = None
        self._had_pads = False
        if keep_splash:
            self._loading = {"since": self.launched_at, "next": 0.0}
            self.ui.splash_loading()
        self.sounds.suspend()
        return True

    def _launch_failed(self, title, text, detail):
        """Say why the emulator did not start, where a controller can answer; then back to the games."""
        self._end_loading()
        self.root.deiconify()
        self.sounds.play("error")
        back = bool(self.picker and self.games)
        self._alert_then = self._exit_launcher if self.has_game_args else None
        self.ui.show_alert("GAME_FAILED", title=title, text=text, lines=[detail])
        if back:
            self.show_games()
