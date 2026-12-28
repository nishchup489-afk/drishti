"""Delete replaced originals with `drishti raw clean`, on real WARC files and PostgreSQL.

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
import io
import os
import shutil
import sys
from datetime import timedelta
from types import SimpleNamespace

import pytest
import typer.testing
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker
from warcio.archiveiterator import ArchiveIterator

from crawler import monitor, raw_clean
from crawler.writer.raw_pages import RawPageWriter, lock_file
from db.models.crawl_attempt import CrawlAttempt
from tests.raw_site import NOT_MODIFIED, ok, page

OLD = timedelta(days=31)


class Killed(BaseException):
    """Stands for the end of the process: no cleanup code of the command runs."""


def body(number):
    """A page that does not compress, so that every original has about the same size."""
    return page(build=f"{number} " + os.urandom(3000).hex())


class History:
    """Visits of one page, and what a cleanup must leave behind."""

    def __init__(self, site):
        self.site, self.bodies = site, {}

    async def visit(self, response=None, *, age=OLD):
        """Crawl once and move the visit into the past. Returns the attempt."""
        content = body(len(self.bodies))
        _, attempt, target = await self.site.crawl(response or ok(content))
        moment = func.now() - age
        await self.site.set_attempt(attempt, started_at=moment, finished_at=moment)
        if response is None:
            self.bodies[attempt.id] = content
        self.target_id = target.id
        return attempt

    def close(self):
        """End the crawler's file, as if its last write was two days ago."""
        self.site.writer.close()
        for path in self.site.directory.glob("drishti-*"):
            self.quiet(path)

    @staticmethod
    def quiet(path, days=2):
        moment = path.stat().st_mtime - days * 86400
        os.utime(path, (moment, moment))

    async def attempts(self):
        async with self.site.factory() as session:
            return {attempt.id: attempt for attempt in await session.scalars(
                select(CrawlAttempt).where(CrawlAttempt.crawl_target_id == self.target_id))}

    async def clean(self, *, apply=True):
        """Return the results for this page's files."""
        names = {attempt.warc_file for attempt in (await self.attempts()).values()}
        results = [result async for result in raw_clean.clean(self.site.factory, self.site.directory, apply=apply)]
        return [result for result in results if result.name in names]

    def files(self):
        return {path.name: path.read_bytes() for path in self.site.directory.iterdir()}

    async def check_every_pointer(self):
        """Read every record the database points to. Returns the IDs of the stored originals."""
        stored = set()
        for id, attempt in (await self.attempts()).items():
            if attempt.warc_file is None:
                continue
            kind, _, _, content = self.site.record(attempt)
            if kind == "response":
                assert content == self.bodies[id]
                stored.add(id)
        return stored

    async def check_only_needed_files(self):
        used = {attempt.warc_file for attempt in (await self.attempts()).values()} - {None}
        assert set(self.files()) - {"clean.lock"} == used


@pytest.fixture
def history(site):
    return History(site)


async def snapshot(history):
    return {id: (attempt.warc_file, attempt.warc_offset, attempt.warc_length, attempt.payload_digest)
            for id, attempt in (await history.attempts()).items()}, history.files()


async def mixed(history):
    """Two replaced originals, a revisit of the second one, and the newest original."""
    first, second = await history.visit(), await history.visit()
    revisit = await history.visit(NOT_MODIFIED)
    third = await history.visit()
    history.close()
    return first, second, revisit, third


async def whole_file(history):
    """Two replaced originals in one file, and the newest original in another."""
    first, second = await history.visit(), await history.visit()
    history.site.writer.close()
    third = await history.visit()
    history.close()
    return first, second, third


async def test_preview_changes_nothing_and_matches_the_real_run(history):
    await mixed(history)
    before = await snapshot(history)
    stat = {path.name: path.stat().st_mtime_ns for path in history.site.directory.iterdir()}
    preview = await history.clean(apply=False)
    assert await snapshot(history) == before
    assert {path.name: path.stat().st_mtime_ns for path in history.site.directory.iterdir()} == stat

    size = sum(map(len, before[1].values()))
    done = await history.clean()
    assert done == preview and [(result.removable, result.kept) for result in done] == [(2, 2)]
    after = sum(len(content) for name, content in history.files().items())
    assert done[0].size == size and done[0].freed == size - after > size / 2


