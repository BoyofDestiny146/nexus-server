"""careconnect direct-DB persistence layer for xiaozhi-server.

Replaces the inherited Java manager-api round-trip with a direct MariaDB
write into the same ``ai_agent_chat_history`` table the careconnect bridge
writes to. Both ingest paths converge on one DB row shape so the dashboard,
daily 02:00 triage, and Chroma RAG don't need to know which protocol
delivered a given turn.

Mirrors the pattern in ``careconnect/bridge/bridge_skeleton.py`` (lines
~120-280): pymysql connect against ``xiaozhi_esp32_server`` using the
shared credential at ``~/.config/careconnect/mariadb-app``; INSERT one row
per turn keyed by mac_address; fire-and-forget POST to the careconnect-api
internal-notify endpoint so the dashboard's Redis pub/sub WebSocket
subscribers see the row in real time.

Exported function ``report(...)`` matches the signature of the original
``config.manage_api_client.manage_report`` so ``core/handle/reportHandle.py``
can swap in a one-line import change.

Created 2026-05-04.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlparse

import httpx
import pymysql

TAG = __name__
log = logging.getLogger(TAG)

HOME = Path.home()

# Resolved at read time so a single image works on both:
#   - bare-metal dev Jetson: ``~/.config/careconnect/<name>``
#   - fallback: ``~/.config/careconnect/secrets/<name>`` (mount)
_SECRET_DIRS = [
    HOME / ".config" / "careconnect" / "secrets",
    HOME / ".config" / "careconnect",
]


# careconnect: explicit per-secret file overrides. Compose sets these to the
# mounted docker-secret paths (e.g. /run/secrets/mariadb-app). Honoring them is
# the clean container-native fix: it removes the dependency on HOME resolving to
# a path under which cc-secrets happens to be mounted (the container runs as
# root with HOME=/root, but the upstream mount targeted a different HOME, which
# caused "No such file: /root/.config/careconnect/secrets/mariadb-app" and broke
# persona lookup + chat-history writes). Env override > HOME-relative search.
_SECRET_ENV = {
    "mariadb-app": "CC_DB_PASSWORD_FILE",
    "api-internal-token": "CC_INTERNAL_TOKEN_FILE",
}


def _find_secret(name: str) -> Path:
    # 1) explicit env override pointing at the exact file (container-native).
    env_var = _SECRET_ENV.get(name)
    if env_var:
        env_path = os.environ.get(env_var)
        if env_path:
            p = Path(env_path)
            if p.exists():
                return p
    # 2) HOME-relative search (bare-metal dev + legacy mount layouts).
    for d in _SECRET_DIRS:
        p = d / name
        if p.exists():
            return p
    # Return the env-override path if set (names the configured path in errors),
    # else the secrets/ candidate so the error message names a sane path.
    if env_var and os.environ.get(env_var):
        return Path(os.environ[env_var])
    return _SECRET_DIRS[0] / name


# Bridge / api hosts. Override via env when running in containers.
NOTIFY_URL = os.environ.get(
    "CC_NOTIFY_URL", "http://127.0.0.1:8080/api/internal/notify/chat-turn"
)
REVEL_COMMAND_URL = os.environ.get(
    "CC_REVEL_COMMAND_URL", "http://127.0.0.1:8080/api/internal/revel/command"
)
COMMAND_TRIGGER_URL = os.environ.get(
    "CC_COMMAND_TRIGGER_URL",
    "http://127.0.0.1:8080/api/internal/command-triggers/evaluate",
)
PORTAL_SPEECH_DELIVERED_URL = os.environ.get(
    "CC_PORTAL_SPEECH_DELIVERED_URL",
    "http://127.0.0.1:8080/api/internal/portal-information/speech-delivered",
)
KNOWLEDGE_SEARCH_URL = os.environ.get(
    "CC_KNOWLEDGE_SEARCH_URL",
    "http://127.0.0.1:8080/api/internal/device/{mac}/knowledge-search",
)
SESSION_PERSONA_ROUTE = "/api/internal/device/{mac}/session-persona"
CALENDAR_ROUTE = "/api/internal/device/{mac}/calendar"
DB_HOST = os.environ.get("CC_DB_HOST", "127.0.0.1")
DB_PORT = int(os.environ.get("CC_DB_PORT", "3306"))
DB_USER = os.environ.get("CC_DB_USER", "xiaozhi")
DB_NAME = os.environ.get("CC_DB_NAME", "xiaozhi_esp32_server")

# Singletons resolved on first call so import-time failures don't kill
# xiaozhi-server boot. The credential files are written at careconnect-api
# first-run and persist; if missing we surface a clear error per call.
_db_password: Optional[str] = None
_internal_token: Optional[str] = None


def _password() -> str:
    global _db_password
    if _db_password is None:
        _db_password = _find_secret("mariadb-app").read_text().strip()
    return _db_password


def _token() -> Optional[str]:
    global _internal_token
    if _internal_token is None:
        p = _find_secret("api-internal-token")
        if p.exists():
            _internal_token = p.read_text().strip()
    return _internal_token


def _connect():
    return pymysql.connect(
        host=DB_HOST, port=DB_PORT,
        user=DB_USER, password=_password(),
        database=DB_NAME,
        charset="utf8mb4",
        autocommit=True,
    )


def _normalize_mac(mac_address: str) -> str:
    """Strip colons/dashes/spaces, uppercase. Physical-device key.

    Lockstep with ``api/careconnect_api/watcher_device.py:stripped_mac``.
    """
    return (mac_address or "").strip().upper().replace(":", "").replace("-", "").replace(" ", "")


def _colon_mac(mac_address: str):
    stripped = _normalize_mac(mac_address)
    if len(stripped) == 12 and all(c in "0123456789ABCDEF" for c in stripped):
        return ":".join(stripped[i : i + 2] for i in range(0, 12, 2))
    return None


def _canonical_store_mac(mac_address: str) -> str:
    """Format written on INSERT. 12-hex MACs use colon-separated uppercase."""
    return _colon_mac(mac_address) or _normalize_mac(mac_address)


def _display_mac(mac_address: str) -> str:
    return _colon_mac(mac_address) or (mac_address or "").strip().upper()


def _mac_lookup_candidates(mac_address: str) -> list:
    """Formats that may already exist in ai_device (heartbeat vs onboard)."""
    upper = (mac_address or "").strip().upper()
    stripped = _normalize_mac(upper)
    out = []
    for cand in (upper, stripped, _colon_mac(upper)):
        if cand and cand not in out:
            out.append(cand)
    return out


def _now_utc_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _device_id_for_mac(mac: str) -> str:
    """Deterministic PK from stripped hex — same as API device_id_for_mac."""
    key = _normalize_mac(mac).lower()
    return f"watcher-{key[:24]}"


def normalize_app_version(raw) -> Optional[str]:
    """Keep the OTA application.version string within ai_device.app_version."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    return text[:20]


