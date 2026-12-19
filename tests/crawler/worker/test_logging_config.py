import logging
import os
import subprocess
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from crawler.worker.logging_config import setup_logging


def test_production_logging_creates_no_file_and_quiets_sql(monkeypatch, tmp_path):
    root = logging.getLogger()
    previous, level = root.handlers[:], root.level
    sql = logging.getLogger("sqlalchemy.engine")
    http = logging.getLogger("httpx")
    crawler = logging.getLogger("crawler")
    levels = [logger.level for logger in (sql, http, crawler)]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CRAWLER_LOG_TO_FILE", "false")
    try:
        setup_logging()
        assert not (tmp_path / "logs").exists()
        assert not any(isinstance(handler, RotatingFileHandler) for handler in root.handlers)
        assert sql.level == http.level == logging.WARNING
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers, root.level = previous, level
        for logger, old in zip((sql, http, crawler), levels):
            logger.setLevel(old)


def test_console_logs_malformed_sitemap_exception():
    code = """
import logging
from config.crawler_logging import setup_logging
from crawler.parser.errors import MalformedContentError
from crawler.parser.sitemap import parse_sitemap

setup_logging()
try:
    parse_sitemap(b'\\n<?xml version="1.0"?><urlset/>')
except MalformedContentError:
    logging.getLogger('crawler.worker.jobs').exception('Crawl pipeline failed: target_id=1')
else:
    raise AssertionError('Invalid XML was accepted')
"""
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[3],
        env={**os.environ, "CRAWLER_LOG_TO_FILE": "false", "COLUMNS": "140"},
        capture_output=True, text=True, check=True, timeout=20,
    )
    assert "--- Logging error ---" not in result.stderr, result.stderr
    assert "Crawl pipeline failed: target_id=1" in result.stdout
    assert "XML or text declaration not at start of entity" in result.stdout
    assert "MalformedContentError: Invalid or unsafe sitemap XML" in result.stdout