async def test_mixed_file_keeps_exactly_the_right_records(history):
    first, second, revisit, third = await mixed(history)
    before = await history.attempts()
    old = history.files()[first.warc_file]
    await history.clean()

    attempts = await history.attempts()
    assert await history.check_every_pointer() == {third.id}
    await history.check_only_needed_files()
    for attempt in (first, second):
        now = attempts[attempt.id]
        assert (now.warc_file, now.warc_offset, now.warc_length) == (None, None, None)
        assert now.payload_digest == attempt.payload_digest
    # Everything but the pointers stays as it was.
    pointer = {"warc_file", "warc_offset", "warc_length"}
    columns = {column.key for column in CrawlAttempt.__table__.columns} - pointer
    for id, attempt in attempts.items():
        assert {key: getattr(attempt, key) for key in columns} == {key: getattr(before[id], key) for key in columns}
    assert attempts[revisit.id].warc_refers_to_id == second.id

    # The new file holds the old bytes of both records, each followed by its request.
    name = attempts[third.id].warc_file
    assert name == attempts[revisit.id].warc_file != first.warc_file
    new = history.files()[name]
    assert new == old[revisit.warc_offset:]
    with open(history.site.directory / name, "rb") as file:
        assert [record.rec_type for record in ArchiveIterator(file, check_digests="raise")] == [
            "revisit", "request", "response", "request"]
    assert await history.site.documents() == 1

    # Nothing is left for a second run, and the crawler goes on as before.
    assert await history.clean() == []
    await history.site.crawl(NOT_MODIFIED)
    assert history.site.sent == ['"1"']


async def test_file_with_nothing_to_keep_is_deleted(history):
    first, _, third = await whole_file(history)
    size = len(history.files()[first.warc_file])
    assert await history.clean() == [raw_clean.FileResult(first.warc_file, 2, 0, size, size)]
    assert await history.check_every_pointer() == {third.id}
    await history.check_only_needed_files()


@pytest.mark.parametrize(("age", "goes"), [
    (timedelta(days=30), True), (timedelta(days=30) - timedelta(minutes=5), False),
], ids=["30-days", "just-under"])
async def test_the_30_days_start_when_the_newer_original_was_stored(history, age, goes):
    # The age of the old original itself does not matter.
    first = await history.visit(age=timedelta(days=400))
    second = await history.visit(age=age)
    history.close()
    await history.clean()
    assert await history.check_every_pointer() == ({second.id} if goes else {first.id, second.id})


@pytest.mark.parametrize(("age", "goes"), [
    (timedelta(days=30), True), (timedelta(days=30) - timedelta(microseconds=1), False),
], ids=["exactly-30-days", "one-microsecond-less"])
async def test_exactly_30_days_is_enough(history, monkeypatch, age, goes):
    first = await history.visit()
    second = await history.visit()
    history.close()
    async with history.site.factory.kw["bind"].connect() as connection, connection.begin():
        # now() stands still inside one transaction. Sessions on this connection only
        # make savepoints in it, so the cleanup sees the same now() and the edge is exact.
        monkeypatch.setattr(history.site, "factory", async_sessionmaker(
            connection, expire_on_commit=False, join_transaction_mode="create_savepoint"))
        await history.site.set_attempt(second, started_at=func.now() - age, finished_at=func.now() - age)
        await history.clean()
        assert await history.check_every_pointer() == ({second.id} if goes else {first.id, second.id})


async def test_newest_original_stays_whatever_its_age(history):
    only = await history.visit(age=timedelta(days=4000))
    for _ in range(2):
        await history.visit(NOT_MODIFIED, age=timedelta(days=3000))
    history.close()
    assert await history.clean() == []
    assert await history.check_every_pointer() == {only.id}


