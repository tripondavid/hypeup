"""Settings from the environment and the repo-root .env. Only the variables the api needs are read."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_DIR = REPO_ROOT / "contracts" / "fixtures"


def _dotenv(name: str) -> str | None:
    env_file = REPO_ROOT / ".env"
    if not env_file.is_file():
        return None
    match = re.search(rf"^{re.escape(name)}=(.*)$", env_file.read_text(encoding="utf-8"), re.MULTILINE)
    return match.group(1).strip() if match else None


def env(name: str, default: str) -> str:
    value = os.getenv(name) or _dotenv(name)
    return value if value else default


def _sqlite_path(url: str) -> Path:
    if not url.startswith("sqlite:///"):
        raise ValueError("DATABASE_URL must be sqlite:///<path> for the hackathon build")
    path = Path(url.removeprefix("sqlite:///"))
    return path if path.is_absolute() else REPO_ROOT / path


def _uploads_path(raw: str) -> Path:
    path = Path(raw.strip())
    return path if path.is_absolute() else REPO_ROOT / path


@dataclass
class Settings:
    database_path: Path = field(default_factory=lambda: _sqlite_path(env("DATABASE_URL", "sqlite:///./hypeup.db")))
    uploads_dir: Path = field(default_factory=lambda: _uploads_path(env("UPLOADS_DIR", "uploads")))
    ai_worker_url: str = field(default_factory=lambda: env("AI_WORKER_URL", "http://localhost:8001"))
    # worker: call the ai-worker (audit, clips, tag suggestions), falling back to offline results if it fails;
    # mock: never call it.
    worker_mode: str = field(default_factory=lambda: env("WORKER_MODE", "worker"))
    audit_timeout_sec: float = field(default_factory=lambda: float(env("AUDIT_TIMEOUT_SEC", "180")))
    clips_timeout_sec: float = field(default_factory=lambda: float(env("CLIPS_TIMEOUT_SEC", "300")))
    platform_fee_pct: Decimal = field(default_factory=lambda: Decimal(env("PLATFORM_FEE_PCT", "10")))
    # cache: cached demo numbers (contracts/fixtures/post-metrics.json). Scraping real posts is not built yet.
    metrics_source: str = field(default_factory=lambda: env("METRICS_SOURCE", "cache"))
    # Platform benchmarks show a segment's numbers only with at least this many creators in it (never below 2).
    synthetic_demo: bool = field(default_factory=lambda: env("SYNTHETIC_DEMO", "false").lower() in ("1", "true", "yes"))
    benchmark_min_creators: int = field(default_factory=lambda: max(2, int(env("BENCHMARK_MIN_CREATORS", "5"))))
    metrics_recheck_max_days: int = field(default_factory=lambda: int(env("METRICS_RECHECK_MAX_DAYS", "5")))
    metrics_recheck_interval_hours: int = field(default_factory=lambda: int(env("METRICS_RECHECK_INTERVAL_HOURS", "24")))
    # TikTok Login Kit (fork experiment). Redirect must be a registered https URL, e.g. https://<api-domain>/oauth/tiktok/callback.
    tiktok_client_key: str = field(default_factory=lambda: env("TIKTOK_CLIENT_KEY", ""))
    tiktok_client_secret: str = field(default_factory=lambda: env("TIKTOK_CLIENT_SECRET", ""))
    tiktok_redirect_uri: str = field(default_factory=lambda: env("TIKTOK_REDIRECT_URI", ""))
    tiktok_scopes: str = field(default_factory=lambda: env(
        "TIKTOK_SCOPES", "user.info.basic,user.info.profile,user.info.stats,video.list"))  # add ,video.upload once the Content Posting API is on
    # YouTube (Google OAuth, read-only). Redirect: https://<api-domain>/oauth/youtube/callback, registered in Google Cloud.
    google_client_id: str = field(default_factory=lambda: env("GOOGLE_CLIENT_ID", ""))
    google_client_secret: str = field(default_factory=lambda: env("GOOGLE_CLIENT_SECRET", ""))
    youtube_redirect_uri: str = field(default_factory=lambda: env("YOUTUBE_REDIRECT_URI", ""))
    # Where the browser goes after connecting an account (the web app).
    web_app_url: str = field(default_factory=lambda: env("WEB_APP_URL", "http://localhost:3000"))
    # Clerk sign-in (fork). The publishable key is public; it tells us which Clerk instance issues the tokens.
    clerk_publishable_key: str = field(default_factory=lambda: env(
        "CLERK_PUBLISHABLE_KEY", env("NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY", "")))
    # Web addresses allowed as the token's authorized party (azp); empty = the CORS origins.
    clerk_authorized_parties: list[str] = field(default_factory=lambda: [o.strip() for o in env(
        "CLERK_AUTHORIZED_PARTIES", "").split(",") if o.strip()])
    # One-click demo accounts (POST /auth/login). Keep "true" locally; set "false" on a public deployment.
    demo_login: bool = field(default_factory=lambda: env("DEMO_LOGIN", "true").lower() in ("1", "true", "yes"))
    # Hardening for a public deployment (0 = no limit). See docs/deployment.md.
    max_video_mb: int = field(default_factory=lambda: int(env("MAX_VIDEO_MB", "100")))
    max_storage_mb: int = field(default_factory=lambda: int(env("MAX_STORAGE_MB", "0")))  # all of uploads/
    uploads_per_day: int = field(default_factory=lambda: int(env("UPLOADS_PER_DAY", "0")))  # videos + footage, per account
    events_per_day: int = field(default_factory=lambda: int(env("EVENTS_PER_DAY", "0")))  # per brand
    # The /docs test page and the API map; default: only where demo login is on (locally).
    public_docs: bool | None = field(default_factory=lambda: (lambda v: None if v == "" else v.lower() in ("1", "true", "yes"))(
        env("PUBLIC_DOCS", "")))
    # Signs demo login tokens. The default is fine for a local demo; set API_TOKEN_SECRET anywhere shared.
    token_secret: str = field(default_factory=lambda: env("API_TOKEN_SECRET", "hypeup-local-demo-only"))
    cors_origins: list[str] = field(default_factory=lambda: [o.strip() for o in env(
        "API_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",") if o.strip()])

    def __post_init__(self) -> None:
        if self.public_docs is None:
            self.public_docs = self.demo_login
        if not Decimal(0) <= self.platform_fee_pct <= Decimal(100):
            raise ValueError("PLATFORM_FEE_PCT must be between 0 and 100")
        if self.metrics_source not in ("cache", "tiktok"):
            raise ValueError("METRICS_SOURCE must be 'cache' or 'tiktok'")
        if self.worker_mode not in ("worker", "mock"):
            raise ValueError("WORKER_MODE must be 'worker' or 'mock'")
