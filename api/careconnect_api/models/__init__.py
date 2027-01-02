"""SQLAlchemy ORM models — mapped to the existing xiaozhi_esp32_server schema
plus the careconnect-only tables (cc_admin_client_access, future)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


# ---------- Existing XiaoZhi tables (mapped read-mostly) ----------

class SysUser(Base):
    __tablename__ = "sys_user"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str] = mapped_column(String(50))
    password: Mapped[str | None] = mapped_column(String(100))
    super_admin: Mapped[int | None] = mapped_column(SmallInteger, default=0)
    status: Mapped[int | None] = mapped_column(SmallInteger, default=1)
    create_date: Mapped[datetime | None] = mapped_column(DateTime)
    update_date: Mapped[datetime | None] = mapped_column(DateTime)
    creator: Mapped[int | None] = mapped_column(BigInteger)
    updater: Mapped[int | None] = mapped_column(BigInteger)


class AiAgent(Base):
    __tablename__ = "ai_agent"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    agent_code: Mapped[str | None] = mapped_column(String(36))
    agent_name: Mapped[str | None] = mapped_column(String(64))
    bot_name: Mapped[str | None] = mapped_column(String(64))
    profile_json: Mapped[str | None] = mapped_column(Text)
    asr_model_id: Mapped[str | None] = mapped_column(String(32))
    vad_model_id: Mapped[str | None] = mapped_column(String(64))
    llm_model_id: Mapped[str | None] = mapped_column(String(32))
    vllm_model_id: Mapped[str | None] = mapped_column(String(32))
    tts_model_id: Mapped[str | None] = mapped_column(String(32))
    tts_voice_id: Mapped[str | None] = mapped_column(String(32))
    mem_model_id: Mapped[str | None] = mapped_column(String(32))
    intent_model_id: Mapped[str | None] = mapped_column(String(32))
    system_prompt: Mapped[str | None] = mapped_column(Text)
    summary_memory: Mapped[str | None] = mapped_column(Text)
    chat_history_conf: Mapped[int] = mapped_column(SmallInteger, default=0)
    lang_code: Mapped[str | None] = mapped_column(String(10))
    language: Mapped[str | None] = mapped_column(String(10))
    sort: Mapped[int | None] = mapped_column(Integer, default=0)
    creator: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime | None] = mapped_column(DateTime)
    updater: Mapped[int | None] = mapped_column(BigInteger)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Grouping only in v1. NULL = Unassigned. Not an authorization boundary yet.
    organization_id: Mapped[str | None] = mapped_column(String(32), index=True)


class AiDevice(Base):
    __tablename__ = "ai_device"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger)
    mac_address: Mapped[str | None] = mapped_column(String(50))
    last_connected_at: Mapped[datetime | None] = mapped_column(DateTime)
    auto_update: Mapped[int | None] = mapped_column(SmallInteger, default=0)
    board: Mapped[str | None] = mapped_column(String(50))
    device_type: Mapped[str | None] = mapped_column(String(32))
    firmware_type: Mapped[str | None] = mapped_column(String(32))
    alias: Mapped[str | None] = mapped_column(String(64))
    # Companion name suggested at commissioning. Not unique and not auth.
    # Administrator alias, when set, remains the assigned display name.
    requested_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Hardware category from device_registration. NULL = legacy / unknown.
    # Do not backfill from the historical W1-A default. See migration 046.
    device_category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    category_locked: Mapped[int | None] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default="0"
    )
    # Optional external device identifier from the client's own provisioning
    # system. Lets careconnect resolve a device (and its patient) by the
    # client's unique id instead of our MAC/EUI. See migration 011.
    client_device_id: Mapped[str | None] = mapped_column(String(64), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(32))
    # Optional Agent Personality override. NULL inherits the bound client's
    # profile_json.personalityId / composed system_prompt. See migration 029.
    personality_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    app_version: Mapped[str | None] = mapped_column(String(20))
    sort: Mapped[int | None] = mapped_column(Integer, default=0)
    creator: Mapped[int | None] = mapped_column(BigInteger)
    create_date: Mapped[datetime | None] = mapped_column(DateTime)
    updater: Mapped[int | None] = mapped_column(BigInteger)
    update_date: Mapped[datetime | None] = mapped_column(DateTime)
    # Watcher telemetry — populated by the client heartbeat API.
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    battery: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    fw: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rssi: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)


class AiAgentChatHistory(Base):
    __tablename__ = "ai_agent_chat_history"
    __table_args__ = ({"sqlite_autoincrement": True},)

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    mac_address: Mapped[str | None] = mapped_column(String(50))
    agent_id: Mapped[str | None] = mapped_column(String(32))
    session_id: Mapped[str | None] = mapped_column(String(50))
    chat_type: Mapped[int | None] = mapped_column(
        SmallInteger
    )  # 1=client, 2=caregiver/assistant, 3=system_event (e.g. google_calendar)
    content: Mapped[str | None] = mapped_column(String(1024))
    audio_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False), server_default=func.now(), onupdate=func.now()
    )


class AiMedicalAssessment(Base):
    __tablename__ = "ai_medical_assessment"
    __table_args__ = ({"sqlite_autoincrement": True},)

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    agent_id: Mapped[str] = mapped_column(String(32), index=True)
    for_date: Mapped[Date] = mapped_column(Date, index=True)
    risk_level: Mapped[str | None] = mapped_column(String(16), nullable=True)  # low / moderate / elevated / urgent
    status: Mapped[str] = mapped_column(String(16), default="completed", server_default="completed")
    confidence: Mapped[float | None] = mapped_column(Numeric(4, 3))
    concerns_json: Mapped[str | None] = mapped_column(Text)  # JSON array of strings
    recommendations_json: Mapped[str | None] = mapped_column(Text)
    source_msg_count: Mapped[int | None] = mapped_column(Integer)
    llm_model: Mapped[str | None] = mapped_column(String(64))
    generated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    trigger_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    trigger_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    scheduled_due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivery_intent_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class CcAssessmentResult(Base):
    """Generic Nexus Assessment Engine result for non-care profiles.

    Care & Wellness continues to use ``ai_medical_assessment``. Sales (and
    later kiosk/operations) persist JSON payloads here, keyed by profile_id.
    """

    __tablename__ = "cc_assessment_result"
    __table_args__ = (
        Index("idx_cc_assessment_agent", "agent_id"),
        Index("idx_cc_assessment_agent_profile", "agent_id", "profile_id"),
        Index(
            "idx_cc_assessment_agent_profile_generated",
            "agent_id",
            "profile_id",
            "generated_at",
        ),
        Index("idx_cc_assessment_session", "session_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    profile_id: Mapped[str] = mapped_column(String(64), nullable=False)
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    for_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    payload_json: Mapped[str | None] = mapped_column(Text)
    source_msg_count: Mapped[int] = mapped_column(Integer, default=0)
    llm_model: Mapped[str | None] = mapped_column(String(128))
    generated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class CcAssessmentDeliveryJob(Base):
    """Durable outbound CareConnect delivery job. One row per medical assessment.

    Stores the partner JSON snapshot. Never stores API secrets.
    """

    __tablename__ = "cc_assessment_delivery_job"
    __table_args__ = (
        UniqueConstraint("assessment_id", name="uq_cc_delivery_assessment"),
        UniqueConstraint("idempotency_key", name="uq_cc_delivery_idempotency"),
        Index("idx_cc_delivery_agent", "agent_id"),
        Index("idx_cc_delivery_status_retry", "status", "next_retry_at"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    assessment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    public_client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    destination: Mapped[str] = mapped_column(String(32), nullable=False)
    dest_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CcAssessmentDeliveryAttempt(Base):
    """Audit row for one HTTP (or skipped) delivery attempt. No secrets/payloads."""

    __tablename__ = "cc_assessment_delivery_attempt"
    __table_args__ = (
        Index("idx_cc_delivery_attempt_job", "job_id"),
        Index("idx_cc_delivery_attempt_assessment", "assessment_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    job_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    assessment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    success: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    destination: Mapped[str] = mapped_column(String(32), nullable=False)
    dest_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)


class CcBridgingcareCompanionMap(Base):
    """Verified Nexus client → Bridging Care companion/account/client.

    ``agent_id`` is the Nexus *client* ``ai_agent.id`` (32-char hex) — the
    assessment owner (Bill Bob). ``companion_id`` is Bridging Care Betty
    (``Nx-C97S1X9PS``). ``expected_agent_name`` is the client display name
    (Bill Bob), never the companion name. Never store organization id or
    CareConnect public client id as Bridging Care account/client UUIDs.
    """

    __tablename__ = "cc_bridgingcare_companion_map"
    __table_args__ = (
        UniqueConstraint("agent_id", name="uq_bc_map_agent"),
        UniqueConstraint("companion_id", name="uq_bc_map_companion"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    companion_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    expected_agent_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    verified_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcBridgingcareDeliveryJob(Base):
    """Dedicated Bridging Care outbox. Separate from CareConnect 027."""

    __tablename__ = "cc_bridgingcare_delivery_job"
    __table_args__ = (
        UniqueConstraint("assessment_id", name="uq_bc_delivery_assessment"),
        UniqueConstraint("idempotency_key", name="uq_bc_delivery_idempotency"),
        Index("idx_bc_delivery_agent", "agent_id"),
        Index("idx_bc_delivery_status_retry", "status", "next_retry_at"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    assessment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    companion_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    destination: Mapped[str] = mapped_column(String(32), nullable=False, default="bridgingcare")
    dest_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CcBridgingcareDeliveryAttempt(Base):
    """Audit row for one Bridging Care delivery attempt. No secrets/payloads."""

    __tablename__ = "cc_bridgingcare_delivery_attempt"
    __table_args__ = (
        Index("idx_bc_delivery_attempt_job", "job_id"),
        Index("idx_bc_delivery_attempt_assessment", "assessment_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    job_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    assessment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    success: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    destination: Mapped[str] = mapped_column(String(32), nullable=False)
    dest_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)


class CcAgentPersonality(Base):
    """Reusable Agent Personality library.

    Clients store ``personalityId`` on ``ai_agent.profile_json``. Devices may
    store an optional override on ``ai_device.personality_id`` (NULL = inherit).
    Canonical prompt text lives here, not copied into every client or device.
    """

    __tablename__ = "cc_agent_personality"
    __table_args__ = (
        Index("idx_cc_personality_category", "category"),
        Index("idx_cc_personality_active", "is_active"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(String(512))
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    is_system: Mapped[int] = mapped_column(SmallInteger, default=0)
    is_active: Mapped[int] = mapped_column(SmallInteger, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcOrganization(Base):
    """Customer/facility grouping. Clients link via ai_agent.organization_id.

    v1 is grouping only. Future org-scoped admins can use a join table
    ``cc_admin_organization(admin_user_id, organization_id)`` without changing
    this row shape.
    """

    __tablename__ = "cc_organization"
    __table_args__ = (
        Index("idx_cc_org_status", "status"),
        Index("idx_cc_org_name", "name"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    main_contact_name: Mapped[str | None] = mapped_column(String(128))
    main_contact_email: Mapped[str | None] = mapped_column(String(128))
    main_contact_phone: Mapped[str | None] = mapped_column(String(64))
    address_line1: Mapped[str | None] = mapped_column(String(256))
    address_line2: Mapped[str | None] = mapped_column(String(256))
    city: Mapped[str | None] = mapped_column(String(128))
    state: Mapped[str | None] = mapped_column(String(64))
    postal_code: Mapped[str | None] = mapped_column(String(32))
    country: Mapped[str | None] = mapped_column(String(64))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


# ---------- careconnect-only tables ----------

class AdminClientAccess(Base):
    """Per-admin client scoping. Root admin (super_admin=2) ignores this table."""
    __tablename__ = "cc_admin_client_access"

    admin_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    granted_by: Mapped[int] = mapped_column(BigInteger)


class CcVirtualAgentBinding(Base):
    """Link from a care client to an existing virtual-agent client.

    Both ids are ai_agent primary keys. The pair is unique. No device row.
    """

    __tablename__ = "cc_virtual_agent_binding"
    __table_args__ = (
        Index("idx_va_bind_virtual", "virtual_agent_id"),
    )

    client_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("ai_agent.id", ondelete="CASCADE"),
        primary_key=True,
    )
    virtual_agent_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("ai_agent.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class CcVirtualAgentMessage(Base):
    """One stored virtual-agent turn, scoped to the owning Nexus client.

    Separate from Watcher ai_agent_chat_history. Nothing in the Sam route writes here.
    """

    __tablename__ = "cc_virtual_agent_message"
    __table_args__ = (
        Index("idx_va_msg_scope", "client_id", "virtual_agent_id", "session_id", "id"),
        Index("idx_va_msg_virtual", "virtual_agent_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    client_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("ai_agent.id", ondelete="CASCADE"),
        nullable=False,
    )
    virtual_agent_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("ai_agent.id", ondelete="CASCADE"),
        nullable=False,
    )
    session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    question: Mapped[str] = mapped_column(String(2000), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    follow_up: Mapped[str | None] = mapped_column(Text, nullable=True)


class CcSamSession(Base):
    """One Ask Sam dialog owned by a verified portal subject.

    Separate from cc_virtual_agent_message. Library rows have no account,
    device, or Nexus client. nexus_client_id is not taken from the browser.
    """

    __tablename__ = "cc_sam_session"
    __table_args__ = (
        Index("idx_sam_session_agent", "virtual_agent_id", "created_at"),
        Index("idx_sam_session_owner", "owner_subject", "session_id"),
    )

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    virtual_agent_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("ai_agent.id", ondelete="CASCADE"),
        nullable=False,
    )
    owner_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    context_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    account_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    registered_device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nexus_client_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("ai_agent.id", ondelete="SET NULL"),
        nullable=True,
    )
    answer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    helpful: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    feedback_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class CcSamSessionTurn(Base):
    """One completed Ask Sam answer. Failed generations are not inserted."""

    __tablename__ = "cc_sam_session_turn"
    __table_args__ = (
        Index("idx_sam_turn_session", "session_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    session_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("cc_sam_session.session_id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    question: Mapped[str] = mapped_column(String(2000), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    follow_up: Mapped[str | None] = mapped_column(Text, nullable=True)
    follow_up_response: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)


class ClientIntegration(Base):
    """Per-client partner identity (CareConnect, Revel, later V6G / sensors).

    Belongs to ``ai_agent``, not to a Watcher. Disconnect deletes this row only.
    """

    __tablename__ = "cc_client_integration"
    __table_args__ = (
        UniqueConstraint("agent_id", "provider", name="uq_cc_integration_agent_provider"),
        UniqueConstraint("public_id", name="uq_cc_integration_public_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    agent_id: Mapped[str] = mapped_column(String(32), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    public_id: Mapped[str | None] = mapped_column(String(32))
    secret_hash: Mapped[str | None] = mapped_column(String(128))
    secret_enc: Mapped[str | None] = mapped_column(Text)
    secret_hint: Mapped[str | None] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(16), default="connected")
    metadata_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class RevelPlayerMap(Base):
    """Authoritative client → frozen device_key → immutable Revel device ID.

    Writes target ``revel_device_id``. ``device_key`` is UI/display only and
    is frozen when the operator selects a discovered player.
    """

    __tablename__ = "cc_revel_player_map"
    __table_args__ = (
        UniqueConstraint("agent_id", "device_key", name="uq_cc_revel_player_agent_key"),
        UniqueConstraint("agent_id", "revel_device_id", name="uq_cc_revel_player_agent_device"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    agent_id: Mapped[str] = mapped_column(String(32), index=True)
    device_key: Mapped[str] = mapped_column(String(128))
    revel_device_id: Mapped[str] = mapped_column(String(128))
    revel_device_name: Mapped[str | None] = mapped_column(String(128))
    control_table_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    control_row_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class KnowledgeBase(Base):
    """Reusable localized knowledge catalog. Assigned to clients (ai_agent),
    not stored on ai_device. Watchers inherit via the bound agent."""

    __tablename__ = "cc_knowledge_base"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_cc_knowledge_base_slug"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    name: Mapped[str] = mapped_column(String(128))
    slug: Mapped[str] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(String(512))
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    knowledge_type: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class KnowledgeTopic(Base):
    """Topic inside a Knowledge Base. Revel fields are metadata only in Phase 1."""

    __tablename__ = "cc_knowledge_topic"
    __table_args__ = (
        UniqueConstraint("knowledge_base_id", "topic_key", name="uq_cc_knowledge_topic_key"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    knowledge_base_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("cc_knowledge_base.id", ondelete="CASCADE"),
        index=True,
    )
    topic_key: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    revel_tag: Mapped[str | None] = mapped_column(String(128))
    revel_auto_trigger: Mapped[int] = mapped_column(SmallInteger, default=0)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ClientKnowledgeBase(Base):
    """Many-to-many: client (ai_agent.id) ↔ reusable Knowledge Base."""

    __tablename__ = "cc_client_knowledge_base"

    agent_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    knowledge_base_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("cc_knowledge_base.id", ondelete="CASCADE"),
        primary_key=True,
    )
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class KnowledgeSource(Base):
    """File or manual text belonging to a Knowledge Base. Phase 2 stores the
    original only — no embeddings. topic_id is optional metadata; deleting a
    source must not delete topics (ON DELETE SET NULL)."""

    __tablename__ = "cc_knowledge_source"
    __table_args__ = ({"sqlite_autoincrement": True},)

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    knowledge_base_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("cc_knowledge_base.id", ondelete="CASCADE"),
        index=True,
    )
    name: Mapped[str] = mapped_column(String(160))
    source_type: Mapped[str] = mapped_column(String(16))
    original_filename: Mapped[str | None] = mapped_column(String(255))
    storage_path: Mapped[str | None] = mapped_column(String(512))
    description: Mapped[str | None] = mapped_column(String(512))
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(16), default="uploaded")
    mime_type: Mapped[str | None] = mapped_column(String(128))
    file_size: Mapped[int | None] = mapped_column(BigInteger().with_variant(Integer, "sqlite"))
    topic_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("cc_knowledge_topic.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    error_message: Mapped[str | None] = mapped_column(String(512))
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    processing_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    processing_progress: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    extracted_char_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    indexed_chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class KnowledgeChunk(Base):
    """Extracted retrieval chunk. Text stays here; vectors live in Qdrant."""

    __tablename__ = "cc_knowledge_chunk"
    __table_args__ = ({"sqlite_autoincrement": True},)

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    source_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("cc_knowledge_source.id", ondelete="CASCADE"),
        index=True,
    )
    knowledge_base_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("cc_knowledge_base.id", ondelete="CASCADE"),
        index=True,
    )
    topic_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("cc_knowledge_topic.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    slide_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    section_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    content_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcCommandTrigger(Base):
    """Admin-defined voice command trigger. First integration is Revel."""

    __tablename__ = "cc_command_trigger"
    __table_args__ = (
        Index("idx_cc_command_trigger_agent", "agent_id"),
        Index("idx_cc_command_trigger_integration", "integration"),
        Index("idx_cc_command_trigger_enabled", "enabled"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)
    phrases_json: Mapped[str] = mapped_column(Text, nullable=False)
    matching_method: Mapped[str] = mapped_column(String(16), nullable=False)
    integration: Mapped[str] = mapped_column(String(32), nullable=False)
    command_name: Mapped[str] = mapped_column(String(64), nullable=False)
    arguments_json: Mapped[str] = mapped_column(Text, nullable=False)
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    device_mac: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_display: Mapped[str | None] = mapped_column(String(64), nullable=True)
    spoken_response: Mapped[str | None] = mapped_column(String(240), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcCommandApproved(Base):
    """Approved custom template command names. No arbitrary APIs."""

    __tablename__ = "cc_command_approved"
    __table_args__ = (
        UniqueConstraint("integration", "command_name", name="uq_cc_command_approved"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    integration: Mapped[str] = mapped_column(String(32), nullable=False)
    command_name: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class CcCommandTriggerHistory(Base):
    """Trigger execution history. No credentials or conversation text."""

    __tablename__ = "cc_command_trigger_history"
    __table_args__ = (
        Index("idx_cc_command_trigger_history_created", "created_at"),
        Index("idx_cc_command_trigger_history_trigger", "trigger_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    trigger_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=True
    )
    trigger_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    target: Mapped[str | None] = mapped_column(String(64), nullable=True)
    command_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    matching_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    device_mac: Mapped[str | None] = mapped_column(String(32), nullable=True)


class CcTriggerLibrary(Base):
    """Master trigger library. Does not execute independently."""

    __tablename__ = "cc_trigger_library"
    __table_args__ = (
        Index("idx_cc_trigger_library_enabled", "enabled"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    library_type: Mapped[str] = mapped_column(String(32), nullable=False, default="device_interaction")
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcTriggerLibraryItem(Base):
    """One trigger inside a master library. No device credentials or MAC."""

    __tablename__ = "cc_trigger_library_item"
    __table_args__ = (
        Index("idx_cc_trigger_library_item_library", "library_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    library_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)
    phrases_json: Mapped[str] = mapped_column(Text, nullable=False)
    matching_method: Mapped[str] = mapped_column(String(16), nullable=False)
    integration: Mapped[str] = mapped_column(String(32), nullable=False)
    command_name: Mapped[str] = mapped_column(String(64), nullable=False)
    arguments_json: Mapped[str] = mapped_column(Text, nullable=False)
    spoken_response: Mapped[str | None] = mapped_column(String(240), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    actions_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcTriggerLibraryRevision(Base):
    """Immutable library snapshot. No credentials."""

    __tablename__ = "cc_trigger_library_revision"
    __table_args__ = (
        Index("idx_cc_trigger_library_revision", "library_id", "revision"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    library_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class CcAgentTrigger(Base):
    """Copied or agent-specific trigger owned by one agent."""

    __tablename__ = "cc_agent_trigger"
    __table_args__ = (
        Index("idx_cc_agent_trigger_agent", "agent_id"),
        Index("idx_cc_agent_trigger_library", "source_library_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    source_library_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=True
    )
    source_item_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(String(512), nullable=True)
    phrases_json: Mapped[str] = mapped_column(Text, nullable=False)
    matching_method: Mapped[str] = mapped_column(String(16), nullable=False)
    integration: Mapped[str] = mapped_column(String(32), nullable=False)
    command_name: Mapped[str] = mapped_column(String(64), nullable=False)
    arguments_json: Mapped[str] = mapped_column(Text, nullable=False)
    spoken_response: Mapped[str | None] = mapped_column(String(240), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    actions_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcTriggerAssignment(Base):
    """Maintained association from a master library to one agent."""

    __tablename__ = "cc_trigger_assignment"
    __table_args__ = (
        UniqueConstraint("library_id", "agent_id", name="uq_cc_trigger_assignment"),
        Index("idx_cc_trigger_assignment_agent", "agent_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    library_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=False
    )
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    assigned_revision: Mapped[int] = mapped_column(Integer, default=1)
    pending_review: Mapped[int] = mapped_column(SmallInteger, default=0)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcTriggerOverride(Base):
    """Agent override of an assigned library item. Does not change the master."""

    __tablename__ = "cc_trigger_override"
    __table_args__ = (
        UniqueConstraint("assignment_id", "library_item_id", name="uq_cc_trigger_override"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    assignment_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=False
    )
    library_item_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=False
    )
    enabled: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    command_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    arguments_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    phrases_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    spoken_response: Mapped[str | None] = mapped_column(String(240), nullable=True)
    priority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pending_review: Mapped[int] = mapped_column(SmallInteger, default=0)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcTriggerAssignmentHistory(Base):
    """Assignment and library change history. No credentials."""

    __tablename__ = "cc_trigger_assignment_history"
    __table_args__ = (
        Index("idx_cc_trigger_assignment_history_library", "library_id"),
        Index("idx_cc_trigger_assignment_history_agent", "agent_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    library_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), nullable=True
    )
    agent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    detail_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class CcTriggerEvent(Base):
    """One matched trigger event. Idempotency prevents a second run."""

    __tablename__ = "cc_trigger_event"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_cc_trigger_event_key"),
        Index("idx_cc_trigger_event_agent", "agent_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    trigger_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trigger_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    matched_phrase: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class CcTriggerEventAction(Base):
    """Result of one action on a matched trigger event."""

    __tablename__ = "cc_trigger_event_action"
    __table_args__ = (
        UniqueConstraint("event_id", "action_type", "sort_order", name="uq_cc_trigger_event_action"),
        Index("idx_cc_trigger_event_action_event", "event_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    event_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class CcCareNotification(Base):
    """Configured caregiver notification. Delivery is simulated until authorized."""

    __tablename__ = "cc_care_notification"
    __table_args__ = (
        Index("idx_cc_care_notification_agent", "agent_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    event_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    organization_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    message: Mapped[str] = mapped_column(String(240), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    delivery_confirmed: Mapped[int] = mapped_column(SmallInteger, default=0)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class CcBridgingcareEvent(Base):
    """Local record of a Nexus escalation or trigger-report JSON event.

    Payload JSON never stores the BridgingCare API key. Status held means
    the event was built and not posted.
    """

    __tablename__ = "cc_bridgingcare_event"
    __table_args__ = (
        UniqueConstraint("event_key", name="uq_cc_bridgingcare_event_key"),
        Index("idx_cc_bridgingcare_event_agent", "agent_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    event_key: Mapped[str] = mapped_column(String(160), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class CcPortalInformationRequest(Base):
    """Server-side association for one Portal information request.

    Organization, resident, agent, and session ids are stored here. Speech
    routing uses this row. Model or speech-supplied ids are ignored.
    """

    __tablename__ = "cc_portal_information_request"
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_cc_portal_info_request_id"),
        UniqueConstraint("correlation_id", name="uq_cc_portal_info_correlation"),
        Index("idx_cc_portal_info_agent", "agent_id"),
        Index("idx_cc_portal_info_session", "conversation_session_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    organization_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    authorized_resident_id: Mapped[str] = mapped_column(String(32), nullable=False)
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    agent_type: Mapped[str] = mapped_column(String(16), nullable=False)
    conversation_session_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    information_type: Mapped[str] = mapped_column(String(64), nullable=False)
    metric: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sensor_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    account_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    client_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    companion_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    spoken_text: Mapped[str | None] = mapped_column(String(800), nullable=True)
    speech_delivered: Mapped[int] = mapped_column(SmallInteger, default=0)
    response_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class CcAgentPortalAuthorization(Base):
    """Per-Agent live Portal information execution authorization.

    Default is disabled. Binding or copying a Trigger Library never writes
    this row. Live POST requires this flag and the global execute switch.
    """

    __tablename__ = "cc_agent_portal_authorization"
    __table_args__ = (
        UniqueConstraint("agent_id", name="uq_cc_agent_portal_auth_agent"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    authorized_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class CcPortalTestAssociation(Base):
    """Temporary synthetic Portal association. Does not replace a resident map.

    Unique on agent and companion. Staging-only, explicitly authorized, and
    expired rows are rejected. A failed association never falls back to the
    Agent's resident mapping.
    """

    __tablename__ = "cc_portal_test_association"
    __table_args__ = (
        UniqueConstraint("agent_id", name="uq_cc_portal_test_agent"),
        UniqueConstraint("companion_id", name="uq_cc_portal_test_companion"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    agent_id: Mapped[str] = mapped_column(String(32), nullable=False)
    companion_id: Mapped[str] = mapped_column(String(64), nullable=False)
    account_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    designated_device_mac: Mapped[str | None] = mapped_column(String(50), nullable=True)
    authorized: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    staging_only: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class CcPortalExecutionSetting(Base):
    """Administrator setting for global Portal information execution.

    Default is disabled. Missing or invalid rows fail closed. Live POST also
    requires the deployment environment interlock.
    """

    __tablename__ = "cc_portal_execution_setting"
    __table_args__ = (
        UniqueConstraint("setting_key", name="uq_cc_portal_execution_setting_key"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    setting_key: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_by_username: Mapped[str | None] = mapped_column(String(50), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class CcPortalExecutionAudit(Base):
    """Enable and disable audit for global Portal execution. No credentials."""

    __tablename__ = "cc_portal_execution_audit"
    __table_args__ = (
        Index("idx_cc_portal_execution_audit_created", "created_at"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    enabled: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    changed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    changed_by_username: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())


class CcPrivateClientLibrary(Base):
    """One private knowledge library per care client. Default disabled."""

    __tablename__ = "cc_private_client_library"

    client_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    organization_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    enabled: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    compilation_enabled: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcPrivateKnowledgeRecord(Base):
    """Private client knowledge record. Never stored in Master Knowledge Bases."""

    __tablename__ = "cc_private_knowledge_record"
    __table_args__ = (
        UniqueConstraint("knowledge_id", name="uq_cc_private_knowledge_id"),
        UniqueConstraint(
            "client_id", "source_type", "source_ref", name="uq_cc_private_knowledge_source"
        ),
        Index(
            "idx_cc_private_knowledge_client",
            "client_id",
            "status",
            "visibility",
            "review_status",
        ),
        Index("idx_cc_private_knowledge_org", "organization_id", "client_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    knowledge_id: Mapped[str] = mapped_column(String(36), nullable=False)
    client_id: Mapped[str] = mapped_column(String(32), nullable=False)
    organization_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    content: Mapped[str] = mapped_column(String(512), nullable=False)
    source_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")
    visibility: Mapped[str] = mapped_column(String(32), nullable=False, default="staff_only")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    provenance_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class CcAgentPrivateKnowledge(Base):
    """Per Solid device or Virtual Agent authorization. Default disabled."""

    __tablename__ = "cc_agent_private_knowledge"

    agent_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    client_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    enabled: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    authorized_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class CcClientProfileImport(Base):
    """Import and First Encounter state for one Nexus client."""

    __tablename__ = "cc_client_profile_import"
    __table_args__ = (
        Index("idx_cc_profile_import_org", "organization_id", "client_id"),
        Index("idx_cc_profile_import_companion", "companion_id"),
    )

    client_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    organization_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    companion_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    account_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    bridgingcare_client_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    import_status: Mapped[str] = mapped_column(String(32), nullable=False, default="not_imported")
    imported_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_successful_sync_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_authorization_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    authorization_usable: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_error_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    import_lock_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    import_lock_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_encounter_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    first_encounter_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    introduction_queued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    introduction_delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )



