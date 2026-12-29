"""Keep the original HTTP exchange of each stored page in WARC files on local disk."""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import sys
import threading
import uuid
import zlib
from datetime import datetime, timezone
from pathlib import Path

from fastwarc.stream_io import GzipWriter
from fastwarc.warc import ArchiveIterator, WarcRecord, WarcRecordType

from config.crawler import WARC_MAX_FILE_BYTES
from crawler.records import FetchRecord, RawRecord, StoredResponse

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

logger = logging.getLogger(__name__)

_NOT_MODIFIED_PROFILE = "http://netpreserve.org/warc/1.1/revisit/server-not-modified"
_IDENTICAL_PROFILE = "http://netpreserve.org/warc/1.1/revisit/identical-payload-digest"
# On 95 saved pages, level 9 took twice as long as 6 and saved 1% more.
_GZIP_LEVEL = 6
# Windows blocks access to a locked byte, so lock one far behind the end of any WARC file.
_LOCKED_BYTE = 2**31 - 2


def lock_file(file: io.FileIO) -> None:
    """Lock an open file until it is closed. Raises OSError if someone else holds the lock.

    The system also releases the lock when the process ends, even if it is killed.
    """
    if sys.platform == "win32":
        position = file.tell()
        file.seek(_LOCKED_BYTE)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        finally:
            file.seek(position)
    else:
        fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def new_file_name() -> str:
    """Return a name that no other WARC file has."""
    started = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"drishti-{started}-{os.getpid()}-{uuid.uuid4().hex[:8]}.warc.gz"


def sync_folder(directory: Path) -> None:
    """Make new and deleted names durable. Windows does this with the file itself."""
    if sys.platform != "win32":
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _digest(data: bytes) -> str:
    return "sha256:" + base64.b32encode(hashlib.sha256(data).digest()).decode("ascii")


def _http_head(first_line: bytes, headers: tuple[tuple[bytes, bytes], ...]) -> bytes:
    lines = [first_line, *(name + b": " + value for name, value in headers)]
    return b"\r\n".join(lines) + b"\r\n\r\n"


def _truthful(headers: tuple[tuple[bytes, bytes], ...], body: bytes) -> tuple[tuple[bytes, bytes], ...]:
    """Rename headers that describe the bytes on the wire but not the stored body.

    HTTPX removes chunked framing and any compression before we see the body. A
    reader that trusted those headers would try to decode the body again. The
    prefix keeps the original value visible.
    """
    kept = []
    for name, value in headers:
        field = name.lower()
        if (
            field == b"transfer-encoding"
            or (field == b"content-length" and value.strip() != str(len(body)).encode("ascii"))
            or (field == b"content-encoding" and value.strip().lower() not in (b"", b"identity"))
        ):
            name = b"X-Crawler-" + name
        kept.append((name, value))
    return tuple(kept)


def _record(kind: WarcRecordType, fetched: FetchRecord, block: bytes, content_type: str) -> WarcRecord:
    record = WarcRecord()
    record.init_headers(kind)
    record.record_date = fetched.fetched_at
    record.headers["WARC-Target-URI"] = fetched.final_url
    record.headers["Content-Type"] = content_type
    record.headers["WARC-Block-Digest"] = _digest(block)
    record.set_bytes_content(block)
    return record


def _gzip_member(record: WarcRecord) -> bytes:
    """Compress one record on its own, so it can be read without the rest of the file."""
    output = io.BytesIO()
    member = GzipWriter(output, compression_level=_GZIP_LEVEL)
    record.write(member)
    member.finish()
    member.flush()
    return output.getvalue()


class RawRecordError(Exception):
    """A record is missing or damaged, or is not the one that the database points to."""


class RawRecordMissing(RawRecordError):
    """The WARC file of a record does not exist."""


