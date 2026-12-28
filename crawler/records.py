"""Versioned records exchanged by Drishti's crawler stages."""

from collections.abc import Mapping
from datetime import datetime, timezone
from enum import StrEnum
from math import isfinite
from types import MappingProxyType
from typing import Annotated, Any, ClassVar, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PlainSerializer,
    PositiveInt,
    field_validator,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _freeze_json(value):
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("Metadata keys must be strings")
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(item) for item in value)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and isfinite(value):
        return value
    raise ValueError("Metadata must contain JSON values")


def _plain_json(value):
    if isinstance(value, Mapping):
        return {key: _plain_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain_json(item) for item in value]
    return value


Metadata = Annotated[
    Mapping[str, Any],
    AfterValidator(_freeze_json),
    PlainSerializer(_plain_json, return_type=dict[str, Any]),
]
Headers = Annotated[
    Mapping[str, str],
    AfterValidator(MappingProxyType),
    PlainSerializer(dict, return_type=dict[str, str]),
]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", validate_default=True)
    schema_version: Literal[1] = 1
    _positional_fields: ClassVar[tuple[str, ...]] = ()

    @field_validator("schema_version", mode="before")
    @classmethod
    def _check_version_type(cls, value):
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value

    def __init__(self, *args, **data):
        # Preserve the positional constructors of the former dataclasses.
        if len(args) > len(self._positional_fields):
            raise TypeError(f"Too many positional arguments for {type(self).__name__}")
        for name, value in zip(self._positional_fields, args):
            if name in data:
                raise TypeError(f"Multiple values for {name}")
            data[name] = value
        super().__init__(**data)

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        # Pydantic's default update path bypasses validation and could put
        # mutable data back into a frozen record.
        if update is not None or deep:
            return type(self).model_validate({**self.model_dump(), **(update or {})})
        return super().model_copy()


class RobotsDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    DEFER = "defer"


class HttpExchange(_Record):
    """One request and its response head, as bytes and before any merging.

    Both header lists keep their order, their case and repeated names.
    """

    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    request_line: bytes
    request_headers: tuple[tuple[bytes, bytes], ...]
    status_line: bytes
    response_headers: tuple[tuple[bytes, bytes], ...]


class FetchRecord(_Record):
    """The outcome and payload of one policy-checked fetch."""

    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")
    _positional_fields = (
        "decision", "reason", "requested_url", "final_url", "redirect_chain",
        "status_code", "headers", "body", "retry_after_seconds", "sitemap_urls",
    )

    decision: RobotsDecision
    reason: str
    requested_url: str
    final_url: str
    redirect_chain: tuple[str, ...] = ()
    status_code: int | None = None
    headers: Headers = Field(default_factory=dict)
    body: bytes = b""
    retry_after_seconds: float | None = None
    sitemap_urls: tuple[str, ...] = ()
    fetched_at: AwareDatetime = Field(default_factory=_utc_now)
    # The last hop's request and response; None when no response was received.
    exchange: HttpExchange | None = None


class RawRecord(_Record):
    """Where one WARC record is stored, and the digest of the page body it stands for."""

    warc_file: str
    warc_offset: NonNegativeInt
    warc_length: PositiveInt
    payload_digest: str
    # A revisit holds no body. It refers to the original that has the same content.
    revisit: bool = False


class StoredResponse(_Record):
    """One response read back from a WARC file and checked."""

    record_id: str
    url: str
    warc_date: str
    # Status line and headers as stored, without the blank line that ends them.
    head: bytes
    # Empty for a revisit, whose body is in its original.
    body: bytes


class ParsedDocument(_Record):
    """One extracted document before normalization and classification."""

    _positional_fields = (
        "url", "title", "description", "body", "author", "canonical_url_hint",
        "published_at", "headings", "code_blocks", "metadata",
    )

    url: str
    title: str | None = None
    description: str | None = None
    body: str = ""
    author: str | None = None
    canonical_url_hint: str | None = None
    published_at: datetime | None = None
    headings: tuple[str, ...] = ()
    code_blocks: tuple[str, ...] = ()
    metadata: Metadata = Field(default_factory=dict)

    def metadata_dict(self) -> dict[str, Any]:
        return _plain_json(self.metadata)


class Version(_Record):
    """The content snapshot offered to the document writer."""

    model_config = ConfigDict(from_attributes=True)

    url: str
    canonical_url: str
    document_type: str
    title: str | None
    description: str | None
    body: str
    author: str | None
    content_hash: str
    published_at: datetime | None = None
    headings: tuple[str, ...] = ()
    code_blocks: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    metadata: Metadata = Field(default_factory=dict)
    fetched_at: AwareDatetime = Field(default_factory=_utc_now)

    def metadata_dict(self) -> dict[str, Any]:
        return _plain_json(self.metadata)


class Change(_Record):
    """A content change selected by the writer within a crawl attempt."""

    document_id: PositiveInt
    canonical_url: str
    kind: Literal["created", "updated"]
    previous_content_hash: str | None = None
    content_hash: str
    detected_at: AwareDatetime = Field(default_factory=_utc_now)
