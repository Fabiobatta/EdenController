"""
Core/Backup.py
Save-data backups, taken when a game closes and checked again before it starts.

    <backup_dir>/<Game title> [<TITLEID>]/2026-09-28_21-04-10.zip

Each zip holds the save folders relative to the emulator's save root
(Emulator.save_folders), so restoring is "unzip into that folder". Only the
newest `keep` zips per game are kept, and nothing is written when the saves
have not changed since the newest zip: a fingerprint of every file (path,
size, modification time) is stored as the zip comment.

list_backups() and restore() are what a game's menu uses to put a backup
back from the launcher itself. A restore never leaves the saves half done:
the backup is unpacked and checked first, then swapped with the current
saves, which come back if anything goes wrong.

Zipping can take seconds, so the launcher does all of this through a
Worker: one background thread, one job after the other.
"""

import collections
import hashlib
import os
import shutil
import tempfile
import threading
import time
import zipfile

from .Art import safe_name
from .Log import log

FINGERPRINT_PREFIX = b"saves:"
RESTORE_PREFIX = ".restore-"      # temporary folder of a restore, inside the save root


def _files(root, folders):
    """[(absolute path, archive name)] for every file under folders, sorted."""
    found = []
    for folder in folders:
        for current, subdirs, files in os.walk(folder):
            subdirs.sort()
            for name in sorted(files):
                path = os.path.join(current, name)
                found.append((path, os.path.relpath(path, root).replace(os.sep, "/")))
    return found


def fingerprint(files):
    digest = hashlib.sha1()
    for path, arcname in files:
        stat = os.stat(path)
        digest.update(f"{arcname}|{stat.st_size}|{stat.st_mtime_ns}\n".encode("utf-8"))
    return FINGERPRINT_PREFIX + digest.hexdigest().encode("ascii")


def _existing(folder):
    try:
        return sorted(f for f in os.listdir(folder) if f.endswith(".zip"))
    except OSError:
        return []


def backup_folder(game, backup_dir):
    """The folder holding the backups of `game`."""
    name = safe_name(game["title"])
    if game.get("title_id"):
        name += f" [{game['title_id']}]"
    return os.path.join(backup_dir, name)


def list_backups(game, backup_dir):
    """
    The backups of `game`, newest first.

    Returns:
        list[dict]: {"path", "time" (epoch, from the file name), "size" (bytes)}.
    """
    folder = backup_folder(game, backup_dir)
    backups = []
    for name in reversed(_existing(folder)):
        path = os.path.join(folder, name)
        try:
            when = time.mktime(time.strptime(name[:19], "%Y-%m-%d_%H-%M-%S"))
        except ValueError:
            when = os.path.getmtime(path)
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        backups.append({"path": path, "time": when, "size": size})
    return backups


