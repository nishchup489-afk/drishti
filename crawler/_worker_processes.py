"""Run functions in several processes that never outlive this one."""
import ctypes
import os
import signal
import sys
import warnings
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from multiprocessing import get_context, parent_process
from threading import Thread

# Windows cannot wait for more processes at once.
MAX_PROCESSES = 61


@contextmanager
def worker_processes(count: int) -> Iterator[ProcessPoolExecutor]:
    """Start processes for CPU work, and end them all afterwards, even if they are busy.

    If one of them dies, every function that has not finished raises BrokenProcessPool.
    """
    pool = ProcessPoolExecutor(count, mp_context=get_context("spawn"), initializer=_prepare)
    try:
        with _new_processes_ignore_ctrl_c():
            # The pool starts one process per call as long as none is idle.
            for _ in range(count): pool.submit(_nothing)
        yield pool
    finally:
        pool.kill_workers()


@contextmanager
def _new_processes_ignore_ctrl_c() -> Iterator[None]:
    """Ctrl+C reaches every process of a terminal. Only this one should react, and it ends the others.

    A process inherits the setting from the one that starts it, so it never has a moment without it.
    """
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, True)
        try:
            yield
        finally:
            ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
    else:
        before = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
        try:
            yield
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, before)


def _prepare() -> None:
    # Otherwise every process would print the same warnings about odd pages.
    warnings.simplefilter("ignore")
    Thread(target=_end_with_parent, daemon=True).start()


def _end_with_parent() -> None:
    # Needed if the parent is killed and cannot end its processes itself.
    parent = parent_process()
    assert parent is not None
    parent.join()
    os._exit(1)


def _nothing() -> None:
    pass
