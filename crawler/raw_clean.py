"""Delete replaced originals from the WARC files for `drishti raw clean`."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
from collections.abc import AsyncIterator, Collection, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import ARRAY, BigInteger, and_, column, exists, func, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from config.crawler import REPLACED_ORIGINAL_PERIOD
from crawler.records import RawRecord
from crawler.writer.raw_pages import RawRecordError, lock_file, new_file_name, read_raw_members
from db.models.crawl_attempt import CrawlAttempt
from db.models.crawler_frontier import CrawlTarget

_FILE_NAME = re.compile(r"drishti-\d{8}T\d{6}Z-\d+-[0-9a-f]{8}\.warc\.gz")
# Rewrite a file only if this share of its stored bytes can go. Then at most four
# bytes are copied for each byte freed.
_MIN_SHARE = 0.2
# A rewrite must leave this much of the disk free for the crawler and PostgreSQL.
_MIN_FREE_BYTES = 1_000_000_000
# Allows for a clock that differs from the database's, and for a slow last transaction.
_MARGIN = timedelta(hours=1)
# Windows cannot delete a file while someone reads it. A read takes milliseconds.
_DELETE_TRIES = 10


class CleanError(Exception):
    """The cleanup cannot start or go on."""


class _Skip(Exception):
    """This file must stay as it is. The message says why."""


@dataclass(frozen=True, slots=True)
class FileResult:
    """What a cleanup did, or would do, with one WARC file."""

    name: str
    # Replaced originals in the file, and all other records that visits point to.
    removable: int
    kept: int = 0
    size: int = 0
    freed: int = 0
    skipped: str | None = None
    # The change is saved, but the old file could not be deleted yet.
    waiting: bool = False


@dataclass(frozen=True, slots=True)
class _Row:
    id: int
    pointer: RawRecord
    removable: bool


def _is_removable():
    """True for a stored original that was replaced long enough ago.

    It was replaced when the next original of the same page was saved. That one may
    have been deleted since, but its digest stays and still marks it as an original.
    """
    newer = aliased(CrawlAttempt)
    return and_(
        CrawlAttempt.warc_file.is_not(None),
        CrawlAttempt.warc_refers_to_id.is_(None),
        exists().where(CrawlTarget.id == CrawlAttempt.crawl_target_id, CrawlTarget.raw_attempt_id != CrawlAttempt.id),
        exists().where(
            newer.crawl_target_id == CrawlAttempt.crawl_target_id, newer.id > CrawlAttempt.id,
            newer.payload_digest.is_not(None), newer.warc_refers_to_id.is_(None),
            newer.finished_at <= func.now() - REPLACED_ORIGINAL_PERIOD,
        ),
    )


async def clean(
    session_factory: async_sessionmaker[AsyncSession], directory: Path, *, apply: bool,
) -> AsyncIterator[FileResult]:
    """Go through the files that hold replaced originals, and yield what happened to each.

    Without apply, nothing in the database or on disk changes, but the same checks run.
    With apply, it first finishes what an interrupted cleanup left behind. Raises
    CleanError if another cleanup is running or the database does not match the files.
    """
    if not apply:
        async for result in _clean_files(session_factory, directory, apply=False):
            yield result
        return
    if not directory.is_dir():
        raise CleanError(f"There is no folder {directory}")
    with _only_cleanup(directory):
        unfinished = set()
        for note in sorted(directory.glob("*.clean")):
            if not await _finish(session_factory, note):
                unfinished.add(note.stem)
                yield FileResult(note.stem, 0, skipped="another program still has a file of its earlier cleanup open")
        async for result in _clean_files(session_factory, directory, apply=True, leave=unfinished):
            yield result


def interrupted(directory: Path) -> int:
    """Count the files whose cleanup was interrupted."""
    return len(list(directory.glob("*.clean")))


@contextmanager
def _only_cleanup(directory: Path):
    with io.FileIO(str(directory / "clean.lock"), "a") as file:
        try:
            lock_file(file)
        except OSError:
            raise CleanError("Another cleanup is running") from None
        yield


async def _clean_files(
    session_factory: async_sessionmaker[AsyncSession], directory: Path, *, apply: bool,
    leave: Collection[str] = (),
) -> AsyncIterator[FileResult]:
    async with session_factory() as session:
        found = (await session.execute(
            select(CrawlAttempt.warc_file, func.count()).where(_is_removable())
            # The largest gain comes first, so a full disk gets space early.
            .group_by(CrawlAttempt.warc_file)
            .order_by(func.sum(CrawlAttempt.warc_length).desc(), CrawlAttempt.warc_file)
        )).all()
    for name, removable in found:
        if name is None or name in leave:
            continue
        try:
            yield await _clean_file(session_factory, directory, name, apply=apply)
        except _Skip as reason:
            yield FileResult(name, removable, skipped=str(reason))


async def _clean_file(
    session_factory: async_sessionmaker[AsyncSession], directory: Path, name: str, *, apply: bool,
) -> FileResult:
    path = directory / name
    if not _FILE_NAME.fullmatch(name):
        raise _Skip("the crawler does not make files with this name")
    if path.is_symlink() or not path.is_file():
        raise _Skip("the file is missing")
    if _is_locked(path):
        raise _Skip("a running crawler still has it open")

    status = path.stat()
    async with session_factory() as session:
        # A record may be on disk while its visit is not saved yet. After the lease
        # ended, the visit can no longer be saved.
        if await session.scalar(select(exists().where(
            CrawlAttempt.finished_at.is_(None),
            CrawlAttempt.lease_until > func.now() - _MARGIN,
            CrawlAttempt.started_at < datetime.fromtimestamp(status.st_mtime, timezone.utc) + _MARGIN,
        ))):
            raise _Skip("a running visit may have a page in it that is not saved yet")
        rows = [
            _Row(id, RawRecord.model_validate({
                "warc_file": name, "warc_offset": offset, "warc_length": length,
                "payload_digest": digest or "", "revisit": refers_to_id is not None,
            }), removable)
            for id, offset, length, digest, refers_to_id, removable in await session.execute(
                select(CrawlAttempt.id, CrawlAttempt.warc_offset, CrawlAttempt.warc_length,
                       CrawlAttempt.payload_digest, CrawlAttempt.warc_refers_to_id, _is_removable())
                .where(CrawlAttempt.warc_file == name).order_by(CrawlAttempt.warc_offset))
        ]
    removed, kept = [row for row in rows if row.removable], [row for row in rows if not row.removable]
    if not removed:
        raise _Skip("its records changed meanwhile")
    kept_bytes = sum(row.pointer.warc_length for row in kept)
    removed_bytes = sum(row.pointer.warc_length for row in removed)
    share = removed_bytes / (removed_bytes + kept_bytes)
    if share < _MIN_SHARE:
        raise _Skip(f"only {share:.1%} of it can go, and a rewrite needs {_MIN_SHARE:.0%}")
    if kept and shutil.disk_usage(directory).free < kept_bytes + _MIN_FREE_BYTES:
        raise _Skip("a rewrite would leave less than 1 GB of free disk space")

    if not apply:
        size = sum(len(_members(directory, row)) for row in kept)
        return FileResult(name, len(removed), len(kept), status.st_size, status.st_size - size)

    new_name = new_file_name() if kept else None
    note = directory / f"{name}.clean"
    try:
        try:
            _write_note(note, new_name, removed[0])
            offsets = _copy(directory, new_name, kept) if new_name else []
        except OSError as error:
            raise _Skip(f"it could not be copied: {error.strerror}") from error
        await _switch(session_factory, name, new_name, removed, kept, offsets)
    except _Skip:
        await _finish(session_factory, note)
        raise
    size = (directory / new_name).stat().st_size if new_name else 0
    done = await _finish(session_factory, note)
    return FileResult(name, len(removed), len(kept), status.st_size, status.st_size - size, waiting=not done)


def _is_locked(path: Path) -> bool:
    """Tell whether a writer still holds the file. A file that was let go is never written again."""
    try:
        with io.FileIO(str(path), "r") as file:
            lock_file(file)
    except OSError:
        return True
    return False


def _members(directory: Path, row: _Row) -> bytes:
    try:
        return read_raw_members(directory, row.pointer)
    except RawRecordError as error:
        raise _Skip(f"the record of attempt {row.id} must stay but is damaged. {error}") from error


def _write_note(note: Path, new_name: str | None, removed: _Row) -> None:
    """Record what is about to happen, so that a later run can finish or undo it."""
    with open(note, "x", encoding="utf-8") as file:
        json.dump({"new_file": new_name, "attempt_id": removed.id, "digest": removed.pointer.payload_digest}, file)
        file.flush()
        os.fsync(file.fileno())
    _sync_folder(note.parent)


def _copy(directory: Path, new_name: str, kept: Sequence[_Row]) -> list[int]:
    """Copy the records and their requests into a new file, check them there, and return their offsets."""
    offsets, digests = [], []
    with open(directory / new_name, "xb") as file:
        for row in kept:
            members = _members(directory, row)
            offsets.append(file.tell())
            digests.append(hashlib.sha256(members).digest())
            file.write(members)
        file.flush()
        os.fsync(file.fileno())
    _sync_folder(directory)
    for row, offset, digest in zip(kept, offsets, digests, strict=True):
        copy = row.pointer.model_copy(update={"warc_file": new_name, "warc_offset": offset})
        try:
            members = read_raw_members(directory, copy)
        except RawRecordError as error:
            raise _Skip(f"its copy is not correct. {error}") from error
        assert hashlib.sha256(members).digest() == digest, "a copied record differs from its original"
    return offsets


async def _switch(
    session_factory: async_sessionmaker[AsyncSession], name: str, new_name: str | None,
    removed: Sequence[_Row], kept: Sequence[_Row], offsets: Sequence[int],
) -> None:
    """Move and clear all pointers to the old file in one transaction, or change nothing."""
    numbers = ARRAY(BigInteger)
    # Arrays, because a file can hold more records than a statement can have parameters.
    moves = func.unnest(
        literal([row.id for row in kept], numbers),
        literal([row.pointer.warc_offset for row in kept], numbers),
        literal(list(offsets), numbers),
    ).table_valued(
        column("id", BigInteger), column("old_offset", BigInteger), column("new_offset", BigInteger), name="moves",
    ).render_derived()
    async with session_factory() as session, session.begin():
        moved = await session.execute(
            update(CrawlAttempt)
            .where(CrawlAttempt.id == moves.c.id, CrawlAttempt.warc_file == name,
                   CrawlAttempt.warc_offset == moves.c.old_offset)
            .values(warc_file=new_name, warc_offset=moves.c.new_offset)
            .execution_options(synchronize_session=False))
        cleared = await session.execute(
            update(CrawlAttempt)
            .where(CrawlAttempt.id == func.any(literal([row.id for row in removed], numbers)),
                   CrawlAttempt.warc_file == name, _is_removable())
            .values(warc_file=None, warc_offset=None, warc_length=None)
            .execution_options(synchronize_session=False))
        if (
            (moved.rowcount, cleared.rowcount) != (len(kept), len(removed))  # type: ignore[attr-defined]
            or await session.scalar(_points_to(name))
        ):
            raise _Skip("its records changed while it was being copied")


def _points_to(name: str):
    return select(exists().where(CrawlAttempt.warc_file == name))


async def _finish(session_factory: async_sessionmaker[AsyncSession], note: Path) -> bool:
    """Delete the file that is no longer needed, and then the note. Return False if a file is still open.

    The database decides. If the attempt in the note lost its pointer, the change was
    saved and the old file goes. If it still points to the old file, the new one goes.
    """
    old = note.with_suffix("")
    try:
        content = json.loads(note.read_text(encoding="utf-8"))
        new_name, attempt_id, digest = content["new_file"], content["attempt_id"], content["digest"]
    except FileNotFoundError:
        return True
    except ValueError:
        # Cut off while it was written. Nothing else happens before a note is complete.
        return _delete(note)
    if not _FILE_NAME.fullmatch(old.name) or not (new_name is None or _FILE_NAME.fullmatch(new_name)):
        raise CleanError(f"{note.name} was not made by this command")
    async with session_factory() as session:
        attempt = (await session.execute(
            select(CrawlAttempt.warc_file, CrawlAttempt.payload_digest).where(CrawlAttempt.id == attempt_id)
        )).one_or_none()
        if attempt is None or attempt.payload_digest != digest or attempt.warc_file not in (None, old.name):
            raise CleanError(f"The interrupted cleanup in {note.name} does not belong to this database")
        unneeded = old if attempt.warc_file is None else note.with_name(new_name) if new_name else None
        # Never delete a file that something points to, whatever the note says.
        if unneeded is not None and not await session.scalar(_points_to(unneeded.name)):
            if not _delete(unneeded):
                return False
            _sync_folder(note.parent)
    return _delete(note)


def _delete(path: Path) -> bool:
    for _ in range(_DELETE_TRIES):
        try:
            path.unlink(missing_ok=True)
            return True
        except OSError:
            time.sleep(0.1)
    return False


def _sync_folder(directory: Path) -> None:
    """Make new and deleted names durable. Windows does this with the file itself."""
    if sys.platform != "win32":
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
