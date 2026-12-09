from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BIGINT, DateTime, ForeignKey, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, now


class Upload(Base):
    __tablename__ = "uploads"
    __table_args__ = (
        UniqueConstraint("dataset_key", "sha256", name="uq_dataset_sha"),
        Index("ix_upload_latest", "dataset_key", "imported_at", "upload_id"),
    )
    upload_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    dataset_key: Mapped[str]
    filename: Mapped[str]
    sha256: Mapped[str]
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    byte_size: Mapped[int]
    row_count: Mapped[int]
    headers: Mapped[list] = mapped_column(JSONB)
    profile_version: Mapped[str]
    diagnostics: Mapped[dict] = mapped_column(JSONB)


class ImportRow(Base):
    __tablename__ = "import_rows"
    upload_id: Mapped[UUID] = mapped_column(ForeignKey("uploads.upload_id"), primary_key=True)
    record_number: Mapped[int] = mapped_column(primary_key=True)
    row_number: Mapped[int]
    sheet: Mapped[str | None]
    values: Mapped[dict] = mapped_column(JSONB)


class CheckRun(Base):
    __tablename__ = "check_runs"
    __table_args__ = (Index("ix_run_queue", "status", "created_at"),)
    run_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    scope: Mapped[str]
    system_key: Mapped[str | None]
    status: Mapped[str] = mapped_column(default="queued")
    rules_version: Mapped[str]
    expected: Mapped[list] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    failure: Mapped[str | None]


class RunFile(Base):
    __tablename__ = "run_files"
    run_id: Mapped[UUID] = mapped_column(ForeignKey("check_runs.run_id"), primary_key=True)
    upload_id: Mapped[UUID] = mapped_column(ForeignKey("uploads.upload_id"), primary_key=True)
    ordinal: Mapped[int]


class Step(Base):
    __tablename__ = "check_steps"
    run_id: Mapped[UUID] = mapped_column(ForeignKey("check_runs.run_id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    status: Mapped[str] = mapped_column(default="queued")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    details: Mapped[dict] = mapped_column(JSONB, default=dict)


class Issue(Base):
    __tablename__ = "issues"
    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("check_runs.run_id"), index=True)
    upload_id: Mapped[UUID | None] = mapped_column(ForeignKey("uploads.upload_id"))
    dataset_key: Mapped[str]
    row_number: Mapped[int | None]
    record_number: Mapped[int | None]
    sheet: Mapped[str | None]
    fields: Mapped[list] = mapped_column(JSONB)
    level: Mapped[str]
    rule_id: Mapped[str]
    reason: Mapped[str]
