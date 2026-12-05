"""Filesystem helpers embedded in the downloadable installer."""

from __future__ import annotations

import fcntl
import grp
import hashlib
import json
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


def _config_directory_group() -> int | None:
    group_name = os.environ.get("METIS_CONFIG_GROUP") if os.environ.get("METIS_MDM") == "1" else None
    return grp.getgrnam(group_name).gr_gid if group_name else None


@contextmanager
def lock_managed_config(path: Path, *, create: bool) -> Iterator[None]:
    """Keep configuration reads and both atomic writes in one installer lock."""
    with _open_parent(path, create=create, group=_config_directory_group()) as (directory, name):
        # Keep the inode so concurrent and future installers lock the same file.
        fd = os.open(
            f"{name}.metis.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600, dir_fd=directory,
        )
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
                raise ValueError("Installer lock must be a regular file owned by the installer user")
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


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


def write_config(
    path: Path, text: str, *, backup: bool = True, executable: bool = False, private: bool = False,
) -> None:
    data = text.encode("utf-8")
    if len(data) > _MAX_CONFIG_BYTES:
        raise ValueError("Installer configuration file is too large")
    directory_group = _config_directory_group()
    file_group = None if private else directory_group
    mode = 0o700 if executable else 0o640 if file_group is not None else 0o600
    with _open_parent(path, create=True, group=directory_group) as (directory, name):
        old = _read_existing(directory, name)
        if backup and old is not None and old != data:
            backup_name = f"{name}.metis.bak.{secrets.token_hex(8)}"
            _write_exclusive(directory, backup_name, old, mode=0o600)
        temporary = f".metis-write-{secrets.token_hex(8)}"
        _write_exclusive(directory, temporary, data, mode=mode, group=file_group)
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


def json_object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def metis_authorization(value) -> bool:
    if not isinstance(value, str):
        return False
    key = os.environ.get("METIS_KEY", "")
    return value.startswith("Bearer mt_live_") or bool(key and value == f"Bearer {key}")


def _setting_digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def update_managed_settings(
    path: Path, config: dict, mode: str, updates: dict[tuple[str, ...], object],
    *, uninstall: bool, legacy_owned: bool,
    retired: tuple[tuple[str, ...], ...] = (), legacy_retired_owned: bool = False,
) -> None:
    """Restore values the installer still owns, under lock_managed_config."""
    state_path = path.with_name(f"{path.name}.metis-{mode}.json")
    raw_state = read_config(state_path)
    if uninstall and raw_state is None and not (legacy_owned or legacy_retired_owned):
        return
    state = json.loads(raw_state) if raw_state is not None else {}
    originally_null = set(state.pop("_null_sections", ()))
    for fields in (*retired, *updates):
        restore = uninstall or fields in retired
        owned_without_state = raw_state is None and (legacy_retired_owned if fields in retired else legacy_owned)
        setting = "/".join(fields)
        base = config
        parents = []
        for depth, name in enumerate(fields[:-1], 1):
            section = "/".join(fields[:depth])
            if base.get(name) is None and not restore:
                if name in base:
                    originally_null.add(section)
                base[name] = {}
            child = base.get(name)
            if not isinstance(child, dict):
                if restore:
                    break
                raise ValueError(f"Expected a JSON object for {name} in installer configuration")
            parents.append((base, name, section))
            base = child
        else:
            name = fields[-1]
            previous = state.get(setting)
            current_digest = _setting_digest(base.get(name))
            matches_previous = previous is not None and current_digest in (
                previous["applied"], previous.get("before_write"),
            )
            if not matches_previous:
                if restore and not (previous is None and owned_without_state):
                    continue
                previous = {"present": name in base and not owned_without_state, "value": None}
                if previous["present"]:
                    previous["value"] = base[name]
            if restore:
                if not uninstall and owned_without_state and name in base:
                    state[setting] = {**previous, "applied": current_digest}
                if previous["present"]:
                    base[name] = previous["value"]
                else:
                    base.pop(name, None)
                for parent, field, section in reversed(parents):
                    if not parent[field]:
                        if section in originally_null:
                            parent[field] = None
                        else:
                            parent.pop(field)
            else:
                value = updates[fields]
                base[name] = value
                # The private state is written before replacing the config. Keep
                # ownership of the old value if replacement is interrupted.
                state[setting] = {
                    **previous,
                    "applied": _setting_digest(value),
                    "before_write": current_digest if matches_previous or owned_without_state else None,
                }
    if not uninstall:
        if originally_null:
            state["_null_sections"] = sorted(originally_null)
        write_config(state_path, json.dumps(state), backup=False, private=True)
    write_config(path, json.dumps(config, indent=2) + "\n")
    if uninstall:
        remove_config(state_path)
