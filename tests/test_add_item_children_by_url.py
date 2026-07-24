"""Tests for zotero_add_item_children_by_url (server.add_item_children_by_url)."""

import pytest

from zotero_mcp import server
from zotero_mcp.tools import write
from test_add_item_children import (
    FakeZoteroForChildren,
    _parent_item,
    _attachment_child,
    _patch_hybrid_mode,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class FakeDownloadResponse:
    """Stub for the requests.Response returned by _guarded_pdf_get."""

    def __init__(self, content=b"x" * 2000, headers=None, status_code=200):
        self._content = content
        self.headers = headers or {"Content-Type": "application/pdf"}
        self.status_code = status_code
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size=8192):
        for i in range(0, len(self._content), chunk_size):
            yield self._content[i:i + chunk_size]

    def close(self):
        self.closed = True


def _patch_download(monkeypatch, resp):
    """Patch the SSRF-guarded GET to return the given response (or None)."""
    monkeypatch.setattr(
        "zotero_mcp.tools._helpers._guarded_pdf_get",
        lambda url, ctx: resp,
    )


@pytest.fixture(autouse=True)
def sleeps(monkeypatch):
    """Neutralize real sleeping (keeps rate-limit tests instant) while
    recording every requested delay so tests can assert on pacing/backoff."""
    calls = []
    monkeypatch.setattr(write._time, "sleep", lambda s: calls.append(s))
    return calls


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------

class TestDownloadAndAttach:
    def test_downloads_and_attaches_pdf(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_download(monkeypatch, FakeDownloadResponse())

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/files/paper.pdf"],
            ctx=dummy_ctx,
        )

        assert len(zot.attachments) == 1
        assert zot.attachments[0]["parentid"] == "PARENT01"
        assert zot.attachments[0]["files"][0][0] == "paper.pdf"
        assert "Attached (1)" in result
        assert "paper.pdf" in result

    def test_filename_from_content_disposition(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_download(monkeypatch, FakeDownloadResponse(headers={
            "Content-Type": "application/pdf",
            "Content-Disposition": 'attachment; filename="supplement final.pdf"',
        }))

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/download?id=42"],
            ctx=dummy_ctx,
        )

        assert zot.attachments[0]["files"][0][0] == "supplement final.pdf"
        assert "Attached (1)" in result

    def test_extension_inferred_from_content_type(self, monkeypatch, dummy_ctx):
        """arXiv-style URL with no extension → .pdf from Content-Type."""
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_download(monkeypatch, FakeDownloadResponse())

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://arxiv.org/pdf/2401.00001"],
            ctx=dummy_ctx,
        )

        assert zot.attachments[0]["files"][0][0] == "2401.00001.pdf"
        assert "Attached (1)" in result

    def test_filename_override(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_download(monkeypatch, FakeDownloadResponse())

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/download?id=42"],
            filenames=["paper-v2.pdf"],
            ctx=dummy_ctx,
        )

        assert zot.attachments[0]["files"][0][0] == "paper-v2.pdf"
        assert "Attached (1)" in result


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------

class TestIdempotency:
    def test_skips_existing_filename_without_download(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        zot._children = {"PARENT01": [_attachment_child(filename="paper-v2.pdf")]}

        calls = []

        def _get(url, ctx):
            calls.append(url)
            return FakeDownloadResponse()

        monkeypatch.setattr("zotero_mcp.tools._helpers._guarded_pdf_get", _get)

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/download?id=42"],
            filenames=["paper-v2.pdf"],
            ctx=dummy_ctx,
        )

        assert calls == []  # override matched an existing child → no download
        assert zot.attachments == []
        assert "Skipped (1)" in result
        assert "already attached" in result

    def test_skips_derived_filename_after_download(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        zot._children = {"PARENT01": [_attachment_child(filename="paper.pdf")]}
        _patch_download(monkeypatch, FakeDownloadResponse())

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/files/paper.pdf"],
            ctx=dummy_ctx,
        )

        assert zot.attachments == []
        assert "Skipped (1)" in result


# ---------------------------------------------------------------------------
# Validation / error paths
# ---------------------------------------------------------------------------

