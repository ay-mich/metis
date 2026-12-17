"""Configuration, validation, and private secret storage for the Metis local collector."""

from __future__ import annotations

import base64
import ipaddress
import logging
import os
import re
import secrets
import socket
import tempfile
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator

from metis.ingest.allowlist import safe_metadata_text

logger = logging.getLogger("metis.collector.config")

CONFIG_FILENAME = "config.json"
INGEST_KEY_FILENAME = "ingest.key"
QUEUE_KEY_FILENAME = "queue.key"
CONTROL_TOKEN_FILENAME = "control.token"
AGENT_CONFIG_CACHE_FILENAME = "agent-config-cache.json"
KEYRING_SERVICE_NAME = "metis-collector"

_COLLECTOR_ID_RE = re.compile(r"^[A-Za-z0-9._:-]+$")


def is_loopback_host(host: str) -> bool:
    """Return True if *host* resolves syntactically to localhost or a loopback IP."""
    cleaned = host.strip().strip("[]")
    if not cleaned:
        return False
    if cleaned.lower() == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    mapped = getattr(addr, "ipv4_mapped", None)
    return bool(mapped is not None and mapped.is_loopback)


def _default_hostname() -> str:
    try:
        raw = socket.gethostname()
    except OSError:
        return "unknown"
    return safe_metadata_text(raw) or "unknown"


def ingest_key_prefix(key: str) -> str:
    """Return a non-sensitive prefix of an ingest key for logs and status output."""
    if len(key) > 12:
        return f"{key[:12]}..."
    return "***"


def ensure_private_dir(path: Path) -> Path:
    """Create directory if needed and enforce 0o700 permissions on POSIX."""
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        os.chmod(path, 0o700)
    return path


def chmod_private(path: Path, mode: int = 0o600) -> None:
    """Enforce restrictive file permissions on POSIX."""
    if os.name == "posix" and path.exists():
        os.chmod(path, mode)


def write_private_file(path: Path, data: bytes | str, mode: int = 0o600) -> Path:
    """Atomically write *data* to *path* with restrictive permissions."""
    ensure_private_dir(path.parent)
    payload = data.encode("utf-8") if isinstance(data, str) else data
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        if os.name == "posix":
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        chmod_private(tmp_path, mode)
        os.replace(tmp_path, path)
        chmod_private(path, mode)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return path


