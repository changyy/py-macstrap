"""An encrypted file holding passwords, tokens and key files.

The file uses the Ansible Vault format, so `ansible-vault` can read it too. Its
header carries a random id that names the key in this machine's credential store.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import secrets
import tempfile
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import click

from macstrap.store import BaseStore

DEFAULT_NAME = ".vault"
PATH_ENV = "MACSTRAP_VAULT"
KEY_PREFIX = "macstrap-vault-key-"
# `security` reads at most 4 KB per command, and values are sent as hex.
MAX_KEYCHAIN_BYTES = 1800

_HEADER = re.compile(r"\$ANSIBLE_VAULT;1\.2;AES256;(macstrap-[0-9a-f]{8})")
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._@+-]*")
_KEY = re.compile(r"[0-9a-f]{64}")


@dataclass
class Item:
    kind: str  # "text" or "file"
    data: bytes


def check_name(name: str) -> str:
    if len(name) > 200 or not _NAME.fullmatch(name):
        raise click.ClickException(
            f"Invalid name {name!r}. Use letters, digits and . _ @ + - only."
        )
    return name


def is_key(text: str) -> bool:
    return bool(_KEY.fullmatch(text))


def resolve_path(option: str | None, configured: Path | None = None) -> Path:
    """--vault, then $MACSTRAP_VAULT, then settings.toml, then ./.vault."""
    env = os.environ.get(PATH_ENV)
    if option:
        path = Path(option)
    elif env:
        path = Path(env)
    else:
        path = configured or Path(DEFAULT_NAME)
    return Path(os.path.abspath(path.expanduser()))


def _lib(vault_id: str, key: str) -> Any:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # deprecation notices of ansible-core
            from ansible.parsing.vault import VaultLib, VaultSecret  # noqa: PLC0415
    except ImportError as exc:
        raise click.ClickException(
            "The vault needs ansible-core. Install it with:\n"
            "  pipx install --force --include-deps 'macstrap[remote]'"
        ) from exc
    return VaultLib([(vault_id, VaultSecret(key.encode()))])


class Vault:
    def __init__(self, path: Path, vault_id: str, key: str, items: dict[str, Item]) -> None:
        self.path = path
        self.id = vault_id
        self.items = items
        self._key = key

    # ── Open and create ───────────────────────────────────

    @staticmethod
    def read_id(path: Path) -> str:
        if not path.is_file():
            raise click.ClickException(
                f"No vault at {path}\n"
                "Create one with 'macstrap vault init', or choose another with --vault "
                f"or {PATH_ENV}."
            )
        with path.open("rb") as f:
            first = f.readline(200).decode("ascii", "replace").strip()
        match = _HEADER.fullmatch(first)
        if not match:
            raise click.ClickException(f"{path} is not a macstrap vault")
        return match.group(1)

    @classmethod
    def open(cls, path: Path, store: BaseStore, key: str | None = None) -> Vault:
        vault_id = cls.read_id(path)
        key = key or store.get(KEY_PREFIX + vault_id)
        if not key:
            raise click.ClickException(
                f"The key for {path} is not on this machine.\n"
                "Restore it from your backup with 'macstrap vault restore-key'."
            )
        lib = _lib(vault_id, key)
        try:
            data = json.loads(lib.decrypt(path.read_bytes()))
        except Exception as exc:  # ansible raises several types; none may show the content
            raise click.ClickException(
                f"Could not decrypt {path}: wrong key or damaged file"
            ) from exc
        if data.get("version") != 1:
            raise click.ClickException(f"{path} was written by a newer macstrap. Upgrade it first.")
        items = {
            name: Item(item["kind"], base64.b64decode(item["data"]))
            for name, item in data["items"].items()
        }
        return cls(path, vault_id, key, items)

    @classmethod
    def create(cls, path: Path, store: BaseStore) -> Vault:
        if path.exists() or path.is_symlink():
            raise click.ClickException(f"{path} already exists. Nothing was changed.")
        if not path.parent.is_dir():
            raise click.ClickException(f"No such directory: {path.parent}")
        vault = cls(path, f"macstrap-{secrets.token_hex(4)}", secrets.token_hex(32), {})
        vault.store_key(store)
        vault.save()
        return vault

    def store_key(self, store: BaseStore) -> None:
        name = KEY_PREFIX + self.id
        store.set_private(name, self._key)
        if store.get(name) != self._key:
            raise click.ClickException("Could not save the vault key in the credential store")

    @property
    def key(self) -> str:
        return self._key

    # ── Save ──────────────────────────────────────────────

    def save(self) -> None:
        """Encrypt, check that it can be read back, then replace the file."""
        content = json.dumps({
            "version": 1,
            "items": {
                name: {"kind": item.kind, "data": base64.b64encode(item.data).decode()}
                for name, item in sorted(self.items.items())
            },
        })
        lib = _lib(self.id, self._key)
        encrypted: bytes = lib.encrypt(content, vault_id=self.id)
        if lib.decrypt(encrypted) != content.encode():
            raise click.ClickException("Encryption check failed. The vault was not changed.")
        fd, tmp = tempfile.mkstemp(prefix=f"{self.path.name}.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(encrypted)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def parse_security_password(output: str) -> bytes | None:
    """Read the `password:` line of `security find-generic-password -g`.

    -w cannot be used: it prints non-ASCII values as hex without saying so.
    """
    for line in output.splitlines():
        if line == "password: ":
            return b""
        match = re.match(r"password: 0x([0-9A-F]+)", line)
        if match:
            try:
                return binascii.unhexlify(match.group(1))
            except binascii.Error:
                return None
        match = re.fullmatch(r'password: "(.*)"', line)
        if match:
            return match.group(1).encode()
    return None
