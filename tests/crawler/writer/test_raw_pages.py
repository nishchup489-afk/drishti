"""WARC files written by RawPageWriter, read back by offset with FastWARC and by warcio."""
import errno
import io
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from fastwarc.warc import ArchiveIterator as FastArchiveIterator
from warcio.archiveiterator import ArchiveIterator

from crawler.policy_and_politeness.robots_policy import RobotsDecision
from crawler.writer.raw_pages import RawPageWriter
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