def read_raw_record(directory: Path, pointer: RawRecord) -> StoredResponse:
    """Return one stored response, or raise RawRecordError if any of it is wrong.

    Only the bytes of this record are read, so damage elsewhere in the file does
    not matter.
    """
    name = pointer.warc_file
    try:
        with open(directory / name, "rb") as file:
            file.seek(pointer.warc_offset)
            member = file.read(pointer.warc_length)
    except FileNotFoundError as error:
        raise RawRecordMissing(f"{name} does not exist") from error
    except OSError as error:
        raise RawRecordError(f"{name} cannot be read: {error.strerror}") from error
    if len(member) != pointer.warc_length:
        raise RawRecordError(f"{name} ends inside the record")

    # FastWARC accepts a gzip member that was cut off. zlib reports the end only
    # after the checksum of the whole member was right.
    gunzip = zlib.decompressobj(wbits=31)
    try:
        content = gunzip.decompress(member)
        record = next(ArchiveIterator(io.BytesIO(content), parse_http=False), None)
    except (zlib.error, OSError) as error:
        raise RawRecordError(f"The record in {name} is damaged: {error}") from error
    if record is None or not gunzip.eof or gunzip.unused_data:
        raise RawRecordError(f"The record in {name} is damaged: it is not one whole gzip member")

    kind = WarcRecordType.revisit if pointer.revisit else WarcRecordType.response
    if record.record_type != kind or record.headers.get("WARC-Payload-Digest") != pointer.payload_digest:
        raise RawRecordError(f"{name} holds another record at this position")
    head, _, body = record.reader.read().partition(b"\r\n\r\n")
    if not pointer.revisit and _digest(body) != pointer.payload_digest:
        raise RawRecordError(f"The body in {name} does not match its digest")
    return StoredResponse(
        record_id=record.headers["WARC-Record-ID"], url=record.headers["WARC-Target-URI"],
        warc_date=record.headers["WARC-Date"], head=head, body=body,
    )


def read_raw_members(directory: Path, pointer: RawRecord) -> bytes:
    """Return a record and the request after it, exactly as stored, once both were checked.

    Raises RawRecordError if either is missing or damaged.
    """
    stored = read_raw_record(directory, pointer)
    name = pointer.warc_file
    gunzip = zlib.decompressobj(wbits=31)
    content = b""
    try:
        with open(directory / name, "rb") as file:
            file.seek(pointer.warc_offset)
            members = file.read(pointer.warc_length)
            # The database does not know the length of a request, so read to the end of its member.
            while not gunzip.eof and (chunk := file.read(4096)):
                content += gunzip.decompress(chunk)
                members += chunk
        request = next(ArchiveIterator(io.BytesIO(content), parse_http=False), None)
    except (zlib.error, OSError) as error:
        raise RawRecordError(f"The request record in {name} is damaged: {error}") from error
    if (
        not gunzip.eof or request is None or request.record_type != WarcRecordType.request
        or request.headers.get("WARC-Concurrent-To") != stored.record_id
    ):
        raise RawRecordError(f"The request record in {name} is missing or damaged")
    return members[:len(members) - len(gunzip.unused_data)]