async def test_a_newer_revisit_does_not_replace_an_original(history):
    first = await history.visit()
    await history.visit(NOT_MODIFIED)
    await history.visit(ok(history.bodies[first.id]))
    history.close()
    assert await history.clean() == []


async def test_a_page_without_a_known_newest_original_keeps_everything(history):
    await mixed(history)
    await history.site.set_target(raw_attempt_id=None)
    assert await history.clean() == []


async def test_original_goes_after_its_replacement_went_first(history):
    """The digest of a deleted original still says when it replaced the one before it."""
    first = await history.visit()
    history.site.writer.close()
    second = await history.visit()
    history.site.writer.close()
    third = await history.visit()
    history.close()
    path = history.site.directory / first.warc_file
    path.rename(path.with_suffix(".away"))
    assert {result.name: result.skipped for result in await history.clean()} == {
        first.warc_file: "the file is missing", second.warc_file: None}
    path.with_suffix(".away").rename(path)
    # The third is now too young to count, so only the deleted second one does.
    await history.site.set_attempt(third, finished_at=func.now(), started_at=func.now())
    await history.clean()
    assert await history.check_every_pointer() == {third.id}


@pytest.mark.parametrize("kept", [3, 6])
async def test_file_is_rewritten_only_if_enough_can_go(history, kept):
    first = await history.visit()
    await history.visit()
    for _ in range(kept - 1):
        await history.visit(age=timedelta(days=1))
    history.close()
    [result] = await history.clean()
    # One of four equal originals is 25%, one of seven is 14%.
    assert (result.skipped is None) == (kept == 3)
    assert (first.id not in await history.check_every_pointer()) == (kept == 3)
    assert kept == 3 or "a rewrite needs 20%" in str(result.skipped)


def _kill_in_note(monkeypatch):
    def dump(content, file):
        file.write('{"new_f')
        raise Killed
    monkeypatch.setattr(raw_clean, "json", SimpleNamespace(dump=dump, loads=raw_clean.json.loads))


def _kill_before(name):
    def patch(monkeypatch):
        def stop(*args, **kwargs):
            raise Killed
        monkeypatch.setattr(raw_clean, name, stop)
    return patch


def _kill_in_copy(monkeypatch):
    real, calls = raw_clean.read_raw_members, []

    def read(*args):
        calls.append(1)
        if len(calls) == 2:
            raise Killed
        return real(*args)
    monkeypatch.setattr(raw_clean, "read_raw_members", read)


def _kill_after(name):
    def patch(monkeypatch):
        real = getattr(raw_clean, name)

        def then_stop(*args):
            real(*args)
            raise Killed

        async def switch_then_stop(*args):
            await real(*args)
            raise Killed
        monkeypatch.setattr(raw_clean, name, switch_then_stop if name == "_switch" else then_stop)
    return patch


_KILLS = {
    "in-note": (_kill_in_note, False), "after-note": (_kill_after("_write_note"), False),
    "in-copy": (_kill_in_copy, False), "after-copy": (_kill_after("_copy"), False),
    "in-transaction": (_kill_before("_points_to"), False),
    "after-commit": (_kill_after("_switch"), True), "after-delete": (_kill_after("_delete"), True),
}


@pytest.mark.parametrize(("step", "rewrite"), [
    *((step, True) for step in _KILLS),
    # Nothing is copied when the whole file goes.
    *((step, False) for step in _KILLS if "copy" not in step),
])
async def test_killed_cleanup_loses_nothing_and_the_next_run_finishes(history, monkeypatch, raw_command, step, rewrite):
    kill, saved = _KILLS[step]
    first, second, *_, third = await (mixed if rewrite else whole_file)(history)
    with monkeypatch.context() as patch:
        kill(patch)
        with pytest.raises(Killed):
            await history.clean()
    assert await history.check_every_pointer() == ({third.id} if saved else {first.id, second.id, third.id})
    assert raw_clean.interrupted(history.site.directory) == 1
    before = await snapshot(history)
    result = await raw_command("clean")
    assert "interrupted in 1 files" in result.stdout and await snapshot(history) == before

    result = await raw_command("clean", "--apply")
    assert result.exit_code == 0, result.output
    assert await history.check_every_pointer() == {third.id}
    await history.check_only_needed_files()