def record_ota_checkin(mac_address: str, app_version=None, registration=None) -> bool:
    """Store the firmware version the device already sent on OTA, and refresh
    last communication timestamps. Fail-open: never raise to the OTA path.

    Optional ``registration`` is untrusted ``device_registration`` metadata.
    """
    if not ensure_watcher_device(mac_address, registration=registration):
        return False
    version = normalize_app_version(app_version)
    now = _now_utc_naive()
    candidates = _mac_lookup_candidates(mac_address)
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                row = None
                for cand in candidates:
                    cur.execute(
                        "SELECT id FROM ai_device WHERE mac_address = %s LIMIT 1",
                        (cand,),
                    )
                    row = cur.fetchone()
                    if row:
                        break
                if not row:
                    return False
                if version:
                    cur.execute(
                        """
                        UPDATE ai_device
                           SET app_version = %s,
                               last_connected_at = %s,
                               last_seen = %s
                         WHERE id = %s
                        """,
                        (version, now, now, row[0]),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE ai_device
                           SET last_connected_at = %s,
                               last_seen = %s
                         WHERE id = %s
                        """,
                        (now, now, row[0]),
                    )
                # The OTA application.version already stored above is the
                # version the device reported. Do not let optional
                # commissioning firmware_version replace it.
                metadata = dict(registration or {})
                if version:
                    metadata.pop("firmware_version", None)
                _apply_registration_sql(cur, row[0], metadata or None)
            return True
        finally:
            conn.close()
    except Exception as e:
        log.error("careconnect_db.record_ota_checkin mac=%s failed: %s", mac_address, e)
        return False


def _apply_registration_sql(cur, device_id: str, registration=None, firmware_fallback=None) -> None:
    """Fill empty registration fields. Fail-open if columns are absent.

    Writes only the new values, and only when the stored field is still empty
    (category also requires an unlocked row). Does not read-modify-write the
    current alias, category, or firmware, so a concurrent administrator
    correction or OTA version update is not overwritten. A reported firmware
    version wins over optional commissioning firmware_version.
    """
    try:
        from config.device_registration import (
            normalize_firmware_version,
            parse_device_registration,
        )
    except Exception:
        return
    parsed = parse_device_registration(registration) if registration else {}
    reported = normalize_firmware_version(firmware_fallback)
    firmware = reported or parsed.get("firmware_version")
    suggested = parsed.get("agent_name")
    category = parsed.get("device_category")
    if not suggested and not category and not firmware:
        return
    try:
        assignments = []
        params = []
        if suggested:
            assignments.append(
                "requested_name = CASE "
                "WHEN requested_name IS NULL OR requested_name = '' THEN %s "
                "ELSE requested_name END"
            )
            params.append(suggested)
        if category:
            assignments.append(
                "device_category = CASE "
                "WHEN (category_locked IS NULL OR category_locked = 0) "
                "AND (device_category IS NULL OR device_category = '') THEN %s "
                "ELSE device_category END"
            )
            params.append(category)
        if firmware:
            assignments.append("app_version = %s")
            params.append(firmware)
        params.append(device_id)
        cur.execute(
            "UPDATE ai_device SET " + ", ".join(assignments) + " WHERE id = %s",
            tuple(params),
        )
    except Exception as e:
        log.warning(
            "careconnect_db registration metadata skipped id=%s: %s", device_id, e
        )


def ensure_watcher_device(mac_address: str, registration=None) -> bool:
    """Upsert a W1-A SenseCAP Watcher into ``ai_device`` on WebSocket connect.

    Mirrors ``api/careconnect_api/watcher_device.py:ensure_watcher_device``:
    create a minimal unbound row if the MAC is new; otherwise only refresh
    ``last_connected_at`` and ``last_seen``. Never binds ``agent_id``, never
    overwrites alias / client_device_id / telemetry.

    Optional ``registration`` is untrusted device_registration metadata.
    Historical W1-A / sensecap_watcher defaults are preserved on insert so
    existing attach and heartbeat tests keep working. Category is stored
    separately and is not inferred from that default.

    ``ai_device.id`` is always ``watcher-<stripped-hex>`` so colon and
    stripped spellings collide on the primary key if two connects race.
    No unique index on mac_address is required.

    Returns True if a row was ensured, False if mac was empty or DB failed
    (failures are logged, never raised to the WS path).
    """
    if not _normalize_mac(mac_address):
        return False
    now = _now_utc_naive()
    candidates = _mac_lookup_candidates(mac_address)
    device_id = _device_id_for_mac(mac_address)
    store_mac = _canonical_store_mac(mac_address)
    shown = _display_mac(mac_address)
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                row = None
                for cand in candidates:
                    cur.execute(
                        "SELECT id FROM ai_device WHERE mac_address = %s LIMIT 1",
                        (cand,),
                    )
                    row = cur.fetchone()
                    if row:
                        break
                if row is None:
                    cur.execute(
                        "SELECT id FROM ai_device WHERE id = %s LIMIT 1",
                        (device_id,),
                    )
                    row = cur.fetchone()
                ensured_id = None
                if row:
                    cur.execute(
                        """
                        UPDATE ai_device
                           SET last_connected_at = %s,
                               last_seen = %s
                         WHERE id = %s
                        """,
                        (now, now, row[0]),
                    )
                    ensured_id = row[0]
                    log.info("watcher updated mac=%s", shown)
                else:
                    try:
                        cur.execute(
                            """
                            INSERT INTO ai_device
                              (id, mac_address, device_type, firmware_type, board,
                               sort, last_connected_at, last_seen)
                            VALUES (%s, %s, %s, %s, %s, 0, %s, %s)
                            """,
                            (
                                device_id,
                                store_mac,
                                "W1-A",
                                "xiaozhi",
                                "sensecap_watcher",
                                now,
                                now,
                            ),
                        )
                        ensured_id = device_id
                        log.info("watcher registered mac=%s", shown)
                    except pymysql.err.IntegrityError:
                        # Concurrent insert of the same PK — treat as update.
                        cur.execute(
                            """
                            UPDATE ai_device
                               SET last_connected_at = %s,
                                   last_seen = %s
                             WHERE id = %s
                            """,
                            (now, now, device_id),
                        )
                        ensured_id = device_id
                        log.info("watcher updated mac=%s", shown)
                if ensured_id and registration:
                    _apply_registration_sql(cur, ensured_id, registration)
            return True
        finally:
            conn.close()
    except Exception as e:
        log.error("careconnect_db.ensure_watcher_device mac=%s failed: %s", shown, e)
        return False


def lookup_agent_id(mac_address: str) -> Optional[str]:
    """Return the ai_agent.id bound to this device's MAC, or None.

    Tries the exact MAC first (in case the row was inserted with the same
    format the firmware sends), then a normalized lookup (uppercase, no
    separators) which matches what the dashboard's onboarding flow stores.
    """
    if not mac_address:
        return None
    candidates = _mac_lookup_candidates(mac_address)
    if not candidates:
        return None
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                for cand in candidates:
                    cur.execute(
                        "SELECT agent_id FROM ai_device WHERE mac_address = %s LIMIT 1",
                        (cand,),
                    )
                    row = cur.fetchone()
                    if row and row[0]:
                        return row[0]
                return None
        finally:
            conn.close()
    except Exception as e:
        log.error("careconnect_db.lookup_agent_id mac=%s failed: %s", mac_address, e)
        return None


def _careconnect_api_origin() -> str:
    """Hostname:port for the CareConnect API container.

    Does not assume ``CC_KNOWLEDGE_SEARCH_URL`` contains ``knowledge-search``.
    Prefers ``CC_NOTIFY_URL`` (always set in compose as ``http://api:8080/...``).
    """
    for key in ("CC_NOTIFY_URL", "CC_REVEL_COMMAND_URL", "CC_KNOWLEDGE_SEARCH_URL"):
        raw = (os.environ.get(key) or "").strip()
        if not raw:
            continue
        parsed = urlparse(raw)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return "http://127.0.0.1:8080"


def _session_persona_url(mac_address: str) -> str:
    """Build GET /api/internal/device/{mac}/session-persona.

    Prefer explicit ``CC_SESSION_PERSONA_URL``. Otherwise use the API origin
    from notify/revel/knowledge env (Docker hostname ``api`` port ``8080``)
    plus the stable route. Never string-replace ``knowledge-search``.
    """
    explicit = (os.environ.get("CC_SESSION_PERSONA_URL") or "").strip()
    if explicit:
        template = explicit
    else:
        template = f"{_careconnect_api_origin()}{SESSION_PERSONA_ROUTE}"
    encoded = quote((mac_address or "").strip(), safe=":")
    if "{mac}" in template:
        return template.replace("{mac}", encoded)
    return f"{template.rstrip('/')}/{encoded}/session-persona"


def _session_persona_timeout() -> float:
    try:
        return max(
            0.2,
            min(float(os.environ.get("CC_SESSION_PERSONA_TIMEOUT") or "2.5"), 5.0),
        )
    except (TypeError, ValueError):
        return 2.5


def fetch_session_persona(mac_address: str) -> Optional[dict]:
    """Ask CareConnect to compose the session prompt (device override else client).

    Fail-open: errors return None so SQL lookup can inherit the client snapshot.
    Auth is ``X-Internal-Token`` from the same ``api-internal-token`` secret
    the notify path uses (``CC_INTERNAL_TOKEN_FILE`` in compose).
    """
    token = _token()
    mac = (mac_address or "").strip()
    if not token or not mac:
        return None
    try:
        resp = httpx.get(
            _session_persona_url(mac),
            headers={"X-Internal-Token": token},
            timeout=_session_persona_timeout(),
        )
        if resp.status_code >= 400:
            log.warning(
                "session persona http=%s mac=%s",
                resp.status_code,
                _display_mac(mac),
            )
            return None
        data = resp.json()
        if isinstance(data, dict) and data.get("code") not in (None, 0):
            return None
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict) and data.get("system_prompt"):
            return data
    except Exception as e:
        log.debug(
            "careconnect_db.fetch_session_persona failed (non-fatal) type=%s",
            type(e).__name__,
        )
    return None


def lookup_agent_language(mac_address: str) -> Optional[str]:
    """Return the bound Agent language or lang_code. Never returns secrets."""
    if not mac_address:
        return None
    candidates = _mac_lookup_candidates(mac_address)
    if not candidates:
        return None
    sql = """
        SELECT a.language, a.lang_code
          FROM ai_device d
          JOIN ai_agent a ON a.id = d.agent_id
         WHERE d.mac_address = %s
         LIMIT 1
    """
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                for cand in candidates:
                    cur.execute(sql, (cand,))
                    row = cur.fetchone()
                    if not row:
                        continue
                    language = (row[0] or "").strip() if row[0] else ""
                    lang_code = (row[1] or "").strip() if len(row) > 1 and row[1] else ""
                    return language or lang_code or None
        finally:
            conn.close()
    except Exception:
        return None
    return None


def lookup_agent_persona(mac_address: str) -> Optional[dict]:
    """Return agent persona including optional ``bot_name`` command prefix.

    Prefers CareConnect composition so a device-level personality override
    is applied. Falls back to the bound client's ``system_prompt`` when the
    API is unreachable (inherit client; never a different identity).
    """
    composed = fetch_session_persona(mac_address)
    if composed:
        return composed
    if not mac_address:
        return None
    candidates = _mac_lookup_candidates(mac_address)
    if not candidates:
        return None
    sql_with = """
        SELECT a.id, a.agent_name, a.system_prompt, a.bot_name
          FROM ai_device d
          JOIN ai_agent a ON a.id = d.agent_id
         WHERE d.mac_address = %s
         LIMIT 1
    """
    sql_without = """
        SELECT a.id, a.agent_name, a.system_prompt
          FROM ai_device d
          JOIN ai_agent a ON a.id = d.agent_id
         WHERE d.mac_address = %s
         LIMIT 1
    """
    try:
        conn = _connect()
        try:
            with conn.cursor() as cur:
                for cand in candidates:
                    row = None
                    try:
                        cur.execute(sql_with, (cand,))
                        row = cur.fetchone()
                        if row:
                            agent_id, agent_name, system_prompt, bot_name = row
                            first_name = (
                                (agent_name or "").strip().split()[0] if agent_name else None
                            )
                            return {
                                "agent_id": agent_id,
                                "agent_name": agent_name,
                                "system_prompt": system_prompt,
                                "first_name": first_name,
                                "bot_name": (bot_name or "").strip() or None,
                            }
                    except Exception as col_err:
                        if "bot_name" not in str(col_err):
                            raise
                        cur.execute(sql_without, (cand,))
                        row = cur.fetchone()
                        if row:
                            agent_id, agent_name, system_prompt = row
                            first_name = (
                                (agent_name or "").strip().split()[0] if agent_name else None
                            )
                            return {
                                "agent_id": agent_id,
                                "agent_name": agent_name,
                                "system_prompt": system_prompt,
                                "first_name": first_name,
                                "bot_name": None,
                            }
                return None
        finally:
            conn.close()
    except Exception as e:
        log.error("careconnect_db.lookup_agent_persona mac=%s failed: %s", mac_address, e)
        return None


def insert_chat_turn(
    mac_address: str,
    agent_id: str,
    session_id: str,
    chat_type: int,
    content: str,
) -> None:
    """One row in ``ai_agent_chat_history``, same shape as the bridge writes.
    Truncates content to 1024 chars (DB column limit; bridge does the same).
    """
    if not (mac_address and agent_id and content):
        return None
    content = content[:1024]
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO ai_agent_chat_history
                  (mac_address, agent_id, session_id, chat_type, content,
                   created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, NOW(3), NOW(3))
                """,
                (mac_address, agent_id, session_id, chat_type, content),
            )
            return cur.lastrowid  # so the live WS push can carry the real DB id
    finally:
        conn.close()


def notify_chat_turn(
    agent_id: str,
    session_id: str,
    chat_type: int,
    content: str,
    mac_address: str,
    row_id: int | None = None,
) -> None:
    """Fire-and-forget POST to the careconnect-api internal-notify endpoint
    so dashboard WebSocket subscribers (``web/lib/useLiveChat.ts``) see the
    new turn in near-real-time. Best-effort — failure is logged but never
    raised; the DB row already landed via insert_chat_turn().
    """
    token = _token()
    if not token:
        return
    payload = {
        "agentId": agent_id,
        "sessionId": session_id,
        "chatType": chat_type,
        "content": content,
        "macAddress": mac_address,
        "id": row_id,
    }
    try:
        httpx.post(
            NOTIFY_URL,
            json=payload,
            headers={"X-Internal-Token": token},
            timeout=0.5,
        )
    except Exception as e:
        log.debug("careconnect_db.notify_chat_turn failed (non-fatal): %s", e)


def post_command_trigger(
    agent_id: str,
    utterance: str,
    device_mac: str | None,
    session_id: str | None = None,
    message_id: int | None = None,
    session_connected: bool = True,
    preview_only: bool = False,
    timeout_s: float | None = None,
) -> dict | None:
    """Evaluate deterministic command triggers. No secrets."""
    token = _token()
    if not token or not agent_id or not utterance:
        return None
    payload = {
        "agentId": agent_id,
        "utterance": (utterance or "")[:1024],
        "deviceMac": device_mac,
        "sessionConnected": bool(session_connected),
        "previewOnly": bool(preview_only),
    }
    if session_id:
        payload["sessionId"] = str(session_id)[:80]
    if message_id is not None:
        payload["messageId"] = int(message_id)
    # Conversational Portal answers may take up to 25 seconds, plus a short
    # local processing margin. XiaoZhi cannot know Request Mode until evaluate
    # returns, so the shared wait covers that window. Structured and Bio-Watch
    # calls still finish inside their existing shorter clocks.
    wait_s = 2.0 if preview_only else float(timeout_s if timeout_s is not None else 28.0)
    try:
        resp = httpx.post(
            COMMAND_TRIGGER_URL,
            json=payload,
            headers={"X-Internal-Token": token},
            timeout=wait_s,
        )
        if resp.status_code >= 400:
            log.warning("command trigger http=%s", resp.status_code)
            return None
        data = resp.json()
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict):
            return data
    except Exception as e:
        log.debug("careconnect_db.post_command_trigger failed (non-fatal): %s", e)
    return None


