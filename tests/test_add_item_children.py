"""Tests for zotero_add_item_children (server.add_item_children)."""

from zotero_mcp import server
from conftest import FakeZotero


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class FakeZoteroForChildren(FakeZotero):
    """FakeZotero extended with attachment_both and linked_url templates."""

    def __init__(self):
        super().__init__()
        self.attachments = []

    def attachment_both(self, files, parentid=None, **kwargs):
        self.attachments.append({"files": files, "parentid": parentid})
        return {"success": [{"key": "ATCH0001"}], "failure": [], "unchanged": []}

    def item_template(self, item_type, linkmode=None):
        if item_type == "attachment" and linkmode == "linked_url":
            return {
                "itemType": "attachment",
                "linkMode": "linked_url",
                "title": "",
                "url": "",
                "note": "",
                "tags": [],
                "relations": {},
                "contentType": "",
                "charset": "",
            }
        return super().item_template(item_type)


def _patch_hybrid_mode(monkeypatch, fake_write_zot):
    """Patch _get_write_client to return (read_zot, write_zot)."""
    monkeypatch.setattr(
        "zotero_mcp.tools._helpers._get_write_client",
        lambda ctx: (fake_write_zot, fake_write_zot),
    )
    return fake_write_zot


def _patch_file_valid(monkeypatch):
    """Patch os.path functions so file paths appear to be valid regular files."""
    monkeypatch.setattr("os.path.islink", lambda p: False)
    monkeypatch.setattr("os.path.isabs", lambda p: p.startswith("/"))
    monkeypatch.setattr("os.path.realpath", lambda p: p)
    monkeypatch.setattr("os.path.isfile", lambda p: True)
    # _attach_stored_file chdirs into the file's directory (a fake path here)
    # to work around pyzotero storing a full-path filename; neutralize it.
    monkeypatch.setattr("os.chdir", lambda p: None)
    monkeypatch.setattr("os.getcwd", lambda: "/")


def _parent_item(key="PARENT01", item_type="journalArticle", title="A Paper"):
    return {
        "key": key,
        "version": 1,
        "data": {"key": key, "itemType": item_type, "title": title},
    }


def _attachment_child(filename=None, url=None):
    data = {"itemType": "attachment", "title": filename or url or ""}
    if filename:
        data["filename"] = filename
    if url:
        data["url"] = url
    return {"key": "CHILD001", "data": data}


# ---------------------------------------------------------------------------
# Stored (file) attachments
# ---------------------------------------------------------------------------

