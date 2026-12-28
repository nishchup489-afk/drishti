"""Compare the page pairs in examples/. README.md says how to add one."""
from datetime import datetime, timezone
from pathlib import Path

import pytest

from crawler.page_diff import diff_text
from crawler.parser.parser import parse
from crawler.processing import EXTRACTOR_VERSION, process
from db.models.document_version import DocumentVersion

EXAMPLES = Path(__file__).parent / "examples"


def read_version(path: Path, number: int) -> DocumentVersion:
    """Turn a page into the version that the crawler would save."""
    documents = process(parse(url="https://example.com/page", content=path.read_bytes(), content_type="text/html")).documents
    if not documents:
        pytest.fail(f"Drishti finds no text in {path} and would not save it", pytrace=False)
    [document] = documents
    return DocumentVersion(
        version_no=number, fetched_at=datetime(2026, 1, number, tzinfo=timezone.utc), content_hash=document.content_hash,
        title=document.title, description=document.description, body=document.body, extractor_version=EXTRACTOR_VERSION,
        metadata_={"headings": list(document.headings), "code_blocks": list(document.code_blocks)})


@pytest.mark.parametrize("folder", sorted(path for path in EXAMPLES.iterdir() if path.is_dir()), ids=lambda path: path.name)
def test_example(folder):
    text = diff_text("https://example.com/page", read_version(folder / "before.html", 1),
                     read_version(folder / "after.html", 2), show_all=False)
    # The URL and the two dates come before the first empty line.
    actual = text.split("\n\n", 1)[1].strip("\n")
    file = folder / "expected.txt"
    expected = file.read_text(encoding="utf-8").strip("\n") if file.exists() else "(there is no expected.txt)"
    if actual != expected:
        pytest.fail(f"{folder.name}: the result is not the expected one.\n\n"
                    f"--- expected.txt says ---\n{expected}\n\n--- Drishti shows ---\n{actual}\n", pytrace=False)
