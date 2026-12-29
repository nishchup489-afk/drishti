"""`drishti replay` as a program of its own, for tests/replay_program.py.

Its worker processes run this file too, so they get the same parser. Every process
leaves a file in REPLAY_NOTES when it starts, and one when it begins to read a page.
"""
import os
import signal
import sys
import threading
import time
from pathlib import Path

NOTES = Path(os.environ["REPLAY_NOTES"])
# "ctrl-c" or "die", then the kind of note and the number of them that it waits for.
# The test itself leaves the note "go-1".
ACTION, WAIT_FOR, COUNT = (os.environ["REPLAY_ACTION"] or "::0").split(":")
(NOTES / f"process-{'main' if __name__ == '__main__' else 'worker'}-{os.getpid()}").touch()

from crawler import monitor  # noqa: E402
from crawler.parser import parser as page_parser  # noqa: E402

monitor.WARC_DIRECTORY = Path(os.environ["REPLAY_WARC"])
extract = page_parser.extract_main_content


def noted_extract(soup):
    (NOTES / f"page-{os.getpid()}").touch()
    if "This page ends the process." in soup.get_text(): os._exit(3)
    time.sleep(float(os.environ["REPLAY_SECONDS"]))
    return extract(soup)


page_parser.extract_main_content = noted_extract


def act():
    folder = Path(os.environ["REPLAY_GO"]) if WAIT_FOR == "go" else NOTES
    while len(list(folder.glob(f"{WAIT_FOR}-*"))) < int(COUNT): time.sleep(0.02)
    (NOTES / "acted").touch()
    if ACTION == "die":
        os._exit(9)
    elif sys.platform == "win32":
        import ctypes
        # Like the key: it reaches every process of this console.
        ctypes.windll.kernel32.GenerateConsoleCtrlEvent(signal.CTRL_C_EVENT, 0)
    else:
        os.killpg(0, signal.SIGINT)


if __name__ == "__main__":
    # The shell that runs the tests may have switched Ctrl+C off for its programs.
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    if ACTION: threading.Thread(target=act, daemon=True).start()
    monitor.app()
