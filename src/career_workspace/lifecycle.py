"""Exclusive local window/service ownership without touching other applications."""
from __future__ import annotations

import os
from pathlib import Path


class InstanceBusy(RuntimeError):
    pass


class InstanceLock:
    def __init__(self, folder: Path):
        self.path = folder / ".instance.lock"
        self.stream = None

    def __enter__(self):
        if self.path.is_symlink():
            raise InstanceBusy("The workspace lock is invalid.")
        stream = self.path.open("a+b")
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            stream.close()
            raise InstanceBusy("This workspace is already open.") from exc
        self.stream = stream
        return self

    def __exit__(self, *_):
        if self.stream is not None:
            self.stream.close()
            self.stream = None
