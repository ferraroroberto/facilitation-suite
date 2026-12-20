"""A scratch folder that is gone when its owner is done with it, or the run says why not.

A disposable instance's child process can still hold a handle just after it ends, and a file it
wrote can be read-only; ``TemporaryDirectory(ignore_cleanup_errors=True)`` hides both and leaves
the folder in the system temp folder for good, so the gate's temp-leak check could never see it.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path


def _clear_read_only(func: Callable[[str], object], path: str, exc: BaseException) -> None:
    """``rmtree`` error hook: a read-only entry is made writable and retried once; anything else is re-raised."""
    if not isinstance(exc, PermissionError):
        raise exc
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    func(path)


def remove_tree(path: Path, *, wait_s: float = 10.0) -> None:
    """Remove ``path``, retrying for ``wait_s`` while a just-ended child process lets go of its handles.

    Raises the last error when the folder is still there after that, so a leak fails the test that made it.
    """
    deadline = time.monotonic() + wait_s
    while True:
        try:
            shutil.rmtree(path, onexc=_clear_read_only)
            return
        except FileNotFoundError:
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.25)


@contextmanager
def scratch_dir(prefix: str) -> Iterator[Path]:
    """A new folder under the temp folder, removed with ``remove_tree`` on the way out (errors included)."""
    path = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        yield path
    finally:
        remove_tree(path)
