"""Configuration lue depuis les variables d'environnement (fichier .env via docker compose)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "oui", "on"}


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("SILLON_DATA_DIR", "/data")))
    # URL publique exacte utilisée depuis le téléphone (sert aux passkeys)
    origin: str = field(default_factory=lambda: os.getenv("SILLON_ORIGIN", "http://localhost:8096"))
    password: str = field(default_factory=lambda: os.getenv("SILLON_PASSWORD", ""))
    api_key: str = field(default_factory=lambda: os.getenv("SILLON_API_KEY", ""))
    cookie_secure: bool = field(default_factory=lambda: _bool(os.getenv("SILLON_COOKIE_SECURE"), True))
    session_days: int = field(default_factory=lambda: int(os.getenv("SILLON_SESSION_DAYS", "180")))
    discogs_token: str = field(default_factory=lambda: os.getenv("DISCOGS_TOKEN", ""))
    discogs_base: str = field(default_factory=lambda: os.getenv("DISCOGS_BASE", "https://api.discogs.com").rstrip("/"))
    currency: str = field(default_factory=lambda: os.getenv("SILLON_CURRENCY", "EUR"))
    # Heure locale (0-23) de la mise à jour nocturne des cotes ; -1 pour désactiver
    refresh_hour: int = field(default_factory=lambda: int(os.getenv("SILLON_REFRESH_HOUR", "4")))
    # Délai minimal entre deux appels Discogs (limite : 60 requêtes/minute avec un token)
    discogs_min_interval: float = field(default_factory=lambda: float(os.getenv("DISCOGS_MIN_INTERVAL", "1.1")))

    @property
    def origins(self) -> list[str]:
        """SILLON_ORIGIN peut contenir plusieurs URL séparées par des virgules."""
        return [o.strip().rstrip("/") for o in self.origin.split(",") if o.strip()]

    @property
    def rp_id(self) -> str:
        # Identifiant des passkeys : le nom de domaine de la première origine
        return urlparse(self.origins[0]).hostname or "localhost"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "sillon.db"

    @property
    def covers_dir(self) -> Path:
        return self.data_dir / "covers"


settings = Settings()
