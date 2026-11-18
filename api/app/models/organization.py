import datetime
import uuid
from typing import Any

from sqlalchemy import JSON, DateTime, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    plan: Mapped[str] = mapped_column(String(50), default="free", nullable=False)
    created_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # sha256(raw_api_key) — the raw key is shown once at first run and never stored.
    sdk_key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # Org-level settings - stores agent display names, UI prefs, etc.
    # Shape: { "agent_names": { "<agent_id>": "<display_name>" } }
    settings: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
