"""WARC files written by RawPageWriter, read back by offset with FastWARC and by warcio."""
import errno
import gzip
import io
import os
import stat
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from fastwarc.warc import ArchiveIterator as FastArchiveIterator
from warcio.archiveiterator import ArchiveIterator

from crawler.policy_and_politeness.robots_policy import RobotsDecision
from crawler.writer import raw_pages
from crawler.writer.raw_pages import RawPageWriter, RawRecordError, lock_file, read_raw_record
from tests.http_doubles import fetch_result

URL = "https://example.com/docs"
AT = datetime(2026, 1, 2, 3, 4, 5, 678901, tzinfo=timezone.utc)
HTML = {"Content-Type": "text/html"}
WARC_1_1 = "http://netpreserve.org/warc/1.1/revisit/"


def answer(status=200, body=b"<p>caf\xe9 \x00\r\n\r\n</p>", headers=HTML, url=URL):
    return fetch_result(RobotsDecision.ALLOW, "Fetched", url, url,
                        status_code=status, headers=headers, body=body, fetched_at=AT)


def not_modified(headers=HTML):
    return answer(304, b"", headers)


def read(path, offset=0):
    """Return every record from offset on. warcio raises on a wrong digest."""
    records = []
    with open(path, "rb") as file:
        file.seek(offset)
        for record in ArchiveIterator(file, check_digests="raise"):
            records.append((record.rec_type, dict(record.rec_headers.headers), record.http_headers.headers,
                            record.content_stream().read()))
    return records


def read_all(directory):
    return [record for path in directory.iterdir() for record in read(path)]


@pytest.fixture
def writer(tmp_path):
    writer = RawPageWriter(tmp_path)
    yield writer
    writer.close()


def test_original_and_its_request_read_back_by_offset(writer, tmp_path):
    headers = [("Set-Cookie", "a=1"), ("X-Note", "caf\u00e9"), ("set-cookie", "b=2")]
    writer.write(answer(body=b"another page", url=URL + "/other"), None)
    raw = writer.write(answer(headers=headers), None)

    (kind, warc, http, body), (request_kind, request_warc, request_http, _) = read(
        tmp_path / raw.warc_file, raw.warc_offset)
    assert (kind, http, body) == ("response", headers, answer().body)
    assert warc["WARC-Target-URI"] == URL and warc["WARC-Date"] == "2026-01-02T03:04:05.678901Z"
    assert warc["WARC-Payload-Digest"] == raw.payload_digest and not raw.revisit
    assert request_kind == "request" and request_warc["WARC-Concurrent-To"] == warc["WARC-Record-ID"]
    assert ("User-Agent", "DevelopersEyeBot") in request_http

    # The length covers exactly this record, so FastWARC needs nothing else of the file.
    member = (tmp_path / raw.warc_file).read_bytes()[raw.warc_offset:][:raw.warc_length]
    records = FastArchiveIterator(io.BytesIO(member), parse_http=False)
    record = next(records)
    assert record.verify_block_digest() and record.reader.read().endswith(b"\r\n\r\n" + body)
    assert next(records, None) is None


def test_reader_returns_the_exact_bytes_from_every_file(tmp_path):
    writer = RawPageWriter(tmp_path, max_file_bytes=1)
    headers = [("Set-Cookie", "a=1"), ("X-Note", "caf\u00e9"), ("set-cookie", "b=2")]
    bodies = [answer().body, b"", bytes(range(256)) * 500]
    stored = [writer.write(answer(body=body, headers=headers), None) for body in bodies]
    revisit = writer.write(not_modified({"ETag": '"2"'}), stored[0])
    writer.close()
    assert len({raw.warc_file for raw in (*stored, revisit)}) == 4
    for raw, body in zip(stored, bodies):
        page = read_raw_record(tmp_path, raw)
        assert page.body == body and page.url == URL
        assert datetime.fromisoformat(page.warc_date) == AT
        assert page.head == b"HTTP/1.1 200 Test\r\nSet-Cookie: a=1\r\nX-Note: caf\xe9\r\nset-cookie: b=2"
    page = read_raw_record(tmp_path, revisit)
    assert (page.head, page.body) == (b'HTTP/1.1 304 Test\r\nETag: "2"', b"")


def _flip(content, position):
    return content[:position] + bytes([content[position] ^ 1]) + content[position + 1:]