@pytest.mark.parametrize("step", ["_write_note", "_copy"])
async def test_full_disk_undoes_the_copy_and_goes_on(history, monkeypatch, step):
    first = await history.visit()
    await history.visit()
    history.close()
    before = await snapshot(history)

    def full(path, new_name, _):
        if step == "_copy":
            (path / new_name).write_bytes(b"part")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(raw_clean, step, full)
    [result] = await history.clean()
    assert result.name == first.warc_file and "No space left" in result.skipped
    pointers, files = await snapshot(history)
    del files["clean.lock"]
    assert (pointers, files) == before


async def test_rewrite_leaves_room_on_the_disk(history, monkeypatch):
    await mixed(history)
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=1_000_000_000))
    [result] = await history.clean()
    assert "less than 1 GB" in result.skipped and len(await history.check_every_pointer()) == 3


@pytest.mark.parametrize("request_record", [False, True], ids=["response", "request"])
async def test_damaged_record_to_keep_stops_only_its_own_file(history, request_record):
    first, _, revisit, _ = await mixed(history)
    # Another file with an original that can go.
    fourth = await history.visit()
    history.close()
    await history.visit()
    history.close()
    path = history.site.directory / revisit.warc_file
    content = bytearray(path.read_bytes())
    content[revisit.warc_offset + revisit.warc_length + (20 if request_record else -6)] ^= 1
    path.write_bytes(content)

    for apply in (False, True):
        results = {result.name: result for result in await history.clean(apply=apply)}
        assert f"the record of attempt {revisit.id} must stay but is damaged" in results[path.name].skipped
        assert results[fourth.warc_file].skipped is None
    assert path.read_bytes() == content
    attempts = await history.attempts()
    assert attempts[first.id].warc_file == attempts[revisit.id].warc_file == path.name
    assert attempts[fourth.id].warc_file is None
    assert not list(history.site.directory.glob("*.clean"))


async def test_damaged_original_that_goes_does_not_matter(history):
    first, _, _, third = await mixed(history)
    history.site.damage(first)
    [result] = await history.clean()
    assert result.skipped is None and await history.check_every_pointer() == {third.id}


async def test_damaged_copy_is_thrown_away(history, monkeypatch):
    first, second, _, third = await mixed(history)
    real = os.fsync

    def damage(descriptor):
        real(descriptor)
        for path in history.site.directory.glob("drishti-*.warc.gz"):
            if path.name != first.warc_file and (content := path.read_bytes()):
                path.write_bytes(content[:-20] + bytes(20))

    monkeypatch.setattr(os, "fsync", damage)
    [result] = await history.clean()
    assert "its copy is not correct" in result.skipped
    assert await history.check_every_pointer() == {first.id, second.id, third.id}
    await history.check_only_needed_files()


async def test_file_of_a_running_crawler_is_left_alone(history):
    await mixed(history)
    # The crawler starts another file, which stays open.
    await history.visit()
    fifth = await history.visit()
    path = history.site.directory / fifth.warc_file
    history.quiet(path, days=40)
    [busy] = [result for result in await history.clean() if result.name == fifth.warc_file]
    assert "a running crawler still has it open" in busy.skipped
    # The crawler can go on writing to it.
    sixth = await history.visit()
    assert sixth.warc_file == fifth.warc_file
    assert {fifth.id, sixth.id} <= await history.check_every_pointer()


@pytest.mark.parametrize(("lease", "started", "waits"), [
    (5, 0, True), (-30, 0, True), (-61, 0, False), (5, 120, False),
], ids=["running", "lease-just-over", "lease-over", "started-later"])
async def test_a_record_that_is_not_saved_yet_blocks_its_file(history, lease, started, waits):
    """lease and started are minutes from now and from the last write."""
    await mixed(history)
    minutes = timedelta(minutes=1)
    async with history.site.factory() as session, session.begin():
        written = max(path.stat().st_mtime for path in history.site.directory.iterdir())
        session.add(CrawlAttempt(
            crawl_target_id=history.target_id, started_at=func.to_timestamp(written) + started * minutes,
            lease_until=func.now() + lease * minutes))
    [result] = await history.clean()
    assert (result.skipped is not None and "not saved yet" in result.skipped) == waits