def mark_portal_speech_delivered(
    agent_id: str,
    request_id: str,
    session_id: str | None = None,
) -> None:
    """Record originating-turn speech transmission. Not speaker playback."""
    token = _token()
    if not token or not agent_id or not request_id:
        return
    payload = {"agentId": agent_id, "requestId": str(request_id)[:64]}
    if session_id:
        payload["sessionId"] = str(session_id)[:80]
    try:
        httpx.post(
            PORTAL_SPEECH_DELIVERED_URL,
            json=payload,
            headers={"X-Internal-Token": token},
            timeout=0.5,
        )
    except Exception as e:
        log.debug("careconnect_db.mark_portal_speech_delivered failed (non-fatal): %s", e)


def post_revel_command(
    agent_id: str,
    utterance: str,
    remainder: str,
) -> dict | None:
    """Synchronous POST to CareConnect allowlisted Revel matcher. No secrets."""
    token = _token()
    if not token or not agent_id or not remainder:
        return None
    try:
        resp = httpx.post(
            REVEL_COMMAND_URL,
            json={
                "agentId": agent_id,
                "utterance": (utterance or "")[:1024],
                "remainder": remainder[:1024],
            },
            headers={"X-Internal-Token": token},
            timeout=2.5,
        )
        if resp.status_code >= 400:
            log.warning("revel command http=%s", resp.status_code)
            return None
        data = resp.json()
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict):
            return data
    except Exception as e:
        log.debug("careconnect_db.post_revel_command failed (non-fatal): %s", e)
    return None


