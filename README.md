# CareConnect

Voice companion + caregiver dashboard for older adults, built around the SenseCAP
Watcher (ESP32-S3) and a self-hosted server stack. This repository is the exact
source of the stack running on the production NVIDIA Jetson AGX Orin
(snapshot as deployed 2026-07-27).

Public entry points (via a Cloudflare Tunnel, no inbound ports):

| Host | Backend | Purpose |
|---|---|---|
| `haizel.online`, `www.`, `app.`, `api.` | caddy:443 | Dashboard SPA (`/careconnect/…`), REST API (`/api/*`), client API (`/api/v1/*`), dashboard WebSocket (`/ws/*`) |
| `ota.haizel.online` | xiaozhi-server:8003 | Device OTA / server-config fetch, vision endpoint |
| `ws.haizel.online` | xiaozhi-server:8000 | Device voice WebSocket |

## Repository layout

| Path | What it is | Image |
|---|---|---|
| `api/` | FastAPI backend: auth, RBAC, patients/devices, client API (`X-API-Key`), triage scheduler, WebSocket push, Knowledge Fabric metadata. Tests in `api/tests`. | `careconnect-api` |
| `knowledge-service/` | Retrieval sidecar: extract, chunk, embed (`nomic-embed-text`), Qdrant index/search. | `careconnect-knowledge` |
| `web/` | Next.js 14 dashboard, built as a static export (`basePath /careconnect`) and served by Caddy. | `careconnect-web` |
| `xiaozhi-server/` | Voice server (fork of xiaozhi-esp32-server) with the CareConnect changes: per-patient persona from the DB, chat persistence + dashboard notify, multi-engine TTS, per-device voice, voice-triggered camera + vision, reminders, English-only pipeline, optional authorized Knowledge grounding (`CC_XIAOZHI_KNOWLEDGE_ENABLED`, default off). `data/.config.yaml` is the runtime config. | `careconnect-xiaozhi-server` |
| `mqtt-gateway/` | Container files for the upstream `xiaozhi-mqtt-gateway` (used only for LAN/MQTT transport; remote devices use WebSocket). | `careconnect-mqtt-gateway` |
| `deploy/` | `docker-compose.yml`, `Caddyfile.hazel`, `.env.example`, Dockerfiles for caddy + TTS, Ollama host files (`deploy/jetson/`), Cloudflare tunnel provisioner, secrets bootstrap. | `careconnect-caddy`, `careconnect-piper` |
| `scripts/` | `careconnect_tts_server.py` (TTS HTTP server baked into the TTS image) and `preprovision-watcher.sh` (flash WiFi + OTA URL into a Watcher's NVS). | |

## Runtime architecture

```
Watcher (ESP32-S3)  --wss--> cloudflared --> xiaozhi-server:8000  (voice: VAD, ASR, LLM, TTS)
                    --https-> cloudflared --> xiaozhi-server:8003  (OTA config, vision)
Browser             --https-> cloudflared --> caddy:443 --> /srv/web (dashboard)
                                                       --> api:8080 (REST + WS)
xiaozhi-server --> mariadb (chat history, agents, devices)   --> api (notify chat-turn)
xiaozhi-server --> piper-tts:5500 (Kokoro / Piper / Edge TTS)
xiaozhi-server, api, knowledge-service --> Ollama on the host (:11434): cc-llm (chat), cc-vision (camera), nomic-embed-text
api --> knowledge-service:8090 --> Qdrant (nexus_knowledge)
```

Ollama runs natively on the Jetson (GPU), not in compose. Model variants and the
boot warm-up unit live in `deploy/jetson/`.

## Deploying

See `deploy/README.md` for the full build + first-boot procedure. Short version:

1. Build the six images on the Jetson (arm64, native) and tag them into a local registry.
2. `deploy/scripts/gen-secrets.sh` once, then fill `deploy/.env` from `.env.example`
   (admin passwords, tunnel token, domain).
3. `docker compose up -d` from the deploy directory.
4. Provision each Watcher with `scripts/preprovision-watcher.sh provision --ssid … --password-file …`.

## Notes

- Device identity is the Watcher's MAC. A device can also carry a client-supplied
  `clientDeviceId`, editable in the dashboard, and looked up via
  `GET /api/v1/watcher/by-client-id/{id}/status` (X-API-Key).
- Device "online" state is derived from the last conversation timestamp (the
  firmware does not send heartbeats), window `CC_WATCHER_ONLINE_WINDOW_SECONDS`.
- Wake word on the Watcher is `Jarvis` (firmware WakeNet); the assistant's name is Haizel.

## Nexus Revel discovery (Phase 1)

Nexus can list Revel Digital players with a **read-only**, allowlisted GraphQL
query. Callers cannot supply GraphQL or trigger writes. Later phases will map
strict display intents onto a Data Table row; that code is not in this slice.

Required on the API container:

| Variable | Default | Notes |
|---|---|---|
| `REVEL_API_BASE` | `https://api.reveldigital.com` | HTTPS only |
| `REVEL_GRAPHQL_URL` | `https://api.reveldigital.com/graphql` | HTTPS only |
| `REVEL_API_KEY_FILE` | `/run/secrets/revel-api-key` | Developer API key **file**. Never auto-created. Header: `X-RevelDigital-ApiKey` |
| `REVEL_CONTROL_TABLE_ID` | empty | Loaded for later phases; unused in Phase 1 |
| `REVEL_DEFAULT_DEVICE_ID` | empty | Loaded for later phases; unused in Phase 1 |

Install the key into `cc-secrets` (do not put it in `.env`), then re-run
`deploy/scripts/gen-secrets.sh` so the API `appuser` can read it.

```sh
TOKEN=$(docker run --rm -v careconnect_cc-secrets:/s:ro alpine cat /s/api-internal-token)
docker compose -f deploy/docker-compose.yml exec -T api wget -qO- \
  --header="X-Internal-Token: ${TOKEN}" \
  http://127.0.0.1:8080/api/internal/revel/devices
```

## Nexus Revel observability (Phase 2A)

The client discussion header (Client detail, next to Live) shows a
server-generated Revel badge. Click it for a diagnostic panel. Timeline
`REVEL DISPLAY EVENT` rows are `chatType` 3 system events only — the UI
never invents ENABLED/MANUAL/OFF copy or success results.

```sh
TOKEN=$(docker run --rm -v careconnect_cc-secrets:/s:ro alpine cat /s/api-internal-token)
docker compose exec -T api wget -qO- \
  --header="X-Internal-Token: ${TOKEN}" \
  http://127.0.0.1:8080/api/internal/revel/status/$AGENT_ID
```

## Nexus Revel display state (Phase 2B)

Display writes are still **disabled** until Phase 2C is deliberately enabled
(`REVEL_EXECUTE_ENABLED`, default false). Keyword voice matching still uses
the separate `EXECUTE_ENABLED = False` constant in `revel_config.py`.

Player targeting uses `cc_revel_player_map` (agent → frozen `deviceKey` →
immutable Revel `deviceId`). Names, slugs, tags, and AI text are not write
keys. Callers cannot supply `revelDeviceId`, `screen`, GraphQL, or Revel
commands.

V1 intents: `SHOW_HOME`, `RETURN_HOME`, `SHOW_APPOINTMENT_REMINDER`,
`SHOW_MEDICATION_REMINDER`, `SHOW_CARE_ALERT`, `SHOW_SENSOR_ALERT`.

Read-only Data Table discovery (same `X-Internal-Token`):

```sh
TOKEN=$(docker run --rm -v careconnect_cc-secrets:/s:ro alpine cat /s/api-internal-token)
docker compose exec -T api wget -qO- \
  --header="X-Internal-Token: ${TOKEN}" \
  http://127.0.0.1:8080/api/internal/revel/datatables
```

Apply `api/migrations/020_revel_player_map.sql` (and 021) with
`deploy/scripts/apply-revel-player-map.sh` on existing databases. See Phase 2C.

Apply `api/migrations/022_cc_assessment_result.sql` for the generic Nexus
Assessment Engine table (`cc_assessment_result`). Additive only — it does
not alter `ai_medical_assessment`. Verify with
`api/migrations/022_cc_assessment_result.verify.sql`.

Apply `api/migrations/026_assessment_trigger_metadata.sql` to add nullable
`trigger_type`, `trigger_message_id`, and `scheduled_due_at` on
`ai_medical_assessment`. Existing rows stay intact. Per-client schedule
config lives on `ai_agent.profile_json.assessmentSchedule` (no column).
Care & Wellness defaults to every 24 hours with `onlyIfNewData=true`;
Sales stays manual. Verify with
`api/migrations/026_assessment_trigger_metadata.verify.sql`.

Apply `api/migrations/027_cc_assessment_delivery.sql` for the durable
outbound CareConnect delivery queue (`cc_assessment_delivery_job`) and
attempt audit (`cc_assessment_delivery_attempt`). Additive only — it does
not alter `ai_medical_assessment`, `cc_assessment_result`, chat history,
or CareConnect credential columns. One job per medical assessment. Payload
snapshots are partner JSON; API secrets are never stored on queue rows.
`assessmentDelivery` on `ai_agent.profile_json` gates outbound POST
(CareConnect selected + connected integration + external ingest URL).
Local assessment persist always continues. Verify with
`api/migrations/027_cc_assessment_delivery.verify.sql`.

Apply `api/migrations/028_assessment_delivery_intent.sql` to add nullable
`delivery_intent_json` on `ai_medical_assessment`. A generated Care &
Wellness row snapshots outbound eligibility and the intended CareConnect
`publicClientId` at generation time (no secrets). Existing rows stay NULL
and are never retroactively queued. Local persist does not depend on the
027 queue tables; when 027 is present, the worker reconciles eligible
intent rows that still lack a job (idempotent on unique `assessment_id`).
Send-time still refuses a live `public_id` that does not match the
snapshot. Verify with
`api/migrations/028_assessment_delivery_intent.verify.sql`.

Apply `api/migrations/030_bridgingcare_assessment_delivery.sql` for the
dedicated Bridging Care assessment outbox
(`cc_bridgingcare_delivery_job` / `cc_bridgingcare_delivery_attempt`) and
verified companion map (`cc_bridgingcare_companion_map`). Additive only —
it does not alter the CareConnect 027 queue, assessment schedule, or
`ai_medical_assessment` columns. Only successfully persisted **scheduled**
Care & Wellness rows are eligible, and only if `generated_at` is at or
after the companion map `verified_at` (no historical backfill when 030
or the map is applied). Mapping is operator-verified: Nexus
`ai_agent.id` is the *client* / assessment owner (Bill Bob
`795e977e58784702a3b7e309889fbc61`), not the Bridging Care companion
registration id (`Nx-C97S1X9PS` is Betty). `expected_agent_name` is the
client display name (Bill Bob). Organization id and CareConnect
public client id are never used as Bridging Care account/client UUIDs.
HTTP is off unless `BRIDGINGCARE_EXECUTE_ENABLED=true`. Staging destination
(do not enable in this slice):
`https://llkzju8pfa.execute-api.us-east-2.amazonaws.com/staging/registration/integrations/nexus/assessments`.
Receiver contract (R60C field names: `assessmentId`, `generatedAt`,
`forDate`, `assessment.riskLevel`, confidence 0–1):
`docs/contracts/bridgingcare-ai-companion-assessment-1.0.schema.json`.
Verify with `api/migrations/030_bridgingcare_assessment_delivery.verify.sql`.
Read-only Bridging Care inbound GET (`/api/v1/integrations/bridgingcare/companions/{companionId}/assessment-config`)
is documented in `docs/contracts/bridgingcare-assessment-config-phase2-design.md`
(implementation/ops). Dedicated M2M hash file; execute stays false.

Apply `api/migrations/029_device_personality.sql` to add nullable
`ai_device.personality_id`. NULL inherits the bound client's Agent
Personality. A Watcher may override independently of other devices on the
same client. Stored in MariaDB only — never in `voice_config.json`. The
migration is idempotent (`ADD COLUMN IF NOT EXISTS`). Feature rollback does
not require dropping the column — revert the code; leftover NULLs still
mean inherit. Verify with `api/migrations/029_device_personality.verify.sql`.

Apply `api/migrations/046_device_registration.sql` to add nullable
`ai_device.requested_name`, `ai_device.device_category`, and
`ai_device.category_locked`. Existing rows stay unchanged; a NULL category
displays as Unknown / Legacy Device and is not rewritten from the historical
W1-A default. Verify with `api/migrations/046_device_registration.verify.sql`.
The registration JSON contract is
`docs/contracts/nexus-device-registration-1.0.md`. Do not apply this
migration to live Nexus without a later deploy authorization.

Apply `api/migrations/047_private_client_knowledge.sql` to add private
client knowledge tables. Libraries and Agent authorization default to
disabled. Records stay in MariaDB and are never written into Master
Knowledge Bases. Verify with
`api/migrations/047_private_client_knowledge.verify.sql`. Do not apply this
migration to live Nexus without a later deploy authorization.

XiaoZhi resolves the session prompt via
`GET http://api:8080/api/internal/device/{mac}/session-persona` using
`X-Internal-Token` (same `CC_INTERNAL_TOKEN_FILE` as notify). Prefer an
explicit `CC_SESSION_PERSONA_URL` on the xiaozhi-server service, for example
`http://api:8080/api/internal/device/{mac}/session-persona`. If unset, the
origin is taken from `CC_NOTIFY_URL` (compose already sets
`http://api:8080/...`). Do not derive the route by rewriting
`CC_KNOWLEDGE_SEARCH_URL`.

Apply `api/migrations/023_cc_agent_personality.sql` for the Agent Personality
library (`cc_agent_personality`). Clients store a `personalityId` on
`ai_agent.profile_json`; canonical prompt text lives in the library.
Existing free-text `personaOverride` is kept in profile JSON and shown as
“Legacy custom persona” until an operator picks a library personality. It
is not deleted. Verify with `api/migrations/023_cc_agent_personality.verify.sql`.
Existing deployments that already created the table should also apply
`api/migrations/025_cc_agent_personality_source_text.sql`, which UPDATEs the
nine canonical `is_system=1` rows to Ted’s source templates without touching
custom duplicates or recreating the table. API boot seed upserts the same
system rows. Verify with
`api/migrations/025_cc_agent_personality_source_text.verify.sql`.

Apply `api/migrations/024_cc_organization.sql` for customer/facility grouping
(`cc_organization` plus nullable `ai_agent.organization_id`). Existing
clients stay **Unassigned** until linked. Organization is grouping only in
v1 — it is not an authorization boundary. Future org-scoped admins can add
`cc_admin_organization(admin_user_id, organization_id)` and filter agents by
`organization_id IN (...)` while keeping `cc_admin_client_access`. Verify
with `api/migrations/024_cc_organization.verify.sql`.

## Nexus Revel table binding + write path (Phase 2C)

Live Data Table PUTs stay **off**. Only the API process env
`REVEL_EXECUTE_ENABLED` (default `false`, compose
`${REVEL_EXECUTE_ENABLED:-false}`) can enable them. Frontend, LLM, chat, and
API request bodies cannot flip the flag. A generic `EXECUTE_ENABLED` env var
does not enable Revel writes.

When the flag is false the display path still:

1. Validates the V1 intent
2. Resolves the stored player map (`unmapped_player` if none was operator-selected)
3. Loads `REVEL_CONTROL_TABLE_ID` and the live table schema/rows
4. Binds columns to exact live `column.key` values (labels are never keys)
5. Selects the unique row where `data[device_key] == cc_revel_player_map.device_key`
6. Builds `PUT /datatables/{tableId}/rows/{rowId}` `{ "data": { ...allowlisted keys } }`
7. Records `result=skipped`, `reason=revel_write_disabled`
   (timeline label: `Revel execution disabled`)
8. Does **not** issue the PUT, GraphQL mutation, or `sendDeviceCommand`

REST write (documented Swagger, used only when the flag is true):

```
PUT https://api.reveldigital.com/datatables/{tableId}/rows/{rowId}
Header: X-RevelDigital-ApiKey
Body:   { "data": { "<live-column-key>": <value>, ... } }
```

Row targeting errors (no write in either case):

- zero matching rows → `control_row_not_found`
- two or more matching rows → `ambiguous_control_row`

### Safe migration (existing MariaDB, no drop/recreate)

```sh
# from the repo root, against the running compose MariaDB
chmod +x deploy/scripts/apply-revel-player-map.sh
./deploy/scripts/apply-revel-player-map.sh
```

Equivalent one-liners (database `xiaozhi_esp32_server`, additive only):

```sh
docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/020_revel_player_map.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/021_revel_player_control_row.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/020_021_revel_player_map.verify.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/022_cc_assessment_result.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/022_cc_assessment_result.verify.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/023_cc_agent_personality.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/023_cc_agent_personality.verify.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/026_assessment_trigger_metadata.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/026_assessment_trigger_metadata.verify.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/024_cc_organization.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/024_cc_organization.verify.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/027_cc_assessment_delivery.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/027_cc_assessment_delivery.verify.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/028_assessment_delivery_intent.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/028_assessment_delivery_intent.verify.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/029_device_personality.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/029_device_personality.verify.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/030_bridgingcare_assessment_delivery.sql

docker compose -f deploy/docker-compose.yml exec -T mariadb sh -c \
  'mariadb -u root -p"$(cat /run/secrets/mariadb-root)" "$MARIADB_DATABASE"' \
  < api/migrations/030_bridgingcare_assessment_delivery.verify.sql
```

### Operator-selected test player (do not auto-bind)

List discovered players, then persist **one** immutable id the operator chose.
Do not pick the first device, a name, a slug, or a tag.

```sh
TOKEN=$(docker run --rm -v careconnect_cc-secrets:/s:ro alpine cat /s/api-internal-token)
docker compose -f deploy/docker-compose.yml exec -T api wget -qO- \
  --header="X-Internal-Token: ${TOKEN}" \
  http://127.0.0.1:8080/api/internal/revel/devices

# After the operator copies one `id` from that list:
# PUT /api/agent/{agentId}/integrations/revel
# { "deviceId": "<immutable Revel id>", "deviceName": "<discovered name>" }
```

### Control table discovery (read-only)

Set `REVEL_CONTROL_TABLE_ID` on the API container, then:

```sh
./deploy/scripts/revel-control-inspect.sh
# or:
docker compose -f deploy/docker-compose.yml exec -T api wget -qO- \
  --header="X-Internal-Token: ${TOKEN}" \
  http://127.0.0.1:8080/api/internal/revel/control
```

### Skip-path display request (first live test later)

Keep `REVEL_EXECUTE_ENABLED=false`. This validates mapping and records SKIPPED:

```sh
TOKEN=$(docker run --rm -v careconnect_cc-secrets:/s:ro alpine cat /s/api-internal-token)
docker compose -f deploy/docker-compose.yml exec -T api wget -qO- \
  --header="X-Internal-Token: ${TOKEN}" \
  --header="Content-Type: application/json" \
  --post-data='{"agentId":"<AGENT_ID>","intent":"SHOW_HOME","source":"internal"}' \
  http://127.0.0.1:8080/api/internal/revel/display
```

Eventual first live PUT (do **not** run until an operator sets the env and
recreates the API container):

```sh
# deploy/.env  →  REVEL_EXECUTE_ENABLED=true
# docker compose -f deploy/docker-compose.yml up -d --force-recreate api
# then the same POST as above
# immediately set REVEL_EXECUTE_ENABLED=false and recreate api again
```

Timeline copy when skipped:

```
REVEL DISPLAY EVENT
Intent: …
Screen: …
Player: …
Result: SKIPPED
Reason: Revel execution disabled
```

`SENT` is recorded only after the backend confirms a 2xx Revel PUT.

## Activate one real Revel player (after Developer API auth works)

Keep production defaults until this checklist is done:

- `REVEL_EXECUTE_ENABLED=false`
- `REVEL_CONTROL_TABLE_ID=` (empty)
- `REVEL_DEFAULT_DEVICE_ID=` (empty)

Then, on Nexus, with a working Developer API key in `cc-secrets/revel-api-key`:

1. Apply `020` + `021` if not already applied (`./deploy/scripts/apply-revel-player-map.sh`).
2. `GET /api/internal/revel/devices` and copy **one** operator-selected immutable `id`. Do not pick the first device or a name.
3. `PUT /api/agent/{agentId}/integrations/revel` with that `deviceId` and discovered `deviceName`.
4. `GET /api/internal/revel/datatables`, choose the control table, set `REVEL_CONTROL_TABLE_ID` on the API container, recreate **api** only.
5. `GET /api/internal/revel/control` and confirm live `column.key` values plus exactly one row whose `device_key` matches the stored mapping.
6. Dry-run with `REVEL_EXECUTE_ENABLED` still false:

```sh
POST /api/internal/revel/display/test
{"agentId":"<AGENT_ID>","title":"Betty Room","message":"Welcome home."}
```

Expect `result=skipped`, `reason=revel_write_disabled`, and zero PUTs.

7. Flip `REVEL_EXECUTE_ENABLED=true`, recreate **api**, send the same test POST once, confirm `result=sent`.
8. Set `REVEL_EXECUTE_ENABLED=false` immediately and recreate **api**.

Do not enable refresh, reboot, or `sendDeviceCommand`. Calendar and sensor hooks (`request_appointment_reminder`, `request_sensor_alert`) stay unwired until a later phase.