async def test_pointer_that_changes_during_the_copy_changes_nothing(history, monkeypatch):
    *_, third = await mixed(history)
    before = await snapshot(history)

    async def switch(*args, real=raw_clean._switch):
        await history.site.set_attempt(third, warc_offset=third.warc_offset + 1)
        await real(*args)

    monkeypatch.setattr(raw_clean, "_switch", switch)
    [result] = await history.clean()
    assert "changed while it was being copied" in result.skipped
    await history.site.set_attempt(third, warc_offset=third.warc_offset)
    pointers, files = await snapshot(history)
    del files["clean.lock"]
    assert (pointers, files) == before


async def test_new_pointer_during_the_copy_changes_nothing(history, monkeypatch):
    first, _, _, third = await mixed(history)

    async def switch(*args, real=raw_clean._switch):
        async with history.site.factory() as session, session.begin():
            session.add(CrawlAttempt(
                crawl_target_id=history.target_id, finished_at=func.now(), warc_file=third.warc_file,
                warc_offset=third.warc_offset, warc_length=third.warc_length, payload_digest=third.payload_digest))
        await real(*args)

    monkeypatch.setattr(raw_clean, "_switch", switch)
    [result] = await history.clean()
    assert "changed while it was being copied" in result.skipped
    assert (await history.attempts())[first.id].warc_file == third.warc_file
    await history.check_only_needed_files()


async def test_original_that_became_the_newest_again_stays(history, monkeypatch):
    first, *_ = await mixed(history)

    async def switch(*args, real=raw_clean._switch):
        await history.site.set_target(raw_attempt_id=first.id)
        await real(*args)

    monkeypatch.setattr(raw_clean, "_switch", switch)
    [result] = await history.clean()
    assert "changed while it was being copied" in result.skipped
    assert first.id in await history.check_every_pointer()


async def test_file_whose_rows_changed_after_the_overview_is_skipped(history, monkeypatch):
    await mixed(history)
    real = raw_clean._is_locked

    def look(path):
        monkeypatch.setattr(raw_clean, "REPLACED_ORIGINAL_PERIOD", timedelta(days=4000))
        return real(path)

    monkeypatch.setattr(raw_clean, "_is_locked", look)
    [result] = await history.clean()
    assert result.skipped == "its records changed meanwhile"


async def test_two_cleanups_at_once(history, raw_command):
    await mixed(history)
    before = await snapshot(history)
    with io.FileIO(str(history.site.directory / "clean.lock"), "a") as other:
        lock_file(other)
        result = await raw_command("clean", "--apply")
        assert result.exit_code == 1 and "Another cleanup is running" in result.stderr
        assert (await snapshot(history))[0] == before[0]
        assert (await raw_command("clean")).exit_code == 0
    assert (await raw_command("clean", "--apply")).exit_code == 0
    await history.check_only_needed_files()


async def test_old_file_that_someone_reads_goes_in_the_next_run(history, monkeypatch, raw_command):
    first, _, _, third = await mixed(history)
    path = history.site.directory / first.warc_file
    monkeypatch.setattr(raw_clean, "_DELETE_TRIES", 2)
    with monkeypatch.context() as patch:
        # Windows refuses to delete an open file. Elsewhere, pretend that it does.
        if sys.platform != "win32":
            real = raw_clean._delete
            patch.setattr(raw_clean, "_delete", lambda file: file != path and real(file))
        with open(path, "rb"):
            result = await raw_command("clean", "--apply")
            assert result.exit_code == 0 and "the next run deletes it" in result.stdout
            assert await history.check_every_pointer() == {third.id} and path.exists()
            result = await raw_command("clean", "--apply")
            assert "still has a file of its earlier cleanup open" in result.stdout and path.exists()
    await raw_command("clean", "--apply")
    await history.check_only_needed_files()


