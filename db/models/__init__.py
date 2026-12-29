"""Register all Drishti tables with the shared SQLAlchemy metadata."""

from .crawl_attempt import CrawlAttempt
from .crawl_host import CrawlHost
from .crawl_monitor import CrawlEvent, CrawlWorker, IndexerWorker
from .crawler_frontier import CrawlTarget
from .document_version import DocumentVersion
from .documents import Document
from .robot_cache import RobotsCache
from .search_index import SearchIndex
from .search_terms import SearchTerm, VocabularyChange
from .source import Source
from .version_change import VersionChange

__all__ = [
    "CrawlAttempt",
    "CrawlEvent",
    "CrawlHost",
    "CrawlTarget",
    "CrawlWorker",
    "Document",
    "DocumentVersion",
    "IndexerWorker",
    "RobotsCache",
    "SearchIndex",
    "SearchTerm",
    "Source",
    "VersionChange",
    "VocabularyChange",
]