def restore(zip_path, root, folders):
    """
    Put a backup back in place of the game's current save folders (take a
    backup of the current saves first).

    The zip is unpacked into a temporary folder inside `root`, which also
    checks every file against its checksum: a damaged backup stops here,
    with nothing touched. Only then the current saves are moved aside and
    the backup takes their place; if that fails half way they are moved back.

    Args:
        zip_path (str):  a zip made by backup_saves().
        root     (str):  the emulator's save root (Emulator.save_folders).
        folders  (list): the game's current save folders, replaced.

    Returns:
        int: files restored. Raises ValueError for a zip that would write
             outside root, OSError / zipfile.BadZipFile when it cannot be read.
    """
    base = os.path.abspath(root)
    os.makedirs(base, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        members = [m for m in archive.infolist() if not m.is_dir()]
        if not members:
            raise ValueError("empty backup")
        for member in members:
            target = os.path.abspath(os.path.join(base, member.filename))
            if os.path.isabs(member.filename) or os.path.commonpath([base, target]) != base:
                raise ValueError(f"unsafe path in backup: {member.filename}")
        work = tempfile.mkdtemp(prefix=RESTORE_PREFIX, dir=base)
        try:
            unpacked = os.path.join(work, "new")
            files = [os.path.relpath(archive.extract(member, unpacked), unpacked) for member in members]
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            raise
    _swap(base, work, files, [os.path.abspath(f) for f in folders])
    log("INFO", "Saves restored", f"{zip_path} -> {base} ({len(files)} files)")
    return len(files)


def _swap(base, work, files, folders):
    """
    Move `folders` from base into work/old and `files` from work/new into
    base; undo everything when one of the moves fails. work is deleted at
    the end, unless the undo failed too: then it still holds the saves.
    """
    aside, placed = [], []

    def put_aside(path):
        kept = os.path.join(work, "old", os.path.relpath(path, base))
        os.makedirs(os.path.dirname(kept), exist_ok=True)
        os.replace(path, kept)
        aside.append((path, kept))

    try:
        for folder in folders:
            if os.path.commonpath([base, folder]) == base and folder != base and os.path.isdir(folder):
                put_aside(folder)
        for name in files:
            path = os.path.join(base, name)
            if os.path.lexists(path):
                put_aside(path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            os.replace(os.path.join(work, "new", name), path)
            placed.append(path)
    except BaseException:
        try:
            for path in reversed(placed):
                os.remove(path)
            for path, kept in reversed(aside):
                if os.path.isdir(path):             # only the empty folders made for the new files
                    shutil.rmtree(path)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                os.replace(kept, path)
        except OSError as e:
            log("ERROR", "Could not put the saves back, they are in", f"{os.path.join(work, 'old')}: {e}")
            raise
        shutil.rmtree(work, ignore_errors=True)
        raise
    shutil.rmtree(work, ignore_errors=True)


def backup_saves(game, root, folders, backup_dir, keep=10, now=None, strict=False, verify=False):
    """
    Zip the save folders of `game` unless the newest backup already matches.

    Args:
        game       (dict): {"title", "title_id"?} - names the backup folder.
        root       (str):  save root; archive paths are relative to it.
        folders    (list): save folders inside root.
        backup_dir (str):  where the per-game folders go.
        keep       (int):  zips kept per game (oldest deleted first).
        strict     (bool): raise the error when the backup cannot be made;
                           without it errors are only logged.
        verify     (bool): trust an existing zip only after reading it through.

    Returns:
        str | None: the new zip, or None (nothing to save, unchanged, error).
    """
    if not folders or keep <= 0:
        return None
    started = time.perf_counter()
    tmp = None
    try:
        files = _files(root, folders)
        if not files:
            return None
        stamp = fingerprint(files)

        folder = backup_folder(game, backup_dir)
        zips = _existing(folder)
        if zips:
            try:
                with zipfile.ZipFile(os.path.join(folder, zips[-1])) as newest:
                    if newest.comment == stamp and not (verify and newest.testzip()):
                        log("INFO", "Saves unchanged since the last backup", zips[-1])
                        return None
            except Exception as e:          # damaged, in one of the many ways a zip can be: make a new one
                log("WARNING", "The newest backup cannot be read", f"{zips[-1]}: {e}")

        os.makedirs(folder, exist_ok=True)
        _remove_unfinished(folder)
        base = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(now))
        path = os.path.join(folder, base + ".zip")
        n = 1
        while os.path.exists(path):
            n += 1
            path = os.path.join(folder, f"{base}_{n}.zip")
        tmp = path + ".part"
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for file_path, arcname in files:
                archive.write(file_path, arcname)
            archive.comment = stamp
        os.replace(tmp, path)

        for old in _existing(folder)[:-keep]:
            try:
                os.remove(os.path.join(folder, old))
            except OSError as e:
                log("WARNING", "Could not delete old backup", f"{old}: {e}")
        log("INFO", "Saves backed up", f"{path} ({len(files)} files, "
                                       f"{(time.perf_counter() - started) * 1000:.0f} ms)")
        return path
    except Exception as e:
        log("WARNING", "Save backup failed", f"{game['title']}: {e}")
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        if strict:
            raise
        return None


def _remove_unfinished(folder):
    """Delete zips cut short because the launcher was stopped while writing them."""
    for name in os.listdir(folder):
        if name.endswith(".zip.part"):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


class SafetyCopyError(Exception):
    """The current saves could not be backed up, so they were not replaced."""


def restore_safely(game, zip_path, root, folders, backup_dir):
    """
    Back up the current saves, then restore(). When the first step fails
    nothing is touched and SafetyCopyError tells why.
    """
    try:
        # One more backup, never at the cost of an older one
        backup_saves(game, root, folders, backup_dir, keep=len(list_backups(game, backup_dir)) + 1,
                     strict=True, verify=True)
    except Exception as e:
        raise SafetyCopyError(str(e)) from e
    return restore(zip_path, root, folders)


class Worker:
    """
    Runs jobs one after the other on a background thread, which lives only
    while there are some. It is not a daemon: a backup under way when the
    launcher exits is finished first.

        worker.submit(work, done)       # work() on the thread
        worker.busy                     # something is queued or running
        for call in worker.finished(): call()   # done(result, error), on the caller's thread
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs = collections.deque()
        self._done = collections.deque()
        self._thread = None

    @property
    def busy(self):
        with self._lock:
            return self._thread is not None

    def submit(self, work, done=None):
        with self._lock:
            self._jobs.append((work, done))
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="saves")
                self._thread.start()

    def _run(self):
        while True:
            with self._lock:
                if not self._jobs:
                    self._thread = None
                    return
                work, done = self._jobs.popleft()
            result = error = None
            try:
                result = work()
            except Exception as e:
                log("EXCEPTION", "Save job failed", e)
                error = e
            if done:
                self._done.append(lambda d=done, r=result, e=error: d(r, e))

    def finished(self):
        """The done() calls of the jobs that ended since the last time."""
        calls = []
        while self._done:
            calls.append(self._done.popleft())
        return calls