async def test_file_with_an_unfinished_cleanup_waits(history, monkeypatch):
    """The copy could not be removed, so the old file must not be copied a second time."""
    first, *_ = await mixed(history)
    with monkeypatch.context() as patch:
        _kill_after("_copy")(patch)
        with pytest.raises(Killed):
            await history.clean()
    monkeypatch.setattr(raw_clean, "_delete", lambda path: False)
    [result] = await history.clean()
    assert "still has a file" in result.skipped and result.removable == 0
    assert len(await history.check_every_pointer()) == 3


async def test_note_never_deletes_a_file_that_is_in_use_again(history):
    """A crawler older than the file lock could add a record between the change and the deletion."""
    first, second, _, third = await mixed(history)
    await history.site.set_attempt(first, warc_file=None, warc_offset=None, warc_length=None)
    note = history.site.directory / f"{third.warc_file}.clean"
    note.write_text(f'{{"new_file": null, "attempt_id": {first.id}, "digest": "{first.payload_digest}"}}')
    await history.clean()
    assert await history.check_every_pointer() == {third.id} and not note.exists()


@pytest.mark.parametrize("change", ["digest", "attempt", "names"])
async def test_note_of_another_database_stops_the_cleanup(history, change, raw_command):
    first, *_ = await mixed(history)
    before = await snapshot(history)
    id = 2**60 if change == "attempt" else first.id
    digest = "sha256:OTHER" if change == "digest" else first.payload_digest
    new = "../other.warc.gz" if change == "names" else "drishti-20260101T000000Z-1-00000000.warc.gz"
    (history.site.directory / f"{first.warc_file}.clean").write_text(
        f'{{"new_file": "{new}", "attempt_id": {id}, "digest": "{digest}"}}')
    result = await raw_command("clean", "--apply")
    assert result.exit_code == 1
    assert ("not made by this command" if change == "names" else "does not belong to this database") in result.stderr
    assert (await snapshot(history))[0] == before[0] and first.warc_file in history.files()


async def test_only_files_with_the_crawlers_names_are_touched(history, tmp_path):
    first, second, _, _ = await mixed(history)
    outside = tmp_path / "drishti-20260101T000000Z-1-00000000.warc.gz"
    outside.write_bytes(b"mine")
    await history.site.set_attempt(first, warc_file=f"../{outside.name}")
    await history.site.set_attempt(second, warc_file="notes.warc.gz")
    results = await history.clean()
    assert {result.name for result in results} == {f"../{outside.name}", "notes.warc.gz"}
    assert all("does not make files with this name" in result.skipped for result in results)
    assert outside.read_bytes() == b"mine"


async def test_files_the_database_does_not_know_stay(history):
    """They could belong to another database, or to a newer state than a restored backup."""
    await mixed(history)
    unknown = history.site.directory / "drishti-20260101T000000Z-1-00000000.warc.gz"
    unknown.write_bytes(b"unknown")
    await history.clean()
    assert unknown.read_bytes() == b"unknown"


async def test_show_after_a_cleanup(history, raw_command):
    first = await history.visit(age=timedelta(days=90))
    revisit = await history.visit(NOT_MODIFIED, age=timedelta(days=80))
    second = await history.visit(age=timedelta(days=60))
    latest = await history.visit(NOT_MODIFIED, age=timedelta(days=50))
    history.close()
    [result] = await history.clean()
    assert result.skipped is None and (await history.attempts())[second.id].warc_file != second.warc_file

    async def show(attempt):
        moment = (await history.attempts())[attempt.id].started_at.isoformat()
        return await raw_command("show", history.site.url, "--at", moment)

    for attempt in (second, latest):
        result = await show(attempt)
        assert result.exit_code == 0 and result.stdout_bytes == history.bodies[second.id]
    result = await show(first)
    assert result.exit_code == 1 and result.stdout_bytes == b""
    assert "had a copy that is no longer stored. No earlier visit has one" in result.stderr
    result = await show(revisit)
    assert result.exit_code == 1 and "the earlier copy it refers to is no longer stored" in result.stderr


