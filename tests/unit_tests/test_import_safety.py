"""Tests for import-path validation and CLI error reporting (fixes: path containment,
unreadable-file handling).

A single-file import is only trusted when it is a regular file the user named
directly — a symlink (which could point anywhere on disk) is refused, as is a
directory. Decode and validation failures are reported as one `error:` line and a
nonzero exit code, never a traceback.
"""

import logging
from pathlib import Path

import pytest

from library_mcp import cli
from library_mcp.importers.base import ImportSourceError, validate_import_file


def test_validate_import_file_returns_resolved_regular_file(tmp_path):
    csv_path = tmp_path / "export.csv"
    csv_path.write_text("Title\n")

    assert validate_import_file(csv_path) == csv_path.resolve()


def test_validate_import_file_rejects_symlink(tmp_path):
    real = tmp_path / "real.csv"
    real.write_text("Title\n")
    link = tmp_path / "link.csv"
    link.symlink_to(real)

    with pytest.raises(ImportSourceError, match="symlink"):
        validate_import_file(link)


def test_validate_import_file_rejects_directory(tmp_path):
    with pytest.raises(ImportSourceError, match="not a regular file"):
        validate_import_file(tmp_path)


@pytest.fixture
def capture_cli_log(monkeypatch, caplog):
    """Route the CLI's console logger through caplog and point data_dir at tmp_path."""
    monkeypatch.setattr(cli, "_console_logger", logging.getLogger("test.cli.capture"))
    caplog.set_level(logging.INFO, logger="test.cli.capture")
    return caplog


@pytest.fixture
def isolated_data_dir(monkeypatch, tmp_path):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(cli, "data_dir", lambda: data_dir)
    return data_dir


def test_run_import_reports_non_utf8_file_as_error_not_traceback(
    tmp_path, capture_cli_log, isolated_data_dir
):
    bad = tmp_path / "clippings.txt"
    bad.write_bytes(b"\xff\xfe\x00not utf-8 \x80\x81")

    exit_code = cli._run_import("kindle", bad)

    assert exit_code == 1
    assert "not valid UTF-8" in capture_cli_log.text


def test_run_import_reports_symlinked_file_as_error(tmp_path, capture_cli_log, isolated_data_dir):
    real = tmp_path / "real.csv"
    real.write_text("Title,Author\n")
    link = tmp_path / "link.csv"
    link.symlink_to(real)

    exit_code = cli._run_import("goodreads", link)

    assert exit_code == 1
    assert "symlink" in capture_cli_log.text


def test_run_import_missing_file_still_reports_error(
    tmp_path: Path, capture_cli_log, isolated_data_dir
):
    exit_code = cli._run_import("goodreads", tmp_path / "missing.csv")

    assert exit_code == 1
    assert "does not exist" in capture_cli_log.text