class RawPageWriter:
    """Writes the WARC files of one process. Page jobs in several threads may share it.

    Files are created on the first write and never reused by a later process.
    A file stays locked while records may still be added, so a cleanup leaves it alone.
    directory is where they go. A file that has reached max_file_bytes gets no
    more records.
    """

    def __init__(self, directory: Path, *, max_file_bytes: int = WARC_MAX_FILE_BYTES) -> None:
        self._directory = directory
        self._max_file_bytes = max_file_bytes
        self._lock = threading.Lock()
        self._file: io.FileIO | None = None
        # Folders that got a new subfolder and are not synced since.
        self._unsynced: set[Path] = set()

    def write(self, fetched: FetchRecord, original: RawRecord | None) -> RawRecord | None:
        """Store one 200 or 304 answer and return where it is, once it is safely on disk.

        original is the page's newest full copy. A 304, or a 200 with the same
        bytes, becomes a small revisit record that refers to it. Returns None for
        a 304 whose original cannot be read, because nothing can be recorded about
        its content. Raises OSError when the record could not be written.
        """
        assert fetched.exchange is not None, "only a received response can be stored"
        not_modified = fetched.status_code == 304
        payload_digest = _digest(fetched.body)
        same_content = original is not None and (not_modified or payload_digest == original.payload_digest)
        reference = self._reference(original) if original is not None and same_content else None
        if not_modified and reference is None:
            logger.warning("304 without a readable original: %s", original.warc_file if original else "none stored")
            return None

        head = _http_head(
            fetched.exchange.status_line, _truthful(fetched.exchange.response_headers, fetched.body)
        )
        response_type = "application/http; msgtype=response"
        if original is not None and reference is not None:
            payload_digest = original.payload_digest
            response = _record(WarcRecordType.revisit, fetched, head, response_type)
            response.headers["WARC-Profile"] = _NOT_MODIFIED_PROFILE if not_modified else _IDENTICAL_PROFILE
            for name, value in reference.items():
                response.headers[name] = value
        else:
            response = _record(WarcRecordType.response, fetched, head + fetched.body, response_type)
        response.headers["WARC-Payload-Digest"] = payload_digest

        request = _record(
            WarcRecordType.request, fetched,
            _http_head(fetched.exchange.request_line, fetched.exchange.request_headers),
            "application/http; msgtype=request",
        )
        request.headers["WARC-Concurrent-To"] = response.headers["WARC-Record-ID"]

        # Compress before taking the lock, so jobs wait for each other only to append.
        warc_file, offset, length = self._append(_gzip_member(response), _gzip_member(request))
        return RawRecord(
            warc_file=warc_file, warc_offset=offset, warc_length=length,
            payload_digest=payload_digest, revisit=reference is not None,
        )

    def can_read(self, original: RawRecord) -> bool:
        """Check the whole original. If this is False, the page must be downloaded in full."""
        return self._reference(original) is not None

    def close(self) -> None:
        """Finish the current file. A later write starts a new one."""
        with self._lock:
            self._close_file()

    def _reference(self, original: RawRecord) -> dict[str, str] | None:
        """Read what a revisit must say about its original, or None if it cannot be read."""
        try:
            stored = read_raw_record(self._directory, original)
        except RawRecordError as error:
            logger.warning("Raw copy cannot be used: %s", error)
            return None
        return {
            "WARC-Refers-To": stored.record_id,
            "WARC-Refers-To-Target-URI": stored.url,
            "WARC-Refers-To-Date": stored.warc_date,
        }

    def _append(self, response: bytes, request: bytes) -> tuple[str, int, int]:
        """Append both members, the request right after its response."""
        with self._lock:
            if self._file is not None and self._file.tell() >= self._max_file_bytes:
                self._close_file()
            file = self._file if self._file is not None else self._open_file()
            offset = file.tell()
            try:
                for member in (response, request):
                    # A full disk can also show up as a short write.
                    if file.write(member) != len(member):
                        raise OSError(f"Short write to {file.name}")
                # The database commit that points here is durable, so this must be first.
                os.fsync(file.fileno())
            except BaseException:
                self._drop_partial_write(file, offset)
                raise
            return Path(os.fsdecode(file.name)).name, offset, len(response)

    def _open_file(self) -> io.FileIO:
        for folder in (self._directory, *self._directory.parents):
            if not folder.exists():
                self._unsynced.add(folder.parent)
        self._directory.mkdir(parents=True, exist_ok=True)
        # "x" fails if the file exists, so no process can append to another's file.
        file = io.FileIO(str(self._directory / new_file_name()), "x")
        try:
            lock_file(file)
            # fsync of the file does not save its name, which is in the folder.
            for folder in (self._directory, *self._unsynced):
                sync_folder(folder)
        except BaseException:
            file.close()
            raise
        self._unsynced.clear()
        self._file = file
        return file

    def _drop_partial_write(self, file: io.FileIO, offset: int) -> None:
        """Cut the file back to its last whole record, or stop using it."""
        try:
            file.truncate(offset)
            file.seek(offset)
        except OSError:
            self._close_file()

    def _close_file(self) -> None:
        if self._file is not None:
            file, self._file = self._file, None
            file.close()
