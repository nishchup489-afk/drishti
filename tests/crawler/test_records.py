import pytest
from pydantic import ValidationError

from crawler.parser.schemas import ParsedDocument as LegacyParsedDocument
from crawler.policy_and_politeness.policy_coordinator import FetchResult
from crawler.processing import process_document
from crawler.records import Change, FetchRecord, ParsedDocument, RobotsDecision, Version


URL = "https://example.com/docs"


def test_fetch_record_round_trips_binary_payload_and_freezes_headers():
    headers = {"content-type": "application/xml"}
    record = FetchResult(RobotsDecision.ALLOW, "Fetched", URL, URL, headers=headers, body=b"\xff\xcc")
    headers["content-type"] = "text/plain"

    assert isinstance(record, FetchRecord)
    assert record.headers["content-type"] == "application/xml"
    assert FetchRecord.model_validate_json(record.model_dump_json()) == record
    with pytest.raises(TypeError):
        record.headers["content-type"] = "text/html"


def test_parsed_record_and_version_freeze_nested_metadata_and_validate_copies():
    metadata = {"nested": {"tags": ["python"]}}
    parsed = LegacyParsedDocument(URL, title="Python guide", body="Useful documentation.", metadata=metadata)
    metadata["nested"]["tags"].append("alias")
    assert isinstance(parsed, ParsedDocument)
    assert parsed.metadata["nested"]["tags"] == ("python",)
    with pytest.raises(TypeError):
        parsed.metadata["nested"]["tags"] += ("alias",)

    copied = parsed.model_copy(update={"metadata": {"nested": {"tags": ["updated"]}}})
    assert copied.metadata["nested"]["tags"] == ("updated",)
    assert parsed.metadata["nested"]["tags"] == ("python",)
    with pytest.raises(ValidationError):
        parsed.model_copy(update={"schema_version": 2})

    version = Version.model_validate(process_document(parsed))
    assert version.metadata_dict()["nested"]["tags"] == ["python"]
    assert Version.model_validate_json(version.model_dump_json()) == version
    assert ParsedDocument.model_validate_json(parsed.model_dump_json()) == parsed


@pytest.mark.parametrize("record", [
    FetchRecord(RobotsDecision.ALLOW, "Fetched", URL, URL),
    ParsedDocument(URL),
    Version(url=URL, canonical_url=URL, document_type="documentation", title="Python",
            description=None, body="Useful documentation.", author=None, content_hash="new"),
    Change(document_id=1, canonical_url=URL, kind="updated",
           previous_content_hash="old", content_hash="new"),
])
def test_records_require_supported_schema_version_and_are_frozen(record):
    assert record.model_dump()["schema_version"] == 1
    with pytest.raises(ValidationError):
        record.schema_version = 2
    with pytest.raises(ValidationError):
        type(record).model_validate({**record.model_dump(), "schema_version": 2})
    with pytest.raises(ValidationError):
        type(record).model_validate({**record.model_dump(), "schema_version": True})
    assert type(record).model_validate_json(record.model_dump_json()) == record
