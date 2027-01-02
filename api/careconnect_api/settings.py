"""Settings — read from env vars + secret files in ~/.config/careconnect/."""
from __future__ import annotations

import secrets
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


CFG_DIR = Path.home() / ".config" / "careconnect"


def _read_or_create_secret(path: Path, generator=lambda: secrets.token_urlsafe(48)) -> str:
    """Read a secret file at `path`. If missing, generate one and write it (mode 0600)."""
    if path.exists():
        return path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    value = generator()
    path.write_text(value)
    path.chmod(0o600)
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CC_", extra="ignore")

    # Server
    host: str = "127.0.0.1"
    port: int = 8080
    log_level: str = "info"

    # MariaDB
    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_user: str = "xiaozhi"
    db_name: str = "xiaozhi_esp32_server"
    db_password_file: Path = CFG_DIR / "mariadb-app"

    # Redis (pub/sub for WebSocket fan-out)
    redis_url: str = "redis://127.0.0.1:6379/0"

    # JWT
    jwt_secret_file: Path = CFG_DIR / "api-jwt-secret"
    jwt_algorithm: str = "HS256"
    jwt_ttl_hours: int = 12

    # Internal API calls (e.g., chat-turn notify from xiaozhi-server)
    internal_token_file: Path = CFG_DIR / "api-internal-token"

    # Client-facing API key (watcher heartbeat / status / list endpoints)
    client_api_key_file: Path = CFG_DIR / "client-api-key"

    # Watcher online window: a device is considered online if last_seen is
    # within this many seconds of the current UTC time.
    watcher_online_window_seconds: int = 300

    # Ollama (used by triage scheduler)
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_triage_model: str = "llama3.1:8b-instruct-q4_K_M"
    # Sales & Product Guide assessment. Empty = reuse ollama_triage_model.
    ollama_sales_model: str = ""
    ollama_timeout_s: float = 60.0
    # Conversational Watcher model (xiaozhi-server OllamaLLM). Health probes
    # this, not the triage model. Compose default is qwen2.5:3b.
    llm_model: str = "qwen2.5:3b"

    # Service endpoints probed by /api/health/checks
    # Defaults match docker-compose service names; override via CC_* env vars.
    xiaozhi_server_host: str = "xiaozhi-server"
    xiaozhi_ota_port: int = 8003
    xiaozhi_ws_port: int = 8000
    mqtt_host: str = "xiaozhi-mqtt-gateway"
    mqtt_port: int = 1883
    mqtt_admin_port: int = 8007
    piper_host: str = "piper-tts"
    piper_port: int = 5500
    # Public OTA hostname for display only — never the primary health probe
    # (hairpin NAT from the Orin would false-fail). Matches Caddy + firmware.
    ota_public_url: str = "https://ota.nexus.warehouse-13.biz/xiaozhi/ota/"
    # Probe timeouts (seconds)
    health_probe_timeout_s: float = 3.0
    health_total_timeout_s: float = 5.0

    # Assessment due-check (replaces the global 02:00 Care cron).
    assessment_due_check_seconds: int = 300
    # Kept for compatibility; the due-check job no longer uses these.
    triage_cron_hour: int = 2
    triage_cron_minute: int = 0
    triage_history_window_hours: int = 24
    triage_max_messages: int = 50

    # W1-A / XiaoZhi ingest path — always enabled (W1-B bridge is removed).
    xiaozhi_ingest_enabled: bool = True

    # Multi-engine TTS server (kokoro + piper + edge, OpenAI-compatible)
    tts_url: str = "http://127.0.0.1:5500"
    # Per-device voice config JSON — read/written by the voice router.
    # The xiaozhi-server reads the same file via CC_VOICE_CONFIG in its env.
    voice_config_path: str = "/data/voice_config.json"
    # Knowledge source originals. Same Docker volume as voice_config (/data,
    # compose: cc-voice). Never served publicly; download is JWT-gated.
    knowledge_source_dir: str = "/data/knowledge-sources"
    # Retrieval sidecar. Empty = extraction/indexing skipped (source stays uploaded).
    knowledge_service_url: str = ""
    knowledge_service_timeout_s: float = 120.0
    ollama_embed_model: str = "nomic-embed-text"
    # Embed+upsert batch size so the Sources UI can poll real indexed counts.
    knowledge_index_batch_size: int = 8
    # Retrieval quality (Phase 3.1). Live useful cosine hits were ~0.55–0.62;
    # the floor stays below that so modest scores are not dropped.
    knowledge_min_score: float = 0.35
    knowledge_candidate_limit: int = 15
    knowledge_result_limit: int = 5
    # Knowledge-driven Revel actions. Independent of CC_XIAOZHI_KNOWLEDGE_ENABLED.
    # Default off. Keyword Revel does not read this flag.
    knowledge_revel_enabled: bool = False
    # Nexus-system Revel signage (Phase 1 discovery) is configured via unprefixed
    # REVEL_* env vars — see revel_signage.RevelSignageSettings. Do not add a
    # CC_-prefixed key-file field here: that would encourage _read_or_create_secret.

    # Bootstrap admin credentials — read from env or secret files.
    # Usernames are fixed as admin1 / admin2 (generic, not personal).
    admin1_password_file: Path = CFG_DIR / "admin1-password"
    admin2_password_file: Path = CFG_DIR / "admin2-password"

    # Fernet key for Revel credentials and optional CareConnect secret_enc
    # (outbound push only). GET/dashboard CareConnect auth uses bcrypt hash.
    integration_secret_key_file: Path = CFG_DIR / "integration-secret-key"

    # Public Nexus portal (connection package + partner GET base).
    # Canonical host. care.nexus.warehouse-13.biz is a legacy Caddy 308 alias.
    portal_base_url: str = "https://nexus.warehouse-13.biz"
    # Used when serializing partner assessment timestamps. Matches compose TZ.
    tz: str = "America/Chicago"
    # Outbound push destination. Empty (default) = no outbound HTTP.
    # Set only to a *separate* CareConnect receiver. Same-host URLs are skipped.
    careconnect_ingest_url: str = ""
    careconnect_push_timeout_s: float = 5.0
    assessment_delivery_tick_seconds: int = 15
    assessment_delivery_max_attempts: int = 8
    assessment_delivery_backoff_base_s: float = 30.0
    assessment_delivery_lease_s: int = 90
    assessment_delivery_schema_retry_s: int = 60
    # Bridging Care companion ingest. Empty URL + execute=false means queue only.
    # Never transmit unless BRIDGINGCARE_EXECUTE_ENABLED / CC_BRIDGINGCARE_EXECUTE_ENABLED.
    bridgingcare_ingest_url: str = ""
    bridgingcare_execute_enabled: bool = False
    # Escalation and trigger-report JSON. Independent of scheduled assessment delivery.
    bridgingcare_event_execute_enabled: bool = False
    # Portal information request/response. Independent of event execute.
    # Live POST stays false until Ted authorizes integration testing.
    bridgingcare_portal_information_execute_enabled: bool = False
    bridgingcare_portal_information_url: str = ""
    # Getting to Know You personal-profile pull. Default off. This development
    # phase uses synthetic responses and must not call the live endpoint.
    bridgingcare_personal_profile_execute_enabled: bool = False
    bridgingcare_personal_profile_url: str = ""
    nexus_personal_profile_secret_file: Path = CFG_DIR / "nexus-personal-profile-secret-absent"
    # Dedicated Portal information secret. Never the assessment ingest key.
    # Do not auto-create. Missing file fails closed when live POST is enabled.
    nexus_portal_information_secret_file: Path = CFG_DIR / "nexus-portal-information-secret-absent"
    bridgingcare_api_key_file: Path = CFG_DIR / "bridgingcare-api-key-absent"
    # Inbound M2M for GET assessment-config. Identifier is not a secret.
    # Hash file is installed by hand (bcrypt only). Do not auto-create —
    # a missing file fails closed (all inbound requests 401).
    bridgingcare_inbound_client_id: str = ""
    bridgingcare_inbound_secret_hash_file: Path = (
        CFG_DIR / "bridgingcare-inbound-secret-hash-absent"
    )
    # Ask Sam only. Empty means the conversation fails closed. This does not
    # change the companion model in CC_LLM_MODEL / llm_model.
    sam_knowledge_base_ids: str = ""
    # Integration agent for Ask Sam. Empty fails closed. Not accepted from a request.
    sam_client_id: str = ""
    sam_conversation_timeout_s: float = 20.0
    bridgingcare_timeout_s: float = 5.0
    bridgingcare_tick_seconds: int = 15
    bridgingcare_max_attempts: int = 8
    bridgingcare_backoff_base_s: float = 30.0

    # Google Calendar (read-only iCal). Poller speaks timed occurrences only.
    gcal_poll_seconds: int = 60
    gcal_due_lookback_seconds: int = 90
    gcal_due_lookahead_seconds: int = 15
    gcal_fetch_timeout_s: float = 10.0
    gcal_max_ics_bytes: int = 2_000_000
    gcal_fired_retain_days: int = 14
    gcal_upcoming_days: int = 14

    # ----- derived (lazy) -----
    @property
    def careconnect_assessment_url(self) -> str:
        return (
            f"{self.portal_base_url.rstrip('/')}"
            "/api/v1/integrations/careconnect/assessment"
        )

    @property
    def db_password(self) -> str:
        return self.db_password_file.read_text().strip()

    @property
    def jwt_secret(self) -> str:
        return _read_or_create_secret(self.jwt_secret_file)

    @property
    def internal_token(self) -> str:
        return _read_or_create_secret(self.internal_token_file)

    @property
    def client_api_key(self) -> str:
        return _read_or_create_secret(self.client_api_key_file)

    @property
    def db_url_async(self) -> str:
        # SQLAlchemy async URL via aiomysql
        return (
            f"mysql+aiomysql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"
        )


settings = Settings()