def _knowledge_search_url(mac_address: str) -> str:
    template = os.environ.get("CC_KNOWLEDGE_SEARCH_URL") or KNOWLEDGE_SEARCH_URL
    encoded = quote((mac_address or "").strip(), safe=":")
    if "{mac}" in template:
        return template.replace("{mac}", encoded)
    return f"{template.rstrip('/')}/{encoded}/knowledge-search"


def _knowledge_search_timeout() -> float:
    try:
        return max(0.2, min(float(os.environ.get("CC_KNOWLEDGE_SEARCH_TIMEOUT") or "2.0"), 5.0))
    except (TypeError, ValueError):
        return 2.0


def _calendar_url(mac_address: str) -> str:
    explicit = (os.environ.get("CC_CALENDAR_URL") or "").strip()
    template = explicit or f"{_careconnect_api_origin()}{CALENDAR_ROUTE}"
    encoded = quote((mac_address or "").strip(), safe=":")
    if "{mac}" in template:
        return template.replace("{mac}", encoded)
    return f"{template.rstrip('/')}/{encoded}/calendar"


def fetch_device_calendar(mac_address: str) -> Optional[dict]:
    """GET the bound client's calendar brief. Fail-open: errors return None."""
    token = _token()
    mac = (mac_address or "").strip()
    if not token or not mac:
        return None
    try:
        resp = httpx.get(
            _calendar_url(mac),
            headers={"X-Internal-Token": token},
            timeout=4.5,
        )
        if resp.status_code >= 400:
            log.warning(
                "calendar brief http=%s mac=%s",
                resp.status_code,
                _display_mac(mac),
            )
            return None
        data = resp.json()
        if isinstance(data, dict) and data.get("code") not in (None, 0):
            return None
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict):
            data.pop("icalUrl", None)
            data.pop("url", None)
            return data
    except Exception as e:
        log.debug(
            "careconnect_db.fetch_device_calendar failed (non-fatal) type=%s",
            type(e).__name__,
        )
    return None


