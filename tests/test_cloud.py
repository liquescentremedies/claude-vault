"""Tests for Zo.computer cloud backend."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

from claude_vault.cloud import ZoComputerBackend
from claude_vault.config import Config, ZoComputerConfig, load_config, save_config


# ---------------------------------------------------------------------------
# Config tests
# ---------------------------------------------------------------------------


def test_zo_computer_config_defaults():
    cfg = ZoComputerConfig()
    assert cfg.host == ""
    assert cfg.port == 22
    assert cfg.remote_path == "~/claude-vault"


def test_config_includes_zo_defaults():
    cfg = Config()
    assert isinstance(cfg.zo, ZoComputerConfig)
    assert cfg.zo.port == 22


def test_save_and_load_zo_config(tmp_path, monkeypatch):
    """Round-trip: save ZoComputerConfig, reload it."""
    import claude_vault.config as config_module

    monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_module, "CONFIG_FILE", tmp_path / "config.json")

    cfg = Config()
    cfg.zo.host = "alice.zo.computer"
    cfg.zo.username = "alice"
    cfg.zo.port = 2222
    cfg.zo.key_path = "~/.ssh/zo_ed25519"
    cfg.zo.remote_path = "~/vault"
    save_config(cfg)

    loaded = load_config()
    assert loaded.zo.host == "alice.zo.computer"
    assert loaded.zo.username == "alice"
    assert loaded.zo.port == 2222
    assert loaded.zo.key_path == "~/.ssh/zo_ed25519"
    assert loaded.zo.remote_path == "~/vault"


# ---------------------------------------------------------------------------
# ZoComputerBackend unit tests (paramiko is mocked)
# ---------------------------------------------------------------------------


@pytest.fixture()
def mock_paramiko():
    """Patch paramiko at the import level inside cloud.py."""
    with patch.dict("sys.modules", {"paramiko": MagicMock()}):
        import importlib

        import claude_vault.cloud as cloud_mod

        importlib.reload(cloud_mod)
        yield cloud_mod
        importlib.reload(cloud_mod)  # restore


def _make_backend(host="alice.zo.computer", username="alice"):
    return ZoComputerBackend(host=host, username=username, remote_path="~/claude-vault")


def test_remote_path_expands_tilde():
    backend = _make_backend()
    # ~ should be replaced with /home/<username>
    assert str(backend.remote_path) == "/home/alice/claude-vault"


def test_connect_uses_agent_when_no_key(tmp_path):
    """connect() should use look_for_keys=True when key_path is empty."""
    mock_ssh = MagicMock()
    mock_sftp = MagicMock()
    mock_ssh.open_sftp.return_value = mock_sftp

    with patch("paramiko.SSHClient", return_value=mock_ssh):
        backend = _make_backend()
        backend.connect()

    connect_call = mock_ssh.connect.call_args
    assert connect_call.kwargs.get("look_for_keys") is True
    assert connect_call.kwargs.get("allow_agent") is True
    assert "key_filename" not in connect_call.kwargs


def test_connect_uses_key_path_when_provided(tmp_path):
    mock_ssh = MagicMock()
    mock_ssh.open_sftp.return_value = MagicMock()

    with patch("paramiko.SSHClient", return_value=mock_ssh):
        backend = ZoComputerBackend(
            host="alice.zo.computer",
            username="alice",
            key_path="~/.ssh/id_ed25519",
        )
        backend.connect()

    connect_call = mock_ssh.connect.call_args
    assert connect_call.kwargs["key_filename"] == os.path.expanduser("~/.ssh/id_ed25519")


def test_disconnect_closes_resources():
    mock_ssh = MagicMock()
    mock_sftp = MagicMock()
    mock_ssh.open_sftp.return_value = mock_sftp

    with patch("paramiko.SSHClient", return_value=mock_ssh):
        backend = _make_backend()
        backend.connect()
        backend.disconnect()

    mock_sftp.close.assert_called_once()
    mock_ssh.close.assert_called_once()
    assert not backend.is_connected()


def test_context_manager_connects_and_disconnects():
    mock_ssh = MagicMock()
    mock_sftp = MagicMock()
    mock_ssh.open_sftp.return_value = mock_sftp

    with patch("paramiko.SSHClient", return_value=mock_ssh):
        with ZoComputerBackend("h", "u") as backend:
            assert backend.is_connected()
        assert not backend.is_connected()


def test_push_uploads_new_md_files(tmp_path):
    """push() should upload .md files that don't exist remotely."""
    # Prepare local vault
    conv_dir = tmp_path / "conversations"
    conv_dir.mkdir()
    md = conv_dir / "2024-01-01-hello.md"
    md.write_text("# Hello")

    mock_ssh = MagicMock()
    mock_sftp = MagicMock()
    mock_ssh.open_sftp.return_value = mock_sftp

    # stat raises FileNotFoundError for unknown remote paths
    mock_sftp.stat.side_effect = FileNotFoundError
    mock_sftp.listdir.return_value = []

    with patch("paramiko.SSHClient", return_value=mock_ssh):
        backend = _make_backend()
        backend.connect()
        result = backend.push(tmp_path)

    assert result["uploaded"] == 1
    assert result["errors"] == 0