def _repack(content, old, new):
    """Change the text inside a record and compress it again, so that the checksum is right."""
    text = gzip.decompress(content)
    assert old in text
    return gzip.compress(text.replace(old, new))


@pytest.mark.parametrize(("damage", "message"), [
    (lambda member: None, "does not exist"),
    (lambda member: b"", "ends inside the record"),
    (lambda member: member[:-1], "ends inside the record"),
    (lambda member: member[:-9] + bytes(9), "is damaged"),
    (lambda member: _flip(member, 0), "is damaged"),
    (lambda member: _flip(member, len(member) // 2), "is damaged"),
    (lambda member: _flip(member, len(member) - 6), "is damaged"),
    (lambda member: bytes(len(member)), "is damaged"),
    (lambda member: gzip.compress(b"not a WARC record"), "is damaged"),
    (lambda member: gzip.compress(b""), "is damaged"),
    (lambda member: member + member, "is damaged"),
    (lambda member: _repack(member, b"page two", b"page 2.0"), "does not match its digest"),
    (lambda member: _repack(member, b"Type: response", b"Type: resource"), "holds another record"),
], ids=["no-file", "empty-file", "cut-short", "end-overwritten", "first-byte", "middle", "checksum", "zeros",
        "not-warc", "empty-member", "two-members", "other-body", "other-type"])
def test_damaged_record_is_refused_and_its_neighbours_stay_readable(writer, tmp_path, damage, message):
    first, bad, last = (writer.write(answer(body=b"page " + name), None) for name in (b"one", b"two", b"three"))
    writer.close()
    path = tmp_path / bad.warc_file
    content = path.read_bytes()
    start, end = bad.warc_offset, bad.warc_offset + bad.warc_length
    member = damage(content[start:end])

    if member is None:
        path.unlink()
    elif len(member) < bad.warc_length and message == "ends inside the record":
        path.write_bytes(content[:start] + member)
    else:
        path.write_bytes(content[:start] + member + content[end:])
        bad = bad.model_copy(update={"warc_length": len(member)})
        assert read_raw_record(tmp_path, last.model_copy(
            update={"warc_offset": last.warc_offset + len(member) - (end - start)})).body == b"page three"
    with pytest.raises(RawRecordError, match=message):
        read_raw_record(tmp_path, bad)
    if member is not None:
        assert read_raw_record(tmp_path, first).body == b"page one"


def test_file_that_cannot_be_opened_is_not_called_missing(writer, tmp_path):
    pointer = writer.write(answer(body=b"one"), None)
    writer.close()
    (tmp_path / pointer.warc_file).unlink()
    (tmp_path / pointer.warc_file).mkdir()
    with pytest.raises(RawRecordError, match="cannot be read"):
        read_raw_record(tmp_path, pointer)


def test_pointer_to_another_record_is_refused(writer, tmp_path):
    one, two = writer.write(answer(body=b"one"), None), writer.write(answer(body=b"two"), None)
    revisit = writer.write(not_modified(), one)
    swapped = one.model_copy(update={"warc_offset": two.warc_offset, "warc_length": two.warc_length})
    for pointer in (swapped, one.model_copy(update={"revisit": True}), revisit.model_copy(update={"revisit": False})):
        with pytest.raises(RawRecordError, match="another record"):
            read_raw_record(tmp_path, pointer)


@pytest.mark.parametrize(("name", "value", "stored_name"), [
    ("Transfer-Encoding", "chunked", "X-Crawler-Transfer-Encoding"),
    ("content-length", "999", "X-Crawler-content-length"),
    ("Content-Length", "4", "Content-Length"),
    ("Content-Encoding", "br", "X-Crawler-Content-Encoding"),
    ("Content-Encoding", "identity", "Content-Encoding"),
])
def test_stored_headers_describe_the_stored_body(writer, tmp_path, name, value, stored_name):
    writer.write(answer(body=b"page", headers={name: value}), None)
    (_, _, http, body), _ = read_all(tmp_path)
    assert http == [(stored_name, value)] and body == b"page"


@pytest.mark.parametrize(("second", "profile"), [
    (not_modified({"ETag": '"2"'}), "server-not-modified"),
    (answer(headers={"ETag": '"2"'}, url=URL + "/moved"), "identical-payload-digest"),
], ids=["304", "identical-200"])
def test_same_content_becomes_a_revisit_of_the_original(writer, tmp_path, second, profile):
    original = writer.write(answer(), None)
    revisit = writer.write(second, original)
    assert revisit.revisit and revisit.payload_digest == original.payload_digest

    first, _ = read(tmp_path / original.warc_file)[:2]
    kind, warc, http, _ = read(tmp_path / revisit.warc_file, revisit.warc_offset)[0]
    assert kind == "revisit" and http == [("ETag", '"2"')]
    assert warc["WARC-Profile"] == WARC_1_1 + profile
    assert (warc["WARC-Refers-To"], warc["WARC-Refers-To-Target-URI"], warc["WARC-Refers-To-Date"]) == (
        first[1]["WARC-Record-ID"], URL, first[1]["WARC-Date"])
    assert warc["WARC-Payload-Digest"] == original.payload_digest


def test_different_bytes_are_a_new_original(writer):
    original = writer.write(answer(), None)
    changed = writer.write(answer(body=answer().body + b"<!-- build 2 -->"), original)
    assert not changed.revisit and changed.payload_digest != original.payload_digest


@pytest.mark.parametrize("damage", [
    {"warc_file": "missing.warc.gz"}, {"warc_offset": 1}, {"warc_offset": 10**9},
    {"warc_length": 10**6}, {"payload_digest": "sha256:OTHER"},
], ids=["no-file", "wrong-offset", "past-the-end", "cut-short", "other-content"])
def test_a_304_needs_a_readable_original(writer, tmp_path, caplog, damage):
    original = writer.write(answer(), None).model_copy(update=damage)
    size = sum(path.stat().st_size for path in tmp_path.iterdir())
    assert writer.write(not_modified({"Set-Cookie": "secret=1"}), original) is None
    assert sum(path.stat().st_size for path in tmp_path.iterdir()) == size
    assert "304 without a readable original" in caplog.text and "secret" not in caplog.text


def test_a_304_without_any_original_stores_nothing(writer, tmp_path):
    assert writer.write(not_modified(), None) is None
    assert list(tmp_path.iterdir()) == []


def test_identical_page_is_stored_again_when_its_original_is_gone(writer, tmp_path):
    original = writer.write(answer(), None).model_copy(update={"warc_file": "missing.warc.gz"})
    assert not writer.write(answer(), original).revisit


def test_identical_page_is_stored_again_when_the_body_of_its_original_is_damaged(writer, tmp_path):
    original = writer.write(answer(), None)
    writer.close()
    path = tmp_path / original.warc_file
    path.write_bytes(_flip(path.read_bytes(), original.warc_length - 6))
    assert not writer.can_read(original)
    again = writer.write(answer(), original)
    assert not again.revisit and writer.can_read(again)


def test_new_file_after_the_size_limit(tmp_path):
    writer = RawPageWriter(tmp_path, max_file_bytes=1)
    stored = [writer.write(answer(body=b"page %d" % number), None) for number in range(3)]
    writer.close()
    assert len({raw.warc_file for raw in stored}) == 3 and {raw.warc_offset for raw in stored} == {0}


def test_no_writer_touches_the_file_of_an_earlier_one(tmp_path):
    first = RawPageWriter(tmp_path)
    old = first.write(answer(), None)
    first.close()
    before = (tmp_path / old.warc_file).read_bytes()
    second = RawPageWriter(tmp_path)
    assert second.write(answer(), None).warc_file != old.warc_file
    second.close()
    assert (tmp_path / old.warc_file).read_bytes() == before


def test_concurrent_jobs_and_writers_keep_every_record_whole(tmp_path):
    writers = [RawPageWriter(tmp_path, max_file_bytes=20_000) for _ in range(2)]
    pages = {f"{URL}/{number}": os.urandom(500) for number in range(200)}

    def store(item):
        number, (url, body) = item
        return url, writers[number % 2].write(answer(body=body, url=url), None)

    with ThreadPoolExecutor(8) as pool:
        stored = dict(pool.map(store, enumerate(pages.items())))
    for writer in writers:
        writer.close()
    for url, raw in stored.items():
        (kind, warc, _, body), (next_kind, request, *_) = read(tmp_path / raw.warc_file, raw.warc_offset)[:2]
        assert (kind, warc["WARC-Target-URI"], body) == ("response", url, pages[url])
        assert (next_kind, request["WARC-Target-URI"]) == ("request", url)
    assert len(read_all(tmp_path)) == 400


@pytest.mark.parametrize("can_truncate", [True, False])
@pytest.mark.parametrize("failure", ["no-space", "short-write"])
def test_failed_write_raises_and_leaves_no_partial_record(tmp_path, monkeypatch, failure, can_truncate):
    broken = False

    class Disk(io.FileIO):
        def write(self, data):
            if not broken:
                return super().write(data)
            super().write(data[:20])
            if failure == "short-write":
                return 20
            raise OSError(errno.ENOSPC, "No space left on device")

        def truncate(self, size=None):
            if not can_truncate:
                raise OSError(errno.EIO, "Input/output error")
            return super().truncate(size)

    monkeypatch.setattr(io, "FileIO", Disk)
    writer = RawPageWriter(tmp_path)
    before = writer.write(answer(body=b"before"), None)
    broken = True
    with pytest.raises(OSError):
        writer.write(answer(body=b"lost"), None)
    broken = False
    after = writer.write(answer(body=b"after"), None)
    writer.close()

    assert read(tmp_path / after.warc_file, after.warc_offset)[0][3] == b"after"
    assert (after.warc_file == before.warc_file) == can_truncate
    if can_truncate:
        assert [body for kind, _, _, body in read_all(tmp_path) if kind == "response"] == [b"before", b"after"]


@pytest.fixture
def synced(monkeypatch):
    """Record every folder the writer syncs, with the names in it at that moment. Runs on any system."""
    calls = []
    monkeypatch.setattr(raw_pages, "sync_folder", lambda folder: calls.append((folder, os.listdir(folder))))
    return calls


@pytest.mark.parametrize(("max_file_bytes", "files"), [(10**9, 1), (1, 2)], ids=["same-file", "rotated"])
def test_folder_is_synced_once_for_each_new_file(tmp_path, synced, max_file_bytes, files):
    writer = RawPageWriter(tmp_path, max_file_bytes=max_file_bytes)
    first = writer.write(answer(), None)
    # The name was already there, and synced, when the first pointer came back.
    assert synced == [(tmp_path, [first.warc_file])]
    second = writer.write(answer(body=b"two"), None)
    writer.close()
    assert [folder for folder, _ in synced] == [tmp_path] * files
    assert second.warc_file in synced[-1][1]


def test_names_of_new_parent_folders_are_synced(tmp_path, synced):
    directory = tmp_path / "data" / "warc"
    writer = RawPageWriter(directory)
    writer.write(answer(), None)
    writer.close()
    assert sorted(folder for folder, _ in synced) == [tmp_path, tmp_path / "data", directory]


@pytest.mark.parametrize("failing", [".", "data", "data/warc"], ids=["top-parent", "parent", "warc-folder"])
def test_failed_folder_sync_raises_and_the_next_write_syncs_a_new_file(tmp_path, monkeypatch, failing):
    directory = tmp_path / "data" / "warc"
    broken, synced = [tmp_path / failing], []

    def sync(folder):
        if folder in broken:
            broken.remove(folder)
            raise OSError(errno.EIO, "Input/output error")
        synced.append(folder)

    monkeypatch.setattr(raw_pages, "sync_folder", sync)
    writer = RawPageWriter(directory)
    with pytest.raises(OSError, match="Input/output"):
        writer.write(answer(), None)
    [failed] = directory.iterdir()
    assert failed.stat().st_size == 0
    # The writer let the file go, so another holder can lock it.
    with io.FileIO(str(failed), "r") as file:
        lock_file(file)

    synced.clear()
    stored = writer.write(answer(), None)
    writer.close()
    assert stored.warc_file != failed.name
    # A new folder whose name is not durable yet is synced again.
    assert {directory, tmp_path / failing} <= set(synced)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows cannot sync a folder")
def test_first_write_calls_fsync_on_the_folders(tmp_path, monkeypatch):
    real, folders = os.fsync, set()

    def fsync(descriptor):
        status = os.fstat(descriptor)
        if stat.S_ISDIR(status.st_mode):
            folders.add(status.st_ino)
        real(descriptor)

    monkeypatch.setattr(os, "fsync", fsync)
    directory = tmp_path / "data" / "warc"
    writer = RawPageWriter(directory)
    writer.write(answer(), None)
    writer.close()
    assert folders == {path.stat().st_ino for path in (tmp_path, tmp_path / "data", directory)}