def _private_knowledge_search_url(mac_address: str) -> str:
    encoded = quote((mac_address or "").strip(), safe=":")
    return f"{_careconnect_api_origin()}/api/internal/device/{encoded}/private-knowledge-search"


def _unwrap_internal(data: dict | None) -> dict | None:
    if isinstance(data, dict) and data.get("code") not in (None, 0):
        return None
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        return data["data"]
    if isinstance(data, dict):
        return data
    return None


def sync_device_profile_import(mac_address: str) -> dict | None:
    """Ask the API to re-check the authorized profile. Fail-open. No content logs."""
    token = _token()
    mac = (mac_address or "").strip()
    if not token or not mac:
        return None
    encoded = quote(mac, safe=":")
    try:
        resp = httpx.post(
            f"{_careconnect_api_origin()}/api/internal/device/{encoded}/profile-import-sync",
            headers={"X-Internal-Token": token},
            timeout=_knowledge_search_timeout(),
        )
        if resp.status_code >= 400:
            log.warning("profile import sync http=%s mac=%s", resp.status_code, _display_mac(mac))
            return None
        return _unwrap_internal(resp.json())
    except Exception as e:
        log.warning("careconnect_db.sync_device_profile_import failed (non-fatal): %s", type(e).__name__)
        return None


def prepare_device_first_encounter(
    mac_address: str,
    utterance: str,
    *,
    trigger_handled: bool = False,
    connection_only: bool = False,
) -> dict | None:
    token = _token()
    mac = (mac_address or "").strip()
    if not token or not mac:
        return None
    encoded = quote(mac, safe=":")
    try:
        resp = httpx.post(
            f"{_careconnect_api_origin()}/api/internal/device/{encoded}/first-encounter-turn",
            json={
                "utterance": (utterance or "")[:1024],
                "triggerHandled": bool(trigger_handled),
                "connectionOnly": bool(connection_only),
            },
            headers={"X-Internal-Token": token},
            timeout=_knowledge_search_timeout(),
        )
        if resp.status_code >= 400:
            log.warning("first encounter http=%s mac=%s", resp.status_code, _display_mac(mac))
            return None
        return _unwrap_internal(resp.json())
    except Exception as e:
        log.warning("careconnect_db.prepare_device_first_encounter failed (non-fatal): %s", type(e).__name__)
        return None


