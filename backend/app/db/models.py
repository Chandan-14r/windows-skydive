"""Standalone SQLite ORM models for VERITAS Skydive (zero auth/OTP tables)."""

from datetime import datetime, timezone
import uuid
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class SkydiveSession(Base):
    __tablename__ = "skydive_sessions"
    __table_args__ = (
        Index("ix_skydive_sessions_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="act")
    execution_target: Mapped[str] = mapped_column(String(16), nullable=False, default="desktop")
    model_used: Mapped[str] = mapped_column(String(64), nullable=False, default="gemini-3.5-flash-lite")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    screen_width: Mapped[int] = mapped_column(Integer, nullable=False, default=1920)
    screen_height: Mapped[int] = mapped_column(Integer, nullable=False, default=1080)
    verify_against_vault: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notify_whatsapp: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    step_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    merkle_root: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    receipt_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    final_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    error_message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    steps: Mapped[list["SkydiveStep"]] = relationship(
        "SkydiveStep", back_populates="session", cascade="all, delete-orphan"
    )


class SkydiveStep(Base):
    __tablename__ = "skydive_steps"
    __table_args__ = (
        Index("ix_skydive_steps_session_idx", "session_id", "step_index"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("skydive_sessions.id", ondelete="CASCADE"), nullable=False
    )
    step_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    phase: Mapped[str] = mapped_column(String(24), nullable=False, default="act")
    action_name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    norm_x: Mapped[int | None] = mapped_column(Integer, nullable=True)
    norm_y: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actual_x: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actual_y: Mapped[int | None] = mapped_column(Integer, nullable=True)
    args_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    intent: Mapped[str] = mapped_column(Text, nullable=False, default="")
    thought_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    safety_decision_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    safety_status: Mapped[str] = mapped_column(String(24), nullable=False, default="allowed")
    grounding_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    frame_sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    frame_url: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    session: Mapped["SkydiveSession"] = relationship("SkydiveSession", back_populates="steps")
