"""macOS Keychain backend using the `security` CLI."""

from __future__ import annotations

import subprocess

from .base import BaseStore


class KeychainStore(BaseStore):
    """Store credentials in macOS Keychain via `security` command."""

    def get(self, key: str) -> str | None:
        result = subprocess.run(
            [
                "security", "find-generic-password",
                "-a", self.ACCOUNT,
                "-s", key,
                "-w",
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip() or None
        return None

    def set(self, key: str, value: str, label: str = "") -> None:
        # Remove existing entry first (ignore errors)
        subprocess.run(
            [
                "security", "delete-generic-password",
                "-a", self.ACCOUNT,
                "-s", key,
            ],
            capture_output=True,
            text=True,
        )
        cmd = [
            "security", "add-generic-password",
            "-U",
            "-a", self.ACCOUNT,
            "-s", key,
            "-w", value,
        ]
        if label:
            cmd += ["-l", label]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip() or "Unknown keychain error."
            raise RuntimeError(
                f"Failed to write credential to macOS Keychain "
                f"(key={key}, exit={result.returncode}): {detail}"
            )

    def set_private(self, key: str, value: str) -> None:
        """Pass the value on stdin. The key must not need quoting."""
        self.delete(key)
        data = value.encode().hex()
        subprocess.run(
            ["security", "-i"],
            input=f'add-generic-password -a "{self.ACCOUNT}" -s "{key}" -X {data}\n',
            capture_output=True, text=True,
        )

    def delete(self, key: str) -> None:
        subprocess.run(
            [
                "security", "delete-generic-password",
                "-a", self.ACCOUNT,
                "-s", key,
            ],
            capture_output=True,
        )
