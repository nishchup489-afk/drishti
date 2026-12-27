"""Keep raw pages that tests crawl out of data/warc."""
import sys

import pytest

import config.crawler


@pytest.fixture(scope="session", autouse=True)
def raw_pages_in_a_temporary_folder(tmp_path_factory):
    from crawler.writer.raw_pages import RawPageWriter

    directory = tmp_path_factory.mktemp("warc")
    writer = RawPageWriter(directory)
    with pytest.MonkeyPatch.context() as patch:
        # The jobs module builds its writer on import, which may come later.
        patch.setattr(config.crawler, "WARC_DIRECTORY", directory)
        jobs = sys.modules.get("crawler.worker.jobs.jobs")
        if jobs is not None:
            patch.setattr(jobs, "_raw_writer", writer)
        yield
    writer.close()