class TestFileAttachments:
    def test_attaches_file_to_existing_item(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_file_valid(monkeypatch)

        result = server.add_item_children(
            item_key="PARENT01",
            file_paths=["/papers/supplement.pdf"],
            ctx=dummy_ctx,
        )

        assert len(zot.attachments) == 1
        assert zot.attachments[0]["parentid"] == "PARENT01"
        # Bare basename (as title and filename) — no directory path reaches
        # the Zotero server, which would reject it.
        assert zot.attachments[0]["files"] == [
            ("supplement.pdf", "supplement.pdf")
        ]
        assert "Attached (1)" in result
        assert "supplement.pdf" in result

    def test_skips_duplicate_filename(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        zot._children = {"PARENT01": [_attachment_child(filename="supplement.pdf")]}
        _patch_file_valid(monkeypatch)

        result = server.add_item_children(
            item_key="PARENT01",
            file_paths=["/papers/supplement.pdf"],
            ctx=dummy_ctx,
        )

        assert zot.attachments == []
        assert "Skipped (1)" in result
        assert "already attached" in result

    def test_rejects_relative_path_and_bad_extension(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_file_valid(monkeypatch)

        result = server.add_item_children(
            item_key="PARENT01",
            file_paths=["relative/path.pdf", "/papers/malware.exe"],
            ctx=dummy_ctx,
        )

        assert zot.attachments == []
        assert "Failed (2)" in result
        assert "absolute path" in result
        assert "unsupported file type" in result

    def test_missing_file_reported(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        monkeypatch.setattr("os.path.islink", lambda p: False)
        monkeypatch.setattr("os.path.isabs", lambda p: True)
        monkeypatch.setattr("os.path.realpath", lambda p: p)
        monkeypatch.setattr("os.path.isfile", lambda p: False)

        result = server.add_item_children(
            item_key="PARENT01",
            file_paths=["/papers/nope.pdf"],
            ctx=dummy_ctx,
        )

        assert "Failed (1)" in result
        assert "file not found" in result


# ---------------------------------------------------------------------------
# Linked-URL attachments
# ---------------------------------------------------------------------------

class TestLinkedUrlAttachments:
    def test_creates_linked_url_child(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]

        result = server.add_item_children(
            item_key="PARENT01",
            link_urls=["https://example.org/dataset"],
            ctx=dummy_ctx,
        )

        assert len(zot.created) == 1
        created = zot.created[0]
        assert created["linkMode"] == "linked_url"
        assert created["url"] == "https://example.org/dataset"
        assert created["parentItem"] == "PARENT01"
        assert "Attached (1)" in result
        assert "linked URL" in result

    def test_skips_already_linked_url(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        zot._children = {
            "PARENT01": [_attachment_child(url="https://example.org/dataset")]
        }

        result = server.add_item_children(
            item_key="PARENT01",
            link_urls=["https://example.org/dataset"],
            ctx=dummy_ctx,
        )

        assert zot.created == []
        assert "Skipped (1)" in result
        assert "already linked" in result

    def test_rejects_non_http_url(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]

        result = server.add_item_children(
            item_key="PARENT01",
            link_urls=["ftp://example.org/file"],
            ctx=dummy_ctx,
        )

        assert zot.created == []
        assert "Failed (1)" in result
        assert "only http(s) URLs" in result


# ---------------------------------------------------------------------------
# Validation / error paths
# ---------------------------------------------------------------------------

class TestValidation:
    def test_requires_at_least_one_input(self, monkeypatch, dummy_ctx):
        _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())

        result = server.add_item_children(item_key="PARENT01", ctx=dummy_ctx)

        assert "at least one of file_paths or link_urls" in result

    def test_rejects_attachment_parent(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item(item_type="attachment")]
        _patch_file_valid(monkeypatch)

        result = server.add_item_children(
            item_key="PARENT01",
            file_paths=["/papers/supplement.pdf"],
            ctx=dummy_ctx,
        )

        assert zot.attachments == []
        assert "is of type 'attachment'" in result

    def test_parent_not_found(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())

        def _raise(_key):
            raise Exception("Not found")

        zot.item = _raise
        _patch_file_valid(monkeypatch)

        result = server.add_item_children(
            item_key="MISSING1",
            file_paths=["/papers/supplement.pdf"],
            ctx=dummy_ctx,
        )

        assert "No item found with key: MISSING1" in result

    def test_local_only_mode_fails_cleanly(self, monkeypatch, dummy_ctx):
        def _raise(ctx):
            raise ValueError("Cannot perform write operations in local-only mode.")

        monkeypatch.setattr(
            "zotero_mcp.tools._helpers._get_write_client", _raise
        )

        result = server.add_item_children(
            item_key="PARENT01",
            file_paths=["/papers/supplement.pdf"],
            ctx=dummy_ctx,
        )

        assert "local-only mode" in result

    def test_upload_failure_is_reported_not_raised(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_file_valid(monkeypatch)

        def _boom(files, parentid=None, **kwargs):
            raise Exception("quota exceeded")

        zot.attachment_both = _boom

        result = server.add_item_children(
            item_key="PARENT01",
            file_paths=["/papers/supplement.pdf"],
            ctx=dummy_ctx,
        )

        assert "Failed (1)" in result
        assert "quota exceeded" in result

    def test_mixed_files_and_urls(self, monkeypatch, dummy_ctx):
        zot = _patch_hybrid_mode(monkeypatch, FakeZoteroForChildren())
        zot._items = [_parent_item()]
        _patch_file_valid(monkeypatch)

        result = server.add_item_children(
            item_key="PARENT01",
            file_paths=["/papers/supplement.pdf"],
            link_urls=["https://example.org/dataset"],
            ctx=dummy_ctx,
        )

        assert len(zot.attachments) == 1
        assert len(zot.created) == 1
        assert "Attached (2)" in result
