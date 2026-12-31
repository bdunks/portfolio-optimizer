"""Backend-only storage of completed E*TRADE grants, never pending or preview state."""

import logging
from hashlib import sha256

import keyring
from keyring.backend import KeyringBackend
from keyring.backends.chainer import ChainerBackend
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger(__name__)
_SERVICE = "portfolio-optimizer.etrade.production"


class AccessToken(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    token: str = Field(min_length=1, repr=False)
    secret: str = Field(min_length=1, repr=False)
    last_activity_at: AwareDatetime
    expires_at: AwareDatetime


def system_keyring() -> KeyringBackend | None:
    try:
        backend = keyring.get_keyring()
        # A chain is priority-ordered but may fall back to plaintext. Use one OS store.
        candidates = backend.backends if isinstance(backend, ChainerBackend) else [backend]
        for candidate in candidates:
            if type(candidate).__module__ in {
                "keyring.backends.SecretService",
                "keyring.backends.kwallet",
                "keyring.backends.libsecret",
                "keyring.backends.macOS",
                "keyring.backends.Windows",
            }:
                return candidate
    except Exception:  # noqa: BLE001 - platform-specific failures may contain credentials
        logger.warning("OS keyring unavailable; E*TRADE access will be memory-only")
        return None
    logger.warning("No supported OS keyring; E*TRADE access will be memory-only")
    return None


class AccessStore:
    def __init__(self, backend: KeyringBackend, consumer_key: str, account_key: str | None) -> None:
        self._backend = backend
        self._name = sha256(f"{consumer_key}\0{account_key or ''}".encode()).hexdigest()

    def load(self) -> AccessToken | None:
        try:
            raw = self._backend.get_password(_SERVICE, self._name)
        except Exception:  # noqa: BLE001 - OS keyrings also raise native exceptions
            logger.warning("Could not read E*TRADE access from OS keyring")
            return None
        if raw is None:
            return None
        try:
            return AccessToken.model_validate_json(raw)
        except ValidationError:
            logger.warning("Ignoring invalid E*TRADE access in OS keyring")
            self.clear()
            return None

    def save(self, access: AccessToken) -> None:
        try:
            self._backend.set_password(_SERVICE, self._name, access.model_dump_json())
        except Exception:  # noqa: BLE001 - don't expose the backend exception or retain an old grant
            logger.warning("Could not save E*TRADE access; continuing in memory")
            self.clear()

    def clear(self) -> None:
        try:
            self._backend.delete_password(_SERVICE, self._name)
        except Exception:  # noqa: BLE001 - local invalidation must still succeed
            logger.warning("Could not remove E*TRADE access from OS keyring")
