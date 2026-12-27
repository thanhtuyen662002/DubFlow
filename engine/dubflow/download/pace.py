"""Slow, polite requests to YouTube (ADR-0079).

Every request DubFlow sends YouTube waits its turn, ``GAP_S`` after the one before, across all of DubFlow's processes.
When YouTube refuses (too many requests, or its robot check), DubFlow asks it nothing more for a while instead of
trying again: the refusal is respected, never worked around, and a sign-in is not suggested for it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Callable
from urllib.parse import urlsplit

GAP_S = 20.0
MAX_WAIT_S = 600.0  # a longer queue than this is told to come back later
PAUSES_S = (30 * 60, 2 * 3600, 6 * 3600, 24 * 3600)  # after the first, second, … refusal in a row
HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")


def is_youtube(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return any(host == name or host.endswith("." + name) for name in HOSTS)


class Paused(Exception):
    """YouTube refused not long ago: ask again after ``seconds``."""

    def __init__(self, seconds: float):
        super().__init__(f"YouTube is left alone for {seconds:.0f} s more")
        self.seconds = seconds


class Pace:
    """The turns and pauses in one small file, shared by every DubFlow process of this installation."""

    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep):
        self.path, self.clock, self.sleep = Path(path), clock, sleep

    def wait_turn(self) -> None:
        """Take the next turn and wait for it; ``Paused`` when YouTube is being left alone."""
        with self._locked():
            state, now = self._read(), self.clock()
            if state["paused_until"] > now:
                raise Paused(state["paused_until"] - now)
            turn = max(now, state["next"])
            if turn - now > MAX_WAIT_S:
                raise Paused(turn - now)
            self._write({**state, "next": turn + GAP_S})
        if turn > now:
            self.sleep(turn - now)
            until = self._read()["paused_until"]  # refused while this one waited
            if until > self.clock():
                raise Paused(until - self.clock())

    def refused(self) -> None:
        with self._locked():
            state, now = self._read(), self.clock()
            if state["paused_until"] > now:
                return  # the same refusal, seen by a request that was already on its way
            pause = PAUSES_S[min(state["refusals"], len(PAUSES_S) - 1)]
            self._write({**state, "refusals": state["refusals"] + 1, "paused_until": now + pause})

    def answered(self) -> None:
        with self._locked():
            state = self._read()
            if state["refusals"] and state["paused_until"] <= self.clock():
                self._write({**state, "refusals": 0, "paused_until": 0.0})

    def _read(self) -> dict:
        empty = {"next": 0.0, "refusals": 0, "paused_until": 0.0}
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            state = {"next": float(saved["next"]), "refusals": max(0, int(saved["refusals"])), "paused_until": float(saved["paused_until"])}
        except (OSError, ValueError, KeyError, TypeError):
            return empty
        # A clock set back must not keep YouTube closed for years.
        now = self.clock()
        if not state["next"] <= now + 24 * 3600 or not state["paused_until"] <= now + PAUSES_S[-1]:
            return empty
        return state

    def _write(self, state: dict) -> None:
        temporary = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temporary, self.path)

    def _locked(self) -> "_Lock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        return _Lock(self.path.with_name(self.path.name + ".lock"))


class _Lock:
    """An exclusive file lock that ends with its process."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self) -> None:
        self.stream = self.path.open("a+b")
        if os.name == "nt":
            import msvcrt
            for attempt in range(200):
                try:
                    self.stream.seek(0)
                    msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
                    return
                except OSError:
                    if attempt == 199:
                        self.stream.close()
                        raise
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(self.stream, fcntl.LOCK_EX)

    def __exit__(self, *_error) -> None:
        if os.name == "nt":
            import msvcrt
            self.stream.seek(0)
            msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
        self.stream.close()