class CollectorConfig(BaseModel):
    """Validated configuration for a local or gateway Metis OTLP collector."""

    collector_id: str = Field(default_factory=lambda: f"col-{uuid4().hex[:16]}")
    listen_host: str = "127.0.0.1"
    allow_non_loopback: bool = False
    listen_port: int = Field(default=4318, ge=1024, le=65535)
    upstream_url: str = "http://localhost:8000"
    deployment_mode: Literal["local", "gateway"] = "local"
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".metis" / "collector")
    max_buffer_bytes: int = Field(default=512 * 1024 * 1024, ge=65536)
    max_retention_days: int = Field(default=7, ge=1, le=90)
    buffer_warning_pct: float = Field(default=80.0, ge=1.0, le=100.0)
    eviction_policy: Literal["drop_oldest", "reject_new"] = "drop_oldest"
    initial_retry_delay_sec: float = Field(default=5.0, ge=0.05, le=300.0)
    max_retry_delay_sec: float = Field(default=300.0, ge=0.1, le=3600.0)
    degraded_failure_threshold: int = Field(default=3, ge=1, le=50)
    degraded_probe_interval_sec: float = Field(default=60.0, ge=0.1, le=3600.0)
    offline_log_interval_sec: float = Field(default=3600.0, ge=1.0, le=86400.0)
    recovery_jitter_max_sec: float = Field(default=30.0, ge=0.0, le=300.0)
    replay_max_batches_per_sec: float = Field(default=4.0, ge=0.1, le=100.0)
    heartbeat_interval_sec: float = Field(default=60.0, ge=5.0, le=3600.0)
    use_os_keyring: bool = False
    hostname: str = Field(default_factory=_default_hostname)
    developer_identifier: str | None = None

    @field_validator("collector_id")
    @classmethod
    def _validate_collector_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not (1 <= len(cleaned) <= 128) or not _COLLECTOR_ID_RE.fullmatch(cleaned):
            raise ValueError(
                "collector_id must be 1..128 characters matching [A-Za-z0-9._:-]+"
            )
        return cleaned

    @field_validator("data_dir", mode="after")
    @classmethod
    def _normalize_data_dir(cls, value: Path) -> Path:
        return value.expanduser()

    @field_validator("upstream_url")
    @classmethod
    def _validate_upstream_url(cls, value: str) -> str:
        raw = value.strip()
        parsed = urlsplit(raw)
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("upstream_url must not embed username or password")
        scheme = parsed.scheme.lower()
        if scheme not in ("https", "http"):
            raise ValueError("upstream_url must use https:// or loopback http://")
        if not parsed.hostname:
            raise ValueError("upstream_url must include a hostname")
        if scheme == "http" and not is_loopback_host(parsed.hostname):
            raise ValueError(
                "Plain http:// upstream_url is only allowed for loopback hosts"
            )
        if parsed.query or parsed.fragment:
            raise ValueError(
                "upstream_url must not contain query parameters or fragments"
            )
        path = parsed.path.rstrip("/")
        return urlunsplit((scheme, parsed.netloc, path, "", ""))

    @field_validator("hostname")
    @classmethod
    def _sanitize_hostname(cls, value: str) -> str:
        return safe_metadata_text(value) or "unknown"

    @field_validator("developer_identifier")
    @classmethod
    def _sanitize_developer_identifier(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return safe_metadata_text(value)

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> CollectorConfig:
        if not self.allow_non_loopback and not is_loopback_host(self.listen_host):
            raise ValueError(
                "listen_host must be a loopback address unless allow_non_loopback=True"
            )
        if self.max_retry_delay_sec < self.initial_retry_delay_sec:
            raise ValueError("max_retry_delay_sec must be >= initial_retry_delay_sec")
        return self


def _keyring_account(config: CollectorConfig, name: str) -> str:
    return f"{config.collector_id}:{name}"


def _import_keyring() -> tuple[Any, type[BaseException]] | None:
    try:
        import keyring  # type: ignore[import-not-found]
    except ImportError:
        return None
    try:
        from keyring.errors import KeyringError  # type: ignore[import-not-found]
    except ImportError:
        return keyring, RuntimeError
    return keyring, KeyringError


def store_secret(config: CollectorConfig, name: str, value: str) -> None:
    """Persist a secret in the OS keyring if enabled & available, else 0o600 file."""
    ensure_private_dir(config.data_dir)
    if config.use_os_keyring:
        loaded = _import_keyring()
        if loaded is None:
            logger.debug(
                "keyring package not installed; falling back to private file for %s",
                name,
            )
        else:
            keyring_mod, keyring_err = loaded
            try:
                keyring_mod.set_password(
                    KEYRING_SERVICE_NAME, _keyring_account(config, name), value
                )
                return
            except (keyring_err, OSError, RuntimeError) as exc:
                logger.warning(
                    "OS keyring unavailable for %s (%s); falling back to private file",
                    name,
                    type(exc).__name__,
                )
    write_private_file(config.data_dir / name, value, mode=0o600)


def load_secret(config: CollectorConfig, name: str) -> str | None:
    """Load a secret from OS keyring (if enabled & present) or private file in data_dir."""
    if config.use_os_keyring:
        loaded = _import_keyring()
        if loaded is not None:
            keyring_mod, keyring_err = loaded
            try:
                secret = keyring_mod.get_password(
                    KEYRING_SERVICE_NAME, _keyring_account(config, name)
                )
                if secret is not None:
                    return secret
            except (keyring_err, OSError, RuntimeError) as exc:
                logger.warning(
                    "OS keyring read failed for %s (%s); checking private file",
                    name,
                    type(exc).__name__,
                )
    path = config.data_dir / name
    if not path.exists():
        return None
    chmod_private(path, 0o600)
    raw = path.read_text(encoding="utf-8").strip()
    return raw or None


def ensure_queue_key(config: CollectorConfig) -> bytes:
    """Load or create the 32-byte AES-256-GCM queue encryption key."""
    path = config.data_dir / QUEUE_KEY_FILENAME
    if config.use_os_keyring:
        existing = load_secret(config, QUEUE_KEY_FILENAME)
        if existing is not None:
            decoded = _decode_queue_key_text(existing)
            if decoded is not None:
                return decoded
    if path.exists():
        chmod_private(path, 0o600)
        raw_bytes = path.read_bytes()
        if len(raw_bytes) == 32:
            return raw_bytes
        decoded = _decode_queue_key_text(
            raw_bytes.decode("utf-8", errors="ignore").strip()
        )
        if decoded is not None:
            return decoded
        raise ValueError("Existing queue.key is malformed")

    if (config.data_dir / "queue.db").exists():
        raise ValueError(
            "Queue encryption key unavailable. Restore it before starting the collector."
        )
    raw_key = os.urandom(32)
    encoded = base64.urlsafe_b64encode(raw_key).decode("ascii")
    store_secret(config, QUEUE_KEY_FILENAME, encoded)
    return raw_key


def _decode_queue_key_text(text: str) -> bytes | None:
    if not text:
        return None
    try:
        padded = text + "=" * (-len(text) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return None
    return decoded if len(decoded) == 32 else None


def ensure_control_token(config: CollectorConfig) -> str:
    """Load or create the loopback control plane bearer token."""
    path = config.data_dir / CONTROL_TOKEN_FILENAME
    if path.exists():
        chmod_private(path, 0o600)
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    token = secrets.token_urlsafe(32)
    write_private_file(path, token, mode=0o600)
    return token


def save_config(config: CollectorConfig) -> Path:
    """Persist collector configuration atomically with 0o600 permissions."""
    ensure_private_dir(config.data_dir)
    return write_private_file(
        config.data_dir / CONFIG_FILENAME,
        config.model_dump_json(indent=2),
        mode=0o600,
    )


def load_config(data_dir: Path | str) -> CollectorConfig:
    """Load CollectorConfig from *data_dir*/config.json."""
    target = Path(data_dir).expanduser() / CONFIG_FILENAME
    if not target.exists():
        raise FileNotFoundError(f"Collector config not found at {target}")
    chmod_private(target, 0o600)
    return CollectorConfig.model_validate_json(target.read_text(encoding="utf-8"))


def init_collector_dir(
    data_dir: Path | str,
    *,
    upstream_url: str = "http://localhost:8000",
    ingest_key: str | None = None,
    deployment_mode: Literal["local", "gateway"] = "local",
    listen_host: str = "127.0.0.1",
    listen_port: int = 4318,
    allow_non_loopback: bool = False,
    developer_identifier: str | None = None,
    use_os_keyring: bool = False,
    collector_id: str | None = None,
    force: bool = False,
) -> tuple[CollectorConfig, str]:
    """Initialize collector directory, config.json, queue.key, control.token, and ingest.key."""
    target_dir = ensure_private_dir(Path(data_dir).expanduser())
    config_path = target_dir / CONFIG_FILENAME

    existing = load_config(target_dir) if config_path.exists() else None
    # --force may update service settings but never transfers a queue.
    if existing:
        previous = load_secret(existing, INGEST_KEY_FILENAME)
        if ingest_key and previous and previous != ingest_key.strip():
            raise ValueError(
                "Use collector resume --update-key for rotation or choose a separate data directory."
            )
        if collector_id and collector_id != existing.collector_id:
            raise ValueError(
                "Use a separate data directory for a new collector identity."
            )
        use_os_keyring = existing.use_os_keyring

    kwargs: dict[str, object] = {
        "upstream_url": upstream_url,
        "deployment_mode": deployment_mode,
        "listen_host": listen_host,
        "listen_port": listen_port,
        "allow_non_loopback": allow_non_loopback,
        "data_dir": target_dir,
        "developer_identifier": developer_identifier,
        "use_os_keyring": use_os_keyring,
    }
    if collector_id is not None:
        kwargs["collector_id"] = collector_id
    elif existing:
        kwargs["collector_id"] = existing.collector_id

    if existing:
        kwargs = {**existing.model_dump(), **kwargs}
    config = CollectorConfig(**kwargs)
    if existing and config.upstream_url != existing.upstream_url:
        raise ValueError(
            "Use a separate collector data directory for a different upstream."
        )
    if ingest_key is not None and not ingest_key.strip():
        raise ValueError("ingest_key must not be empty")
    ensure_queue_key(config)
    save_config(config)
    control_token = ensure_control_token(config)
    if ingest_key is not None:
        store_secret(config, INGEST_KEY_FILENAME, ingest_key.strip())
    return config, control_token