def mark_device_first_encounter_queued(mac_address: str) -> None:
    token = _token()
    mac = (mac_address or "").strip()
    if not token or not mac:
        return
    encoded = quote(mac, safe=":")
    try:
        httpx.post(
            f"{_careconnect_api_origin()}/api/internal/device/{encoded}/first-encounter-queued",
            headers={"X-Internal-Token": token},
            timeout=_knowledge_search_timeout(),
        )
    except Exception as e:
        log.warning("first encounter queued notify failed (non-fatal): %s", type(e).__name__)


def mark_device_first_encounter_delivered(mac_address: str) -> None:
    token = _token()
    mac = (mac_address or "").strip()
    if not token or not mac:
        return
    encoded = quote(mac, safe=":")
    try:
        httpx.post(
            f"{_careconnect_api_origin()}/api/internal/device/{encoded}/first-encounter-delivered",
            headers={"X-Internal-Token": token},
            timeout=_knowledge_search_timeout(),
        )
    except Exception as e:
        log.warning("first encounter delivered notify failed (non-fatal): %s", type(e).__name__)


def search_device_private_knowledge(
    mac_address: str,
    query: str,
    limit: int = 3,
) -> dict | None:
    """POST authorized private-client knowledge search. Fail-open."""
    token = _token()
    q = (query or "").strip()
    mac = (mac_address or "").strip()
    if not token or not mac or not q:
        return None
    try:
        resp = httpx.post(
            _private_knowledge_search_url(mac),
            json={"query": q[:2000], "limit": max(1, min(int(limit or 3), 3))},
            headers={"X-Internal-Token": token},
            timeout=_knowledge_search_timeout(),
        )
        if resp.status_code >= 400:
            log.warning(
                "private knowledge search http=%s mac=%s",
                resp.status_code,
                _display_mac(mac),
            )
            return None
        data = resp.json()
        if isinstance(data, dict) and data.get("code") not in (None, 0):
            return None
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict):
            return data
    except Exception as e:
        log.warning(
            "careconnect_db.search_device_private_knowledge failed (non-fatal): %s",
            type(e).__name__,
        )
    return None