class TestValidation:
    def test_requires_urls(self, monkeypatch, dummy_ctx):
        _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())

        result = server.add_item_children_by_url(
            item_key="PARENT01", urls=[], ctx=dummy_ctx
        )

        assert "at least one URL" in result

    def test_filenames_length_mismatch(self, monkeypatch, dummy_ctx):
        _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://a.org/x.pdf", "https://a.org/y.pdf"],
            filenames=["only-one.pdf"],
            ctx=dummy_ctx,
        )

        assert "parallel lists" in result

    def test_rejects_non_http_url(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["ftp://example.org/file.pdf"],
            ctx=dummy_ctx,
        )

        assert zot.attachments == []
        assert "only http(s) URLs" in result

    def test_ssrf_guard_rejection_reported(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_download(monkeypatch, None)

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://internal.host/file.pdf"],
            ctx=dummy_ctx,
        )

        assert zot.attachments == []
        assert "Failed (1)" in result
        assert "SSRF guard" in result

    def test_unknown_type_reported(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_download(monkeypatch, FakeDownloadResponse(headers={
            "Content-Type": "text/html",
        }))

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/landing"],
            ctx=dummy_ctx,
        )

        assert zot.attachments == []
        assert "Failed (1)" in result
        assert "cannot determine file type" in result

    def test_tiny_download_rejected(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_download(monkeypatch, FakeDownloadResponse(content=b"404"))

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/files/paper.pdf"],
            ctx=dummy_ctx,
        )

        assert zot.attachments == []
        assert "Failed (1)" in result
        assert "too small" in result

    def test_rejects_attachment_parent(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item(item_type="attachment")]

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/files/paper.pdf"],
            ctx=dummy_ctx,
        )

        assert "is of type 'attachment'" in result

    def test_local_only_mode_fails_cleanly(self, monkeypatch, dummy_ctx):
        def _raise(ctx):
            raise ValueError("Cannot perform write operations in local-only mode.")

        monkeypatch.setattr(
            "zotero_mcp.tools._helpers._get_write_client", _raise
        )

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/files/paper.pdf"],
            ctx=dummy_ctx,
        )

        assert "local-only mode" in result

    def test_one_failure_does_not_abort_rest(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]

        def _get(url, ctx):
            if "bad" in url:
                return None
            return FakeDownloadResponse()

        monkeypatch.setattr("zotero_mcp.tools._helpers._guarded_pdf_get", _get)

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=[
                "https://bad.example.org/x.pdf",
                "https://example.org/files/good.pdf",
            ],
            ctx=dummy_ctx,
        )

        assert len(zot.attachments) == 1
        assert "Attached (1)" in result
        assert "Failed (1)" in result


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------

class TestRateLimiting:
    def test_paces_consecutive_downloads(self, monkeypatch, dummy_ctx, sleeps):
        """With rate_limit_seconds>0, a delay is inserted before each download
        after the first (but never before the first)."""
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_download(monkeypatch, FakeDownloadResponse())

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=[
                "https://example.org/a.pdf",
                "https://example.org/b.pdf",
                "https://example.org/c.pdf",
            ],
            rate_limit_seconds=2.0,
            ctx=dummy_ctx,
        )

        assert "Attached (3)" in result
        # Two gaps for three downloads; each close to the requested spacing.
        assert len(sleeps) == 2
        assert all(0 < s <= 2.0 for s in sleeps)

    def test_zero_disables_pacing(self, monkeypatch, dummy_ctx, sleeps):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_download(monkeypatch, FakeDownloadResponse())

        server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/a.pdf", "https://example.org/b.pdf"],
            rate_limit_seconds=0,
            ctx=dummy_ctx,
        )

        assert sleeps == []

    def test_skips_do_not_consume_rate_budget(self, monkeypatch, dummy_ctx, sleeps):
        """A URL skipped by the filename pre-check must not trigger pacing."""
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        zot._children = {"PARENT01": [_attachment_child(filename="have.pdf")]}
        _patch_download(monkeypatch, FakeDownloadResponse())

        server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/have.pdf", "https://example.org/new.pdf"],
            filenames=["have.pdf", "new.pdf"],
            rate_limit_seconds=2.0,
            ctx=dummy_ctx,
        )

        # First URL is skipped (no fetch), second is the first real fetch —
        # so no pacing delay is inserted at all.
        assert sleeps == []

    def test_retries_on_429_with_retry_after(self, monkeypatch, dummy_ctx, sleeps):
        """A 429 response backs off (honoring Retry-After) and then succeeds."""
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]

        responses = [
            FakeDownloadResponse(status_code=429, headers={"Retry-After": "7"}),
            FakeDownloadResponse(),  # success on retry
        ]
        calls = {"n": 0}

        def _get(url, ctx):
            r = responses[calls["n"]]
            calls["n"] += 1
            return r

        monkeypatch.setattr("zotero_mcp.tools._helpers._guarded_pdf_get", _get)

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/paper.pdf"],
            ctx=dummy_ctx,
        )

        assert calls["n"] == 2                  # retried once
        assert 7 in sleeps                       # honored Retry-After: 7
        assert responses[0].closed               # 429 response was closed
        assert len(zot.attachments) == 1
        assert "Attached (1)" in result

    def test_429_exhausts_retries_and_reports_failure(self, monkeypatch, dummy_ctx, sleeps):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        # Always rate-limited, no Retry-After -> exponential backoff.
        _patch_download(monkeypatch, FakeDownloadResponse(status_code=429))

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/paper.pdf"],
            ctx=dummy_ctx,
        )

        assert zot.attachments == []
        assert "Failed (1)" in result
        # Backed off the maximum number of times before giving up.
        assert len(sleeps) == write._MAX_RATE_LIMIT_RETRIES

    def test_invalid_rate_limit_value_rejected(self, monkeypatch, dummy_ctx):
        _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())

        result = server.add_item_children_by_url(
            item_key="PARENT01",
            urls=["https://example.org/a.pdf"],
            rate_limit_seconds="fast",
            ctx=dummy_ctx,
        )

        assert "rate_limit_seconds must be a number" in result


class TestRetryAfterParsing:
    def test_delta_seconds(self):
        assert write._parse_retry_after("12", 99) == 12.0

    def test_missing_falls_back(self):
        assert write._parse_retry_after(None, 99) == 99.0
        assert write._parse_retry_after("", 99) == 99.0

    def test_http_date_falls_back(self):
        # HTTP-date form isn't parsed -> default is used.
        assert write._parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT", 99) == 99.0

    def test_negative_clamped(self):
        assert write._parse_retry_after("-5", 99) == 0.0
