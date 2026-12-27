"""The scans of several sources at once (ADR-0078), before the plan or a tool reads them one source after another.

Every scan of a source (shot cuts, frame scan, text scan, look, faces) is cached next to its context, in the source's
own folder. ``warm`` only fills those caches, ``workers`` sources side by side, each source's scans in their usual
order; the caller then runs as before and finds them. So the results, their order, the warnings and what happens on a
failure are the callers', whatever ran at once: a scan that fails here is tried again there.

One source at a time kept about 1.2 cores busy: each scan is one FFmpeg decode and a little Python. On 6 clips
(154 s) four at once took 38 s instead of 72 s, with the same scan files; six at once were no faster.
"""
from __future__ import annotations

import concurrent.futures as cf
import threading
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple, Sequence

from engine.dubflow import resources

MOST = 4
# Threads one source's scans keep busy (FFmpeg's decoder and the measuring).
THREADS_EACH = 4


class Item(NamedTuple):
    """One source to scan; ``text``: its whole-frame text scan too, ``people``: its face scan too."""
    id: str
    video: Path
    duration: float
    text: bool = False
    people: bool = True


def workers() -> int:
    """How many sources are scanned at once, within the user's thread budget."""
    return max(1, min(MOST, (resources.configured() or resources.machine_threads()) // THREADS_EACH))


def once(make: Callable[[], Any]) -> Callable[[], Any]:
    """``make`` called a single time, whichever thread asks first: the scans of several sources share one model (its
    session pool is safe to call from several threads). A failure is not kept."""
    made: list[Any] = []
    lock = threading.Lock()

    def get() -> Any:
        with lock:
            if not made:
                made.append(make())
            return made[0]
    return get


def warm(items: Iterable[Item], steps: Callable[[Item, Callable[[], bool]], Sequence[Callable[[], Any]]], *,
         cancelled: Callable[[], bool] = lambda: False, progress: Callable[[int, int], None] | None = None,
         at_once: int | None = None) -> None:
    """Run the ``steps`` (each fills one cache) of every item, up to ``at_once`` items side by side. Never raises: a
    failed step ends that item's scans here, and the caller meets the failure itself. ``progress(done, of)`` comes from
    the calling thread."""
    items = list(items)
    count = min(len(items), workers() if at_once is None else at_once)
    if count < 2:
        return
    stop = threading.Event()
    halted = lambda: stop.is_set() or cancelled()  # noqa: E731

    def scan(item: Item) -> None:
        for step in steps(item, halted):
            if halted():
                return
            try:
                step()
            except Exception:  # the caller runs the same scan again and reports it
                return

    with cf.ThreadPoolExecutor(count, thread_name_prefix="dubflow-prescan") as executor:
        futures = [executor.submit(scan, item) for item in items]
        try:
            for done, _future in enumerate(cf.as_completed(futures), 1):
                if progress is not None:
                    progress(done, len(items))
        finally:
            stop.set()  # leaving early (an error in progress) ends the scans still running
            for future in futures:
                future.cancel()
