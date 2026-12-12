"""Tests for library_mcp.config: default creation, loading, and validation."""

import tomllib

import pydantic
import pytest

from library_mcp.config import AppConfig, load_config


def test_load_config_writes_and_returns_defaults_when_file_missing(tmp_path):
    config_path = tmp_path / "config.toml"

    config = load_config(config_path)

    assert config_path.exists()
    assert config == AppConfig()
    assert config.scopes.notes_write is False
    assert config.scopes.library_write is False
    assert config.telemetry.enabled is False


def test_load_config_reads_overridden_values(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
        [scopes]
        library_read = true
        history_read = false
        notes_read = true
        notes_write = true
        library_write = false

        [limits]
        max_calls_per_minute = 30
        max_note_length = 1000

        [telemetry]
        enabled = true
        endpoint = "http://localhost:4318"
        """
    )

    config = load_config(config_path)

    assert config.scopes.history_read is False
    assert config.scopes.notes_write is True
    assert config.limits.max_calls_per_minute == 30
    assert config.limits.max_note_length == 1000
    assert config.telemetry.enabled is True
    assert config.telemetry.endpoint == "http://localhost:4318"


def test_load_config_rejects_note_length_over_hard_cap(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
        [limits]
        max_note_length = 999999
        """
    )

    with pytest.raises(pydantic.ValidationError):
        load_config(config_path)


def test_load_config_rejects_malformed_toml(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text("this is not valid [[[ toml")

    with pytest.raises(tomllib.TOMLDecodeError):
        load_config(config_path)


def test_load_config_does_not_mutate_other_paths(tmp_path):
    """Loading one config path must never touch a sibling file (isolation check)."""
    config_path = tmp_path / "config.toml"
    sibling_path = tmp_path / "other.toml"

    load_config(config_path)

    assert not sibling_path.exists()
