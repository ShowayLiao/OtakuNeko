"""Local source watcher for one Uvicorn worker."""

from __future__ import annotations

import logging
import multiprocessing
import signal
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from uvicorn import Server

if TYPE_CHECKING:
    from multiprocessing.synchronize import Event
    from types import FrameType

    from uvicorn import Config

_LOGGER = logging.getLogger("uvicorn.error")
_POLL_SECONDS = 0.5
_STOP_TIMEOUT_SECONDS = 15.0


def _source_versions(source_dir: Path) -> dict[Path, int]:
    versions = {}
    for path in source_dir.rglob("*.py"):
        try:
            versions[path] = path.stat().st_mtime_ns
        except FileNotFoundError:
            continue
    return versions


def _run_worker(config: Config, stop: Event) -> None:
    config.configure_logging()
    server = Server(config)

    def request_shutdown() -> None:
        stop.wait()
        server.should_exit = True

    threading.Thread(target=request_shutdown, daemon=True).start()
    server.run()


def run_dev_reload(config: Config, source_dir: Path) -> None:
    """Reload one worker on Python source changes, with orderly shutdown on Windows too."""
    context = multiprocessing.get_context("spawn")
    versions = _source_versions(source_dir)
    shutdown_requested = False

    def stop_launcher(_signal: int, _frame: FrameType | None) -> None:
        nonlocal shutdown_requested
        shutdown_requested = True

    previous_handlers = {
        signum: signal.signal(signum, stop_launcher) for signum in (signal.SIGINT, signal.SIGTERM)
    }
    _LOGGER.info("Watching %s for Python source changes", source_dir)
    try:
        while not shutdown_requested:
            stop = context.Event()
            worker = context.Process(target=_run_worker, args=(config, stop))
            worker.start()
            try:
                while not shutdown_requested:
                    time.sleep(_POLL_SECONDS)
                    current = _source_versions(source_dir)
                    if current != versions:
                        versions = current
                        _LOGGER.info("Python source changed. Reloading worker.")
                        break
            finally:
                stop.set()
                worker.join(_STOP_TIMEOUT_SECONDS)
                if worker.is_alive():
                    _LOGGER.warning("Worker did not shut down in time. Stopping it.")
                    worker.kill()
                    worker.join()
                worker.close()
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
