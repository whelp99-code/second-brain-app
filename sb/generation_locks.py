"""Single generation writer with reader-compatible successor preparation."""

from __future__ import annotations

import fcntl
import logging
import os
import sys
import threading
import traceback
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import final

_LOG = logging.getLogger(__name__)
_WARN_SECONDS = 30
_request_path = ContextVar("generation_request_path", default="-")


@contextmanager
def generation_request(path: str) -> Generator[None, None, None]:
    token = _request_path.set(path.partition("?")[0].partition("#")[0][:512])
    try:
        yield
    finally:
        _request_path.reset(token)


@contextmanager
def _watch(report: Callable[[], None]) -> Generator[None, None, None]:
    timer = threading.Timer(_WARN_SECONDS, report)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@contextmanager
def watch_pin() -> Generator[None, None, None]:
    thread_id = threading.get_ident()
    path = _request_path.get()

    def report() -> None:
        frame = sys._current_frames().get(thread_id)
        if frame is not None:
            _LOG.warning(
                "generation.lock reader held for %ds pid=%d thread=%d path=%r stack=\n%s",
                _WARN_SECONDS, os.getpid(), thread_id, path,
                "".join(traceback.format_stack(frame)),
            )

    with _watch(report):
        yield


def _has_file(pid: str, info: os.stat_result) -> bool:
    # Btrfs can expose different device numbers for a subvolume in stat
    # and the superblock in /proc/locks. Confirm the candidate via its fds.
    try:
        for fd in Path(f"/proc/{pid}/fd").iterdir():
            try:
                if os.path.samestat(fd.stat(), info):
                    return True
            except OSError:
                continue
    except OSError:
        return False
    return False


def _holders(info: os.stat_result) -> str:
    key = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    try:
        with Path("/proc/locks").open() as locks:
            # Queued entries have an extra -> before FLOCK. Only report owners.
            owners = {
                fields[4] for line in locks
                if len(fields := line.split()) >= 6 and fields[1] == "FLOCK"
                and fields[4].isdigit()
                and (fields[5] == key or (
                    fields[5].endswith(f":{info.st_ino}") and _has_file(fields[4], info)
                ))
            }
    except OSError:
        return "unknown"
    return ",".join(sorted(owners)) or "unknown"


def _exclusive(fd: int, name: str, blocking: bool = True) -> None:
    if not blocking:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return

    info = os.fstat(fd)

    def report() -> None:
        _LOG.warning(
            "%s writer waiting for %ds pid=%d blocking_pids=%s",
            name, _WARN_SECONDS, os.getpid(), _holders(info),
        )

    with _watch(report):
        fcntl.flock(fd, fcntl.LOCK_EX)


class GenerationWriterBusy(BlockingIOError):
    """Another writer or reader currently prevents exclusive maintenance."""


@final
class GenerationWriteLease:
    """Keep writer ownership while changing only the reader exclusion mode."""

    def __init__(self, descriptor: int, writer_descriptor: int) -> None:
        self._descriptor = descriptor
        self._writer_descriptor = writer_descriptor
        self._preparing = False
        self._closed = False

    @property
    def child_descriptors(self) -> tuple[int, int]:
        if self._closed:
            raise RuntimeError("GENERATION_LOCK_INVALID")
        return self._writer_descriptor, self._descriptor

    @contextmanager
    def preparing(self) -> Generator[None, None, None]:
        if self._closed or self._preparing:
            raise RuntimeError("GENERATION_LOCK_INVALID")
        self._preparing = True
        try:
            fcntl.flock(self._descriptor, fcntl.LOCK_SH)
            yield
        finally:
            # Readers keep their shared lock through the complete response. The
            # writer must drain them before switching or disposing a generation.
            _exclusive(self._descriptor, "generation.lock")
            self._preparing = False

    def close(self) -> None:
        self._closed = True


@contextmanager
def generation_writer(lock_path: Path, *, blocking: bool = True) -> Generator[GenerationWriteLease, None, None]:
    """Order: writer mutex, then existing generation reader/writer lock.

    Readers acquire only generation.lock. All activation, export, backup and
    maintenance callers using GenerationStore.exclusive also take this mutex.
    Kernel locks release on process exit, including exit during preparation.
    """
    writer_path = lock_path.with_name("generation-writer.lock")
    writer = os.open(writer_path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    descriptor: int | None = None
    lease: GenerationWriteLease | None = None
    try:
        try:
            _exclusive(writer, writer_path.name, blocking)
            descriptor = os.open(lock_path, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
            _exclusive(descriptor, lock_path.name, blocking)
        except BlockingIOError as exc:
            raise GenerationWriterBusy("GENERATION_WRITER_BUSY") from exc
        lease = GenerationWriteLease(descriptor, writer)
        yield lease
    finally:
        if lease is not None:
            lease.close()
        if descriptor is not None:
            os.close(descriptor)
        os.close(writer)