def search_device_knowledge(
    mac_address: str,
    query: str,
    limit: int = 3,
    session_id: str | None = None,
) -> dict | None:
    """POST device-authorized knowledge search. Fail-open: errors return None."""
    token = _token()
    q = (query or "").strip()
    mac = (mac_address or "").strip()
    if not token or not mac or not q:
        return None
    try:
        body: dict = {"query": q[:2000], "limit": max(1, min(int(limit or 3), 50))}
        sid = (session_id or "").strip()
        if sid:
            body["sessionId"] = sid[:50]
        resp = httpx.post(
            _knowledge_search_url(mac),
            json=body,
            headers={"X-Internal-Token": token},
            timeout=_knowledge_search_timeout(),
        )
        if resp.status_code >= 400:
            log.warning(
                "knowledge search http=%s mac=%s",
                resp.status_code,
                _display_mac(mac),
            )
            return None
        data = resp.json()
        if isinstance(data, dict) and data.get("code") not in (None, 0):
            log.warning(
                "knowledge search code=%s mac=%s",
                data.get("code"),
                _display_mac(mac),
            )
            return None
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict):
            return data
    except Exception as e:
        log.warning(
            "careconnect_db.search_device_knowledge failed (non-fatal): %s", e
        )
    return None


def post_knowledge_revel(
    mac_address: str,
    query: str,
    already_executed_tag: str | None = None,
    limit: int = 3,
    session_id: str | None = None,
) -> dict | None:
    """POST device Knowledge Revel decision. Fail-open: errors return None."""
    token = _token()
    q = (query or "").strip()
    mac = (mac_address or "").strip()
    if not token or not mac or not q:
        return None
    template = os.environ.get("CC_KNOWLEDGE_REVEL_URL") or (
        (os.environ.get("CC_KNOWLEDGE_SEARCH_URL") or KNOWLEDGE_SEARCH_URL).replace(
            "knowledge-search", "knowledge-revel"
        )
    )
    encoded = quote(mac, safe=":")
    if "{mac}" in template:
        url = template.replace("{mac}", encoded)
    else:
        url = f"{template.rstrip('/')}/{encoded}/knowledge-revel"
    body: dict = {"query": q[:2000], "limit": max(1, min(int(limit or 3), 50))}
    if already_executed_tag:
        body["alreadyExecutedTag"] = str(already_executed_tag)[:64]
    sid = (session_id or "").strip()
    if sid:
        body["sessionId"] = sid[:50]
    try:
        resp = httpx.post(
            url,
            json=body,
            headers={"X-Internal-Token": token},
            timeout=_knowledge_search_timeout(),
        )
        if resp.status_code >= 400:
            log.warning(
                "knowledge revel http=%s mac=%s",
                resp.status_code,
                _display_mac(mac),
            )
            return None
        data = resp.json()
        if isinstance(data, dict) and data.get("code") not in (None, 0):
            log.warning(
                "knowledge revel code=%s mac=%s",
                data.get("code"),
                _display_mac(mac),
            )
            return None
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if isinstance(data, dict):
            return data
    except Exception as e:
        log.warning(
            "careconnect_db.post_knowledge_revel failed (non-fatal): %s", e
        )
    return None


def report(
    mac_address: str,
    session_id: str,
    chat_type: int,
    content: str,
    audio=None,
    report_time: Optional[int] = None,
) -> None:
    """Drop-in replacement for ``config.manage_api_client.manage_report``.

    Signature mirrors the original so ``core/handle/reportHandle.py:37`` can
    swap the import line and keep working. ``audio`` and ``report_time`` are
    accepted for compatibility but ignored — careconnect's chat-history
    schema doesn't store audio (per careconnect/bridge convention) and
    timestamps are populated by MariaDB ``NOW(3)``.
    """
    agent_id = lookup_agent_id(mac_address)
    if not agent_id:
        log.debug("careconnect_db.report: device %s not bound to any agent", mac_address)
        return
    try:
        rid = insert_chat_turn(mac_address, agent_id, session_id, chat_type, content)
        notify_chat_turn(agent_id, session_id, chat_type, content, mac_address, row_id=rid)
    except Exception as e:
        log.error("careconnect_db.report failed mac=%s agent=%s: %s",
                  mac_address, agent_id, e)
