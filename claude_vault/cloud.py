"""Zo.computer cloud backend for Claude Vault.

Syncs the local vault to a Zo.computer personal cloud server over SSH/SFTP.
Zo.computer provides each user with a personal server (100 GB+) accessible
via SSH.  This module treats it as a remote filesystem and mirrors the local
conversations directory there.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, List

if TYPE_CHECKING:
    import paramiko


class ZoComputerBackend:
    """SSH/SFTP backend that syncs vault files to a Zo.computer server."""

    def __init__(
        self,
        host: str,
        username: str,
        remote_path: str = "~/claude-vault",
        port: int = 22,
        key_path: str = "",
    ) -> None:
        self.host = host
        self.username = username
        self.remote_path = PurePosixPath(remote_path.replace("~", f"/home/{username}"))
        self.port = port
        self.key_path = key_path
        self._client: "paramiko.SSHClient | None" = None
        self._sftp: "paramiko.SFTPClient | None" = None

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Open SSH/SFTP connection to the Zo.computer server."""
        try:
            import paramiko
        except ImportError as exc:
            raise RuntimeError(
                "paramiko is required for Zo.computer cloud sync.\n"
                "Install it with:  pip install 'claude-vault[cloud]'"
            ) from exc

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        connect_kwargs: dict = {
            "hostname": self.host,
            "port": self.port,
            "username": self.username,
        }

        if self.key_path:
            connect_kwargs["key_filename"] = os.path.expanduser(self.key_path)
        else:
            # Fall back to the SSH agent / default keys (~/.ssh/id_*)
            connect_kwargs["look_for_keys"] = True
            connect_kwargs["allow_agent"] = True

        client.connect(**connect_kwargs)
        self._client = client
        self._sftp = client.open_sftp()

    def disconnect(self) -> None:
        """Close SSH/SFTP connection."""
        if self._sftp:
            self._sftp.close()
            self._sftp = None
        if self._client:
            self._client.close()
            self._client = None

    def is_connected(self) -> bool:
        return self._client is not None and self._sftp is not None

    # ------------------------------------------------------------------
    # Remote filesystem helpers
    # ------------------------------------------------------------------

    def _sftp_client(self) -> "paramiko.SFTPClient":
        if self._sftp is None:
            raise RuntimeError("Not connected. Call connect() first.")
        return self._sftp

    def _makedirs_remote(self, remote_dir: PurePosixPath) -> None:
        """Create remote directory tree if it does not exist."""
        sftp = self._sftp_client()
        parts = remote_dir.parts
        current = PurePosixPath("/")
        for part in parts:
            current = current / part
            try:
                sftp.stat(str(current))
            except FileNotFoundError:
                sftp.mkdir(str(current))

    def _list_remote(self, remote_dir: PurePosixPath) -> List[str]:
        """Return list of filenames in a remote directory (empty if missing)."""
        sftp = self._sftp_client()
        try:
            return sftp.listdir(str(remote_dir))
        except FileNotFoundError:
            return []

    # ------------------------------------------------------------------
    # Push / pull
    # ------------------------------------------------------------------

    def push(self, vault_path: Path) -> dict:
        """Upload local vault to Zo.computer.

        Only the ``conversations/`` directory and the SQLite state database
        are synced to keep the transfer minimal.

        Returns a dict with counts: ``uploaded``, ``skipped``, ``errors``.
        """
        if not self.is_connected():
            self.connect()

        sftp = self._sftp_client()
        results = {"uploaded": 0, "skipped": 0, "errors": 0}

        # Ensure remote directories exist
        remote_conversations = self.remote_path / "conversations"
        remote_db_dir = self.remote_path / ".claude-vault"
        self._makedirs_remote(self.remote_path)
        self._makedirs_remote(remote_conversations)
        self._makedirs_remote(remote_db_dir)

        # Sync conversations/*.md
        local_conversations = vault_path / "conversations"
        if local_conversations.exists():
            for md_file in sorted(local_conversations.glob("*.md")):
                remote_file = remote_conversations / md_file.name
                try:
                    local_mtime = md_file.stat().st_mtime
                    try:
                        remote_attr = sftp.stat(str(remote_file))
                        remote_mtime = remote_attr.st_mtime or 0.0
                        if local_mtime <= remote_mtime:
                            results["skipped"] += 1
                            continue
                    except FileNotFoundError:
                        pass

                    sftp.put(str(md_file), str(remote_file))
                    sftp.utime(str(remote_file), (local_mtime, local_mtime))
                    results["uploaded"] += 1
                except Exception:
                    results["errors"] += 1

        # Sync state database
        local_db = vault_path / ".claude-vault" / "state.db"
        if local_db.exists():
            remote_db = remote_db_dir / "state.db"
            try:
                sftp.put(str(local_db), str(remote_db))
            except Exception:
                results["errors"] += 1

        return results

    def pull(self, vault_path: Path) -> dict:
        """Download vault from Zo.computer to the local machine.

        Returns a dict with counts: ``downloaded``, ``skipped``, ``errors``.
        """
        if not self.is_connected():
            self.connect()

        sftp = self._sftp_client()
        results = {"downloaded": 0, "skipped": 0, "errors": 0}

        local_conversations = vault_path / "conversations"
        local_conversations.mkdir(parents=True, exist_ok=True)

        remote_conversations = self.remote_path / "conversations"
        for filename in self._list_remote(remote_conversations):
            if not filename.endswith(".md"):
                continue

            remote_file = remote_conversations / filename
            local_file = local_conversations / filename
            try:
                remote_attr = sftp.stat(str(remote_file))
                remote_mtime = remote_attr.st_mtime or 0.0

                if local_file.exists():
                    local_mtime = local_file.stat().st_mtime
                    if local_mtime >= remote_mtime:
                        results["skipped"] += 1
                        continue

                sftp.get(str(remote_file), str(local_file))
                os.utime(local_file, (remote_mtime, remote_mtime))
                results["downloaded"] += 1
            except Exception:
                results["errors"] += 1

        # Sync state database (remote wins on pull)
        remote_db = self.remote_path / ".claude-vault" / "state.db"
        local_db_dir = vault_path / ".claude-vault"
        local_db_dir.mkdir(parents=True, exist_ok=True)
        local_db = local_db_dir / "state.db"
        try:
            sftp.get(str(remote_db), str(local_db))
        except FileNotFoundError:
            pass
        except Exception:
            results["errors"] += 1

        return results

    def remote_status(self) -> dict:
        """Return basic info about what is stored on the remote server."""
        if not self.is_connected():
            self.connect()

        sftp = self._sftp_client()
        remote_conversations = self.remote_path / "conversations"
        files = [f for f in self._list_remote(remote_conversations) if f.endswith(".md")]

        total_size = 0
        for filename in files:
            try:
                attr = sftp.stat(str(remote_conversations / filename))
                total_size += attr.st_size or 0
            except Exception:
                pass

        return {
            "host": self.host,
            "remote_path": str(self.remote_path),
            "conversation_count": len(files),
            "total_size_kb": round(total_size / 1024, 1),
        }

    # ------------------------------------------------------------------
    # Context manager support
    # ------------------------------------------------------------------

    def __enter__(self) -> "ZoComputerBackend":
        self.connect()
        return self

    def __exit__(self, *_: object) -> None:
        self.disconnect()