def test_push_skips_unchanged_files(tmp_path):
    """push() should skip files whose local mtime <= remote mtime."""
    conv_dir = tmp_path / "conversations"
    conv_dir.mkdir()
    md = conv_dir / "2024-01-01-hello.md"
    md.write_text("# Hello")

    local_mtime = md.stat().st_mtime

    mock_ssh = MagicMock()
    mock_sftp = MagicMock()
    mock_ssh.open_sftp.return_value = mock_sftp

    remote_attr = MagicMock()
    remote_attr.st_mtime = local_mtime + 100  # remote is newer
    mock_sftp.stat.return_value = remote_attr

    with patch("paramiko.SSHClient", return_value=mock_ssh):
        backend = _make_backend()
        backend.connect()
        result = backend.push(tmp_path)

    assert result["skipped"] == 1
    assert result["uploaded"] == 0
    mock_sftp.put.assert_not_called()


def test_pull_downloads_remote_files(tmp_path):
    """pull() should download .md files from remote."""
    mock_ssh = MagicMock()
    mock_sftp = MagicMock()
    mock_ssh.open_sftp.return_value = mock_sftp

    remote_attr = MagicMock()
    remote_attr.st_mtime = 9_999_999_999.0  # far future = always newer
    mock_sftp.stat.return_value = remote_attr
    mock_sftp.listdir.return_value = ["2024-01-01-hello.md"]

    local_md = tmp_path / "conversations" / "2024-01-01-hello.md"

    def fake_get(remote, local):
        if "state.db" in remote:
            raise FileNotFoundError
        # Simulate sftp.get() writing the file locally
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        Path(local).write_text("# Hello")

    mock_sftp.get.side_effect = fake_get

    with patch("paramiko.SSHClient", return_value=mock_ssh):
        backend = _make_backend()
        backend.connect()
        result = backend.pull(tmp_path)

    assert result["downloaded"] == 1
    assert result["errors"] == 0


def test_remote_status_returns_info(tmp_path):
    mock_ssh = MagicMock()
    mock_sftp = MagicMock()
    mock_ssh.open_sftp.return_value = mock_sftp

    attr = MagicMock()
    attr.st_size = 2048
    mock_sftp.stat.return_value = attr
    mock_sftp.listdir.return_value = ["conv1.md", "conv2.md", "not-md.txt"]

    with patch("paramiko.SSHClient", return_value=mock_ssh):
        backend = _make_backend()
        backend.connect()
        info = backend.remote_status()

    assert info["host"] == "alice.zo.computer"
    assert info["conversation_count"] == 2  # only .md files
    assert info["total_size_kb"] == round((2048 * 2) / 1024, 1)


def test_push_raises_runtime_error_without_paramiko():
    """push() should raise a helpful RuntimeError when paramiko is missing."""
    backend = _make_backend()
    # Simulate paramiko not installed
    with patch.dict("sys.modules", {"paramiko": None}):
        with pytest.raises((RuntimeError, ImportError)):
            backend.connect()
