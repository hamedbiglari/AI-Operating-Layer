"""
Centralized application configuration.

All configuration MUST be sourced from environment variables (or a local
.env file during development). No secrets are hard-coded here.

This module is intentionally the single place the rest of the codebase
imports settings from, so environment handling never gets duplicated.

Phase 1 addition (per Phase 0 review, "Production configuration safety"):
the default development credentials are convenient locally but must never
silently reach a production deployment. `Settings` fails fast at startup
if APP_ENV=production and any secret still holds its insecure default.
"""

from functools import lru_cache
import re

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Sentinel defaults. These exist ONLY to make local `docker compose up`
# work out of the box. They are explicitly rejected in production — see
# `Settings.forbid_insecure_defaults_in_production` below.
CLIENT_LINK_SETTINGS = ("CLIENT_HELP_URL", "CLIENT_LEARN_MORE_URL", "CLIENT_PRIVACY_URL", "CLIENT_TERMS_URL",
                        "CLIENT_DOCS_URL", "CLIENT_REPORT_PROBLEM_URL", "CLIENT_UPGRADE_URL")
_DEFAULT_SECRET_KEY = "change-me-to-a-random-64-char-secret-in-production"
_DEFAULT_DB_PASSWORD_MARKER = "aiol_dev_password"


class InsecureProductionConfigError(RuntimeError):
    """Raised when APP_ENV=production but insecure defaults are still set."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # --- Application ---
    APP_ENV: str = "development"
    APP_NAME: str = "AI Operating Layer"
    APP_DEBUG: bool = True
    # Phase 13: displayed in the merchant dashboard next to the plugin
    # version, so a support conversation starts with two known numbers
    # instead of a guess. Kept in one place; the plugin reads it from
    # /telemetry/health rather than holding a second copy.
    CORE_VERSION: str = "0.13.0"

    # --- API ---
    API_V1_PREFIX: str = "/api/v1"
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000

    # --- Database ---
    DATABASE_URL: str = "postgresql+psycopg://aiol:aiol_dev_password@postgres:5432/aiol"

    # --- Redis / Queue ---
    REDIS_URL: str = "redis://redis:6379/0"

    # --- Phase 17: AI model providers (AIExecution) ---
    # Credentials come ONLY from the environment / .env (never source,
    # tests, logs, AIExecution rows or API responses). Unset = the provider
    # is not configured and no model call is attempted.
    ANTHROPIC_API_KEY: SecretStr | None = None
    ANTHROPIC_API_BASE_URL: str = "https://api.anthropic.com"
    OPENAI_API_KEY: SecretStr | None = None
    OPENAI_API_BASE_URL: str = "https://api.openai.com"

    # v4 document intelligence (ADR-122). Provider order is a preference list; an unavailable provider
    # is skipped with its reason recorded, never silently. Mathpix sends the document OFF this
    # deployment, so it is opt-in: it is only tried when both credentials are set.
    DOCUMENT_PROVIDER_ORDER: str = "local_pdf,mathpix,markitdown,image_ocr"
    # Installed Tesseract language packs; request-level options may override this for a document.
    DOCUMENT_OCR_LANGUAGES: str = "eng+fas"
    DOCUMENT_MAX_PAGES: int = 2000
    # Largest request body accepted at all: the 50 MiB upload limit plus multipart overhead (SEC-16).
    MAX_REQUEST_BODY_BYTES: int = 51 * 1024 * 1024
    # Private persistent filesystem directory for support-ticket attachments.
    AIOL_SUPPORT_ATTACHMENT_STORE: str = "/var/lib/aiol/support-attachments"
    # below this overall extraction confidence the next provider is tried and, if none does better,
    # the extraction is flagged for human review
    DOCUMENT_MIN_CONFIDENCE: float = 0.5
    MATHPIX_APP_ID: str | None = None
    MATHPIX_APP_KEY: SecretStr | None = None
    MATHPIX_API_BASE_URL: str = "https://api.mathpix.com"
    MATHPIX_POLL_TIMEOUT_SECONDS: int = 600
    AI_PROVIDER_TIMEOUT_SECONDS: float = 30.0
    # Hard cap on a provider response body; larger is recorded as a failed
    # (invalid_response) execution rather than buffered without limit.
    AI_MAX_RESPONSE_BYTES: int = 1_000_000
    # Prices are configuration, never hardcoded (owner §87). JSON object
    # keyed "provider/model": {"input_per_mtok": "..", "output_per_mtok":
    # "..", "currency": "USD"}. A model absent here has UNKNOWN cost (NULL),
    # never 0.
    AI_MODEL_PRICING_JSON: str | None = None
    AI_VISIBILITY_MODEL: str = "claude-haiku-4-5-20251001"
    # Comma-separated "provider/model" fallback targets, tried in order.
    AI_VISIBILITY_FALLBACK_TARGETS: str = ""
    AI_VISIBILITY_MAX_OUTPUT_TOKENS: int = 400
    AI_ATTEMPTS_PER_TARGET: int = 2
    # A RUNNING execution older than this is treated as lost by its worker.
    # Must exceed AI_PROVIDER_TIMEOUT_SECONDS by a wide margin.
    AI_EXECUTION_STALE_SECONDS: int = 900
    # How often Celery beat runs ai_executions.reclaim_stale.
    AI_EXECUTION_RECLAIM_INTERVAL_SECONDS: int = 300
    # ADR-131: an AI job's worker lease, renewed before every item. Must exceed one provider call.
    AI_JOB_LEASE_SECONDS: int = 900
    # How many times a capacity-blocked job resumes by itself before it waits for the user.
    AI_JOB_MAX_AUTO_RESUMES: int = 24
    # How often Celery beat runs ai_center.recover_jobs.
    AI_JOB_RECOVERY_INTERVAL_SECONDS: int = 120
    # How often Celery beat runs documents.reclaim_stalled (ingestion jobs past their lease).
    INGESTION_RECLAIM_INTERVAL_SECONDS: int = 300

    # --- AI Center (REQ-AIC-*) ---
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt provider
    # credentials at rest. Unset = credentials cannot be stored.
    AI_CREDENTIAL_KEY: SecretStr | None = None
    # Optional semantic memory backend (Walrus). Unset = native memory only.
    WALRUS_API_URL: str | None = None
    WALRUS_DELEGATE_KEY: SecretStr | None = None

    # --- Email one-time login code (owner requirement, phases 1/13) ---
    LOGIN_CODE_TTL_SECONDS: int = 300          # owner gave no lifetime; = resend window (INFERENCE)
    LOGIN_CODE_RESEND_SECONDS: int = 300       # email-change codes only (the login code has no per-address wait)
    LOGIN_CODE_MAX_FAILURES: int = 3           # wrong guesses that cancel one code (never the account)
    # SEC-login-code-lockout replaced the owner's 1 h / 24 h account lock: no account lock exists.
    LOGIN_CODE_MAX_PER_HOUR: int = 5           # codes per address per rolling hour; generic acceptance and no email above
    LOGIN_CODE_REQUEST_IP_LIMIT_PER_MINUTE: int = 5   # code requests per IP per minute (each sends an email)
    LOGIN_CODE_IP_LIMIT_PER_MINUTE: int = 30   # code verifications per IP per minute
    # Prompt-injection defences (ADR-126). The system policy (rules + canary in the provider's system channel)
    # and output checks apply to every AI job. With quarantine on, source text scored "high" is withheld from
    # the model and replaced by a visible placeholder; off = it is still sent (fenced) but flagged.
    AI_SYSTEM_POLICY_ENABLED: bool = True
    PROMPT_INJECTION_QUARANTINE: bool = True
    # Password sign-in throttling (security audit SEC-02). Per address per minute, and per account over 15 minutes.
    LOGIN_PASSWORD_IP_LIMIT_PER_MINUTE: int = 20
    LOGIN_PASSWORD_ACCOUNT_LIMIT_PER_15_MIN: int = 10
    # The legacy password registration endpoint (/auth/register-organization) skips the emailed-code check of
    # the sign-up flow. None = enabled outside production only; set true to allow it in production (SEC-03).
    PASSWORD_REGISTRATION_ENABLED: bool | None = None
    REGISTRATION_IP_LIMIT_PER_HOUR: int = 10
    # Outbound mail stays queued until SMTP host, sender, valid port, and any supplied
    # authentication pair are complete. STARTTLS is the default; SMTP_USE_SSL supports implicit TLS.
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: SecretStr | None = None
    SMTP_STARTTLS: bool = True
    SMTP_USE_SSL: bool = False
    PASSWORD_RESET_PUBLIC_URL: str = ""
    SMTP_FROM: str | None = None
    SUPPORT_EMAIL: str | None = None
    INBOUND_EMAIL_WEBHOOK_SECRET: SecretStr | None = None
    # External support channels. Tokens and app secrets stay server-side; never expose them via APIs.
    TELEGRAM_BOT_TOKEN: SecretStr | None = None
    TELEGRAM_WEBHOOK_SECRET: SecretStr | None = None
    TELEGRAM_BOT_USERNAME: str | None = None
    WHATSAPP_ACCESS_TOKEN: SecretStr | None = None
    WHATSAPP_APP_SECRET: SecretStr | None = None
    WHATSAPP_VERIFY_TOKEN: SecretStr | None = None
    WHATSAPP_PHONE_NUMBER_ID: str | None = None
    WHATSAPP_BUSINESS_PHONE: str | None = None
    WHATSAPP_GRAPH_API_VERSION: str = "v27.0"
    WHATSAPP_SUPPORT_TEMPLATE_NAME: str | None = None
    WHATSAPP_SUPPORT_TEMPLATE_LANGUAGE: str = "en_US"
    PUBLIC_BASE_URL: str | None = None
    DASHBOARD_URL: str | None = None

    # --- Demand Intelligence connectors (REQ-DI). Unset = BLOCKED_EXTERNAL_DEPENDENCY. ---
    GSC_OAUTH_CLIENT_ID: str | None = None
    GSC_OAUTH_CLIENT_SECRET: SecretStr | None = None
    GA4_OAUTH_CLIENT_ID: str | None = None
    GA4_OAUTH_CLIENT_SECRET: SecretStr | None = None

    # --- Federated research providers (Crossref / NCBI / Europe PMC need no key; polite contact) ---
    RESEARCH_CONTACT_EMAIL: str | None = None
    NCBI_API_KEY: SecretStr | None = None

    # --- VPN / proxy advisory on the login page: X-Forwarded-For entries added by OUR OWN infrastructure ---
    TRUSTED_PROXY_HOPS: int = 0

    # --- Payments (ADR-104). None = no provider (BLOCKED_EXTERNAL_DEPENDENCY). 'sandbox' = development only. ---
    PAYMENT_PROVIDER: str | None = None
    PAYMENT_WEBHOOK_SECRET: SecretStr | None = None
    PAYMENT_WEBHOOK_TOLERANCE_SECONDS: int = 300
    WALLET_CURRENCY: str = "USD"
    # Optional manual bank-transfer instructions shown while requests await staff verification.
    WALLET_MANUAL_PAYMENT_INSTRUCTIONS: str = ""

    # --- Phase 17: browser dashboard access ---
    # Comma-separated exact origins allowed to call the API from a browser
    # (GET, and PATCH for Settings). Empty = no CORS. Never "*".
    CORS_ALLOWED_ORIGINS: str = ""
    # Needed only when the website runs on a different origin than the API AND uses the browser-session
    # cookie: without it the browser will not send that cookie cross-origin. It widens nothing by itself —
    # only the explicitly configured origins are ever allowed — but it stays off by default.
    CORS_ALLOW_CREDENTIALS: bool = False

    # --- Security ---
    SECRET_KEY: str = _DEFAULT_SECRET_KEY
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    ALGORITHM: str = "HS256"

    # --- Browser session: refresh token in an HttpOnly cookie, access token in memory (ADR-129) ---
    # A page cannot read an HttpOnly cookie, so a cross-site script cannot steal the long-lived half
    # of the session. The access token it exchanges that cookie for never leaves a JavaScript variable,
    # so it dies with the tab rather than sitting in storage waiting to be read.
    BROWSER_ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    # Absolute lifetime. Rotation issues a new secret but never extends this, so a stolen cookie
    # cannot be refreshed forever.
    REFRESH_TOKEN_EXPIRE_DAYS: int = 14
    SESSION_COOKIE_NAME: str = "aiol_session"
    # "strict" is correct when the site and the API share a registrable domain (example.com and
    # api.example.com are same-site). Only a genuinely cross-site deployment needs "none", which the
    # validator below then requires to be Secure.
    SESSION_COOKIE_SAMESITE: str = "strict"
    SESSION_COOKIE_DOMAIN: str | None = None

    # --- Official client suite (ADR-137) ---
    # Native clients (Windows, macOS, Android, iOS) have no cookie jar the server can rely on, so they
    # receive the same auth_sessions refresh secret in the response body and keep it in the operating
    # system's secure storage. Their access token is as short-lived as the browser's.
    NATIVE_ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    # Links the clients show. Each is optional: an unset link is reported as null and the client hides
    # the menu item instead of inventing a destination. Production refuses anything but https.
    CLIENT_HELP_URL: str | None = None
    CLIENT_LEARN_MORE_URL: str | None = None
    CLIENT_PRIVACY_URL: str | None = None
    CLIENT_TERMS_URL: str | None = None
    CLIENT_DOCS_URL: str | None = None
    CLIENT_REPORT_PROBLEM_URL: str | None = None
    CLIENT_UPGRADE_URL: str | None = None
    # JSON list of published client downloads: [{"platform": "windows", "status": "AVAILABLE",
    # "version": "0.1.0", "url": "https://..."}]. Empty = nothing is published, and the client says so.
    CLIENT_RELEASES_JSON: str = ""
    # Store billing rules differ from web/desktop. Until a policy-reviewed purchase flow exists for a
    # mobile platform, the upgrade link is withheld from it (ADR-137 §billing).
    CLIENT_UPGRADE_PLATFORMS: str = "web,windows,macos"
    # The Terms of Use / Privacy Policy version the sign-in checkbox accepts (ADR-139). Change it when the
    # documents change; every native sign-in then records acceptance of the new version.
    CLIENT_TERMS_VERSION: str = "2026-11-01"
    # Signed desktop updates (ADR-140). JSON object keyed "<platform>-<arch>" (e.g. "windows-x86_64",
    # "darwin-aarch64"), each {"version", "url", "signature", "notes"?, "pub_date"?}. `signature` is the minisign
    # signature `tauri build` writes next to the bundle when TAURI_SIGNING_PRIVATE_KEY is set; the app verifies it
    # against the public key compiled into it. Empty = no update is ever offered.
    CLIENT_UPDATES_JSON: str = ""

    # --- Device Intelligence (ADR-138) ---
    # Optional installation-continuity evidence. Never an identity proof, never an enforcement input
    # on its own; there is no policy engine that consumes it yet.
    DEVICE_INTELLIGENCE_ENABLED: bool = True
    DEVICE_CHALLENGE_TTL_SECONDS: int = 120
    DEVICE_OBSERVATION_RETENTION_DAYS: int = 90
    # How often the retention purge runs (celery beat). Hourly keeps the window within an hour of exact.
    DEVICE_PURGE_INTERVAL_SECONDS: int = 3600
    # Keyed pseudonyms for network observations. The version is stored with every pseudonym so the
    # key can be rotated without silently mixing two incomparable value spaces. Falls back to a key
    # derived from SECRET_KEY when unset.
    DEVICE_PSEUDONYM_KEY: SecretStr | None = None
    DEVICE_PSEUDONYM_KEY_VERSION: int = 1
    # --- Publication integrity (master prompt section 20) ---
    # External publication-status verification (Crossref / Europe PMC / PubMed)
    # requires explicit authorization. Default False: sources are recorded as
    # VERIFICATION_PENDING and are not scientific-evidence eligible until a
    # verification runs. Never silently treat "not checked" as "not retracted".
    PUBLICATION_INTEGRITY_EXTERNAL_VERIFICATION: bool = False

    # --- Embeddings ---
    # Kept configurable so the vector dimension is never hard-coded into
    # migrations/models in a way that blocks switching embedding models.
    EMBEDDING_DIMENSIONS: int = 1536

    # --- Logging ---
    LOG_LEVEL: str = "INFO"

    @property
    def is_development(self) -> bool:
        return self.APP_ENV.lower() == "development"

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.lower() == "production"

    @property
    def session_cookie_secure(self) -> bool:
        """Require HTTPS for deployed cookies; local development and HTTP-based tests use plain HTTP."""
        return self.APP_ENV.lower() not in ("development", "test")

    @property
    def session_cookie_path(self) -> str:
        """The cookie is scoped to the session endpoints, so it is never attached to a chat or
        knowledge request — those carry the bearer token instead."""
        return f"{self.API_V1_PREFIX}/auth/session"

    @property
    def password_registration_enabled(self) -> bool:
        if self.PASSWORD_REGISTRATION_ENABLED is None:
            return not self.is_production
        return self.PASSWORD_REGISTRATION_ENABLED

    @model_validator(mode="after")
    def forbid_insecure_defaults_in_production(self) -> "Settings":
        """Fail fast rather than silently boot an insecure production app.

        This is a direct fix for the Phase 0 review finding: a deployment
        that sets APP_ENV=production while forgetting to override
        SECRET_KEY or the database password must refuse to start, not run
        with development credentials.
        """
        # The default signing key is published in the source: any non-local environment running with it
        # accepts forged tokens for every tenant. Only development and test may use it (security audit SEC-09).
        samesite = self.SESSION_COOKIE_SAMESITE.lower()
        if samesite not in ("strict", "lax", "none"):
            raise InsecureProductionConfigError(
                f"SESSION_COOKIE_SAMESITE must be strict, lax or none (got {self.SESSION_COOKIE_SAMESITE!r})")
        # SameSite=None without Secure is rejected by every current browser, so the cookie would simply
        # never be stored: a silent, total loss of the session rather than a visible error.
        if samesite == "none" and not self.session_cookie_secure:
            raise InsecureProductionConfigError(
                "SESSION_COOKIE_SAMESITE=none requires a Secure cookie, which development mode does not set")
        if self.SECRET_KEY == _DEFAULT_SECRET_KEY and self.APP_ENV.lower() not in ("development", "test"):
            raise InsecureProductionConfigError(
                f"Refusing to start with APP_ENV={self.APP_ENV}: SECRET_KEY is still the published development default")
        if not self.is_production:
            return self

        problems: list[str] = []
        if self.SECRET_KEY == _DEFAULT_SECRET_KEY:
            problems.append("SECRET_KEY is still the development default")
        elif len(self.SECRET_KEY) < 32:
            problems.append("SECRET_KEY must be at least 32 characters")
        if _DEFAULT_DB_PASSWORD_MARKER in self.DATABASE_URL:
            problems.append("DATABASE_URL still contains the development password")
        if self.APP_DEBUG:
            problems.append("APP_DEBUG must be false in production")
        if (self.PAYMENT_PROVIDER or "").strip().lower() == "sandbox":
            # The sandbox provider lets an admin self-sign a "payment succeeded" event (SEC-06).
            problems.append("PAYMENT_PROVIDER=sandbox credits wallets without real payment")
        public_base = (self.PUBLIC_BASE_URL or "").strip()
        if public_base and not public_base.lower().startswith("https://"):
            problems.append("PUBLIC_BASE_URL must be an https:// URL in production")
        telegram_values = (
            bool(self.TELEGRAM_BOT_TOKEN and self.TELEGRAM_BOT_TOKEN.get_secret_value().strip()),
            bool(self.TELEGRAM_WEBHOOK_SECRET and self.TELEGRAM_WEBHOOK_SECRET.get_secret_value().strip()),
            bool((self.TELEGRAM_BOT_USERNAME or "").strip()),
        )
        if any(telegram_values):
            if not all(telegram_values):
                problems.append("Telegram support requires TELEGRAM_BOT_TOKEN, TELEGRAM_WEBHOOK_SECRET and TELEGRAM_BOT_USERNAME together")
            telegram_webhook_secret = self.TELEGRAM_WEBHOOK_SECRET.get_secret_value().strip() if self.TELEGRAM_WEBHOOK_SECRET else ""
            if telegram_webhook_secret and not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", telegram_webhook_secret):
                problems.append("TELEGRAM_WEBHOOK_SECRET must be 32-256 characters using letters, numbers, underscores, or hyphens")
            if not public_base:
                problems.append("PUBLIC_BASE_URL is required when Telegram support is configured")
        whatsapp_values = (
            bool(self.WHATSAPP_ACCESS_TOKEN and self.WHATSAPP_ACCESS_TOKEN.get_secret_value().strip()),
            bool(self.WHATSAPP_APP_SECRET and self.WHATSAPP_APP_SECRET.get_secret_value().strip()),
            bool(self.WHATSAPP_VERIFY_TOKEN and self.WHATSAPP_VERIFY_TOKEN.get_secret_value().strip()),
            bool((self.WHATSAPP_PHONE_NUMBER_ID or "").strip()),
            bool((self.WHATSAPP_BUSINESS_PHONE or "").strip()),
        )
        if any(whatsapp_values):
            if not all(whatsapp_values):
                problems.append("WhatsApp support requires access token, app secret, verify token, phone number ID and business phone together")
            if self.WHATSAPP_VERIFY_TOKEN and self.WHATSAPP_VERIFY_TOKEN.get_secret_value().strip() and len(self.WHATSAPP_VERIFY_TOKEN.get_secret_value().strip()) < 32:
                problems.append("WHATSAPP_VERIFY_TOKEN must be at least 32 characters")
            if not public_base:
                problems.append("PUBLIC_BASE_URL is required when WhatsApp support is configured")
        dashboard_url = (self.DASHBOARD_URL or "").strip()
        if dashboard_url and not dashboard_url.lower().startswith("https://"):
            problems.append("DASHBOARD_URL must be an https:// URL in production")
        for name in CLIENT_LINK_SETTINGS:
            value = (getattr(self, name) or "").strip()
            if value and not value.lower().startswith("https://"):
                problems.append(f"{name} must be an https:// URL in production")

        if problems:
            raise InsecureProductionConfigError(
                "Refusing to start with APP_ENV=production: " + "; ".join(problems)
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (env is read once per process)."""
    return Settings()


settings = get_settings()
