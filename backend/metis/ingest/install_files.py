"""Filesystem helpers embedded in the downloadable installer."""

from __future__ import annotations

import grp
import os
import secrets
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_MAX_CONFIG_BYTES = 16 * 1024 * 1024
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextmanager
def _open_parent(
    path: Path, *, create: bool = False, group: int | None = None
) -> Iterator[tuple[int, str]]:
    absolute = path.absolute()
    if ".." in absolute.parts or not absolute.name:
        raise ValueError("Unsafe installer configuration path")
    if sys.platform == "darwin" and absolute.parts[1] in ("etc", "var", "tmp"):
        # macOS exposes these system directories through trusted root aliases.
        absolute = Path("/private", *absolute.parts[1:])
    directory = os.open("/", _DIRECTORY_FLAGS)
    try:
        for part in absolute.parent.parts[1:]:
            try:
                child = os.open(part, _DIRECTORY_FLAGS, dir_fd=directory)
            except FileNotFoundError:
                if not create:
                    raise
                created = False
                try:
                    os.mkdir(part, mode=0o700, dir_fd=directory)
                    created = True
                except FileExistsError:
                    pass
                child = os.open(part, _DIRECTORY_FLAGS, dir_fd=directory)
                if created and group is not None:
                    try:
                        os.fchown(child, -1, group)
                        # Managed processes need traversal through the explicitly configured group.
                        os.fchmod(child, 0o750)  # nosec B103
                    except OSError:
                        os.close(child)
                        raise
            os.close(directory)
            directory = child
        yield directory, absolute.name
    finally:
        os.close(directory)


def _read_existing(directory: int, name: str) -> bytes | None:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
            raise ValueError("Installer configuration must be a regular file owned by the installer user")
        if info.st_size > _MAX_CONFIG_BYTES:
            raise ValueError("Installer configuration file is too large")
        data = source.read(_MAX_CONFIG_BYTES + 1)
        if len(data) > _MAX_CONFIG_BYTES:
            raise ValueError("Installer configuration file is too large")
        return data


def read_config(path: Path) -> str | None:
    try:
        with _open_parent(path) as (directory, name):
            data = _read_existing(directory, name)
    except FileNotFoundError:
        return None
    return None if data is None else data.decode("utf-8")


def _write_exclusive(
    directory: int, name: str, data: bytes, *, mode: int, group: int | None = None
) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as destination:
            if group is not None:
                os.fchown(destination.fileno(), -1, group)
            destination.write(data)
            destination.flush()
            os.fchmod(destination.fileno(), mode)
            os.fsync(destination.fileno())
    except BaseException:
        os.unlink(name, dir_fd=directory)
        raise


def write_config(path: Path, text: str, *, backup: bool = True, executable: bool = False) -> None:
    data = text.encode("utf-8")
    if len(data) > _MAX_CONFIG_BYTES:
        raise ValueError("Installer configuration file is too large")
    group_name = os.environ.get("METIS_CONFIG_GROUP") if os.environ.get("METIS_MDM") == "1" else None
    group = grp.getgrnam(group_name).gr_gid if group_name else None
    mode = 0o700 if executable else 0o640 if group is not None else 0o600
    with _open_parent(path, create=True, group=group) as (directory, name):
        old = _read_existing(directory, name)
        if backup and old is not None and old != data:
            backup_name = f"{name}.metis.bak.{secrets.token_hex(8)}"
            _write_exclusive(directory, backup_name, old, mode=0o600)
        temporary = f".metis-write-{secrets.token_hex(8)}"
        _write_exclusive(directory, temporary, data, mode=mode, group=group)
        try:
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        except BaseException:
            os.unlink(temporary, dir_fd=directory)
            raise


def remove_config(path: Path) -> None:
    try:
        with _open_parent(path) as (directory, name):
            if _read_existing(directory, name) is not None:
                os.unlink(name, dir_fd=directory)
    except FileNotFoundError:
        pass
