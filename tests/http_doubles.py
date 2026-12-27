"""Responses for tests and benchmarks, with the exchange that a real fetch would record."""
from collections.abc import Iterable, Mapping

from crawler.fetcher.schemas import OneHopResponse
from crawler.records import FetchRecord, HttpExchange


def exchange(status: int, headers: Mapping[str, str] | Iterable[tuple[str, str]]) -> HttpExchange:
    pairs = headers.items() if isinstance(headers, Mapping) else headers
    return HttpExchange(
        request_line=b"GET /docs HTTP/1.1",
        request_headers=((b"Host", b"example.com"), (b"User-Agent", b"DevelopersEyeBot")),
        status_line=b"HTTP/1.1 %d Test" % status,
        response_headers=tuple((name.encode(), value.encode("latin-1")) for name, value in pairs),
    )


def one_hop_response(status: int, headers: Mapping[str, str] | Iterable[tuple[str, str]],
                     body: bytes = b"") -> OneHopResponse:
    """headers may be a list of pairs, to repeat a name."""
    return OneHopResponse(status, dict(headers), body, exchange(status, headers))


def fetch_result(*args, status_code: int, headers: Mapping[str, str] | Iterable[tuple[str, str]],
                 **fields) -> FetchRecord:
    return FetchRecord(*args, status_code=status_code, headers=dict(headers),
                       exchange=exchange(status_code, headers), **fields)
