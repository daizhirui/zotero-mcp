"""Regression tests for _helpers._attach_stored_file.

This helper works around a pyzotero/Zotero-API incompatibility: pyzotero's
``attachment_both`` copies the given file *path* verbatim into the
attachment's ``filename`` field, but the Zotero server rejects any stored
filename containing a directory separator ("Stored-file filename '...' cannot
contain a directory path"), so the attachment item is never created. The old
code passed the full path and silently failed — every test mocked
``attachment_both`` and so never noticed. These tests use a REAL temp file to
exercise the actual chdir/basename handling.
"""

import os
import tempfile

from zotero_mcp.tools import _helpers
from conftest import FakeZotero


class _RecordingZot(FakeZotero):
    def __init__(self, result):
        super().__init__()
        self._result = result
        self.calls = []

    def attachment_both(self, files, parentid=None, **kwargs):
        self.calls.append({"files": files, "parentid": parentid})
        return self._result


def _real_temp_pdf():
    tmpdir = tempfile.mkdtemp()
    path = os.path.join(tmpdir, "My Paper.pdf")
    with open(path, "wb") as f:
        f.write(b"%PDF-1.5\n" + b"0" * 4000)
    return path


def test_filename_has_no_directory_path(dummy_ctx):
    """The core regression: attachment_both must receive a bare basename,
    never a path with directory separators."""
    zot = _RecordingZot({"success": [{"key": "ATCH1"}], "failure": [], "unchanged": []})
    path = _real_temp_pdf()

    ok, suffix, err = _helpers._attach_stored_file(zot, "PARENT01", path, dummy_ctx)

    assert ok is True
    assert err is None
    assert len(zot.calls) == 1
    (title, filename) = zot.calls[0]["files"][0]
    assert filename == "My Paper.pdf"
    assert os.sep not in filename
    assert "/" not in filename
    assert zot.calls[0]["parentid"] == "PARENT01"


def test_cwd_is_restored(dummy_ctx):
    """chdir into the file's directory must not leak: cwd is restored even
    though the helper temporarily changes it."""
    zot = _RecordingZot({"success": [{"key": "ATCH1"}], "failure": [], "unchanged": []})
    path = _real_temp_pdf()
    before = os.getcwd()

    _helpers._attach_stored_file(zot, "PARENT01", path, dummy_ctx)

    assert os.getcwd() == before


def test_unchanged_result_counts_as_success(dummy_ctx):
    """A file already present on the server by md5 comes back as 'unchanged';
    the attachment item is still created, so ok must be True."""
    zot = _RecordingZot({
        "success": [],
        "failure": [],
        "unchanged": [{"key": "ATCH1", "filename": "My Paper.pdf"}],
    })
    path = _real_temp_pdf()

    ok, suffix, err = _helpers._attach_stored_file(zot, "PARENT01", path, dummy_ctx)

    assert ok is True
    assert err is None


def test_server_failure_is_surfaced(dummy_ctx):
    """When registration fails (item lands in 'failure'), ok is False and the
    server message is returned rather than a false success."""
    zot = _RecordingZot({
        "success": [],
        "failure": [{
            "code": 400,
            "message": "Stored-file filename cannot contain a directory path",
        }],
        "unchanged": [],
    })
    path = _real_temp_pdf()

    ok, suffix, err = _helpers._attach_stored_file(zot, "PARENT01", path, dummy_ctx)

    assert ok is False
    assert "directory path" in err
    # cwd still restored on the failure path
    assert os.path.isdir(os.getcwd())


def test_exception_is_caught_and_reported(dummy_ctx):
    """If attachment_both raises, the helper returns ok=False with the error
    and restores cwd (no leaked chdir)."""
    class _BoomZot(FakeZotero):
        def attachment_both(self, files, parentid=None, **kwargs):
            raise RuntimeError("network down")

    path = _real_temp_pdf()
    before = os.getcwd()

    ok, suffix, err = _helpers._attach_stored_file(
        _BoomZot(), "PARENT01", path, dummy_ctx
    )

    assert ok is False
    assert "network down" in err
    assert os.getcwd() == before