async def test_show_finds_a_record_that_moves_after_the_lookup(history, raw_command, monkeypatch):
    *_, third = await mixed(history)
    real, results = monitor._load_visit, []

    async def load_then_clean(*args):
        found = await real(*args)
        if not results:
            # The cleanup finishes between the lookup and the read. It needs its own connections.
            results.extend([result async for result in raw_clean.clean(
                monitor.SessionFactory, history.site.directory, apply=True)])
        return found

    monkeypatch.setattr(monitor, "_load_visit", load_then_clean)
    result = await raw_command("show", history.site.url)
    assert any(result.name == third.warc_file and result.skipped is None for result in results)
    assert result.exit_code == 0 and result.stdout_bytes == history.bodies[third.id]


async def test_command_output(history, raw_command):
    first, *_ = await mixed(history)
    result = await raw_command("clean")
    assert result.exit_code == 0 and "Nothing is changed. Add --apply" in result.stdout
    assert f"{first.warc_file}: 2 replaced originals, rewrite with 2 other records, frees" in result.stdout
    assert "Would delete 2 replaced originals in 1 files" in result.stdout
    result = await raw_command("clean", "--apply")
    assert "Deleted 2 replaced originals in 1 files and freed" in result.stdout
    assert "Deleted 0 replaced originals in 0 files and freed 0 bytes" in (await raw_command("clean", "--apply")).stdout


@pytest.mark.parametrize(("count", "text"), [
    (999, "999 bytes"), (1_500, "1.5 KB"), (2_000_000, "2.0 MB"), (3_100_000_000, "3.1 GB"),
])
def test_sizes_are_readable(monkeypatch, tmp_path, count, text):
    async def clean(session_factory, directory, *, apply):
        yield raw_clean.FileResult("a.warc.gz", 1, size=count, freed=count)

    async def dispose():
        pass

    monkeypatch.setattr(monitor, "clean_raw", clean)
    monkeypatch.setattr(monitor, "engine", SimpleNamespace(dispose=dispose))
    monkeypatch.setattr(monitor, "WARC_DIRECTORY", tmp_path)
    result = typer.testing.CliRunner().invoke(monitor.app, ["raw", "clean"])
    assert result.exit_code == 0, result.output
    assert f"frees {text} of {text}\n" in result.stdout
    assert f"and free {text}. " in result.stdout


async def test_missing_folder(history, raw_command, monkeypatch, tmp_path):
    monkeypatch.setattr(monitor, "WARC_DIRECTORY", tmp_path / "nothing")
    assert (await raw_command("clean")).exit_code == 0
    result = await raw_command("clean", "--apply")
    assert result.exit_code == 1 and "There is no folder" in result.stderr
    assert not (tmp_path / "nothing").exists()


async def test_lost_database_connection_can_be_repeated(history, raw_command, monkeypatch):
    first, second, _, third = await mixed(history)
    with monkeypatch.context() as patch:
        async def refuse(*args):
            raise OperationalError("UPDATE", {}, ConnectionResetError())
        patch.setattr(raw_clean, "_switch", refuse)
        result = await raw_command("clean", "--apply")
    assert result.exit_code == 1 and "Run the command again" in result.stderr
    assert await history.check_every_pointer() == {first.id, second.id, third.id}
    assert (await raw_command("clean", "--apply")).exit_code == 0
    assert await history.check_every_pointer() == {third.id}
    await history.check_only_needed_files()


def test_writer_that_cannot_lock_its_file_stores_nothing(tmp_path, monkeypatch):
    from crawler.writer import raw_pages
    from tests.crawler.writer.test_raw_pages import answer

    def refuse(file):
        raise OSError("no locks here")

    monkeypatch.setattr(raw_pages, "lock_file", refuse)
    with pytest.raises(OSError, match="no locks"):
        RawPageWriter(tmp_path).write(answer(), None)
