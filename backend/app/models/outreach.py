"""How a workspace writes its outreach: its style (instructions, signature, sample emails and the examples learned
from the customer's own edits) and its templates. Used by services/pitch.py for every draft."""

import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType, Timestamps, UUIDPk

MAX_SAMPLES = 3  # emails the customer pasted
MAX_EXAMPLES = 5  # emails the customer edited before sending, newest first

TEMPLATE_FIXED, TEMPLATE_GUIDED = "fixed", "guided"
TEMPLATE_MODES = (TEMPLATE_FIXED, TEMPLATE_GUIDED)


class WritingStyle(UUIDPk, Timestamps, Base):
    __tablename__ = "writing_styles"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), unique=True)
    instructions: Mapped[str] = mapped_column(Text, default="", server_default="")
    signature: Mapped[str] = mapped_column(Text, default="", server_default="")
    # [{"subject": str, "body": str}]
    samples: Mapped[list] = mapped_column(JSONType, default=list)
    # [{"subject": str, "body": str, "business": str, "at": iso}] - learned from edits, newest first
    examples: Mapped[list] = mapped_column(JSONType, default=list)
    tone: Mapped[str] = mapped_column(String(32), default="professional", server_default="professional")
    length: Mapped[str] = mapped_column(String(16), default="short", server_default="short")
    default_template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("outreach_templates.id", ondelete="SET NULL")
    )


class OutreachTemplate(UUIDPk, Timestamps, Base):
    __tablename__ = "outreach_templates"

    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    # fixed: only the {{variables}} are filled in, no AI; guided: the AI keeps its structure and writes the rest.
    mode: Mapped[str] = mapped_column(String(16), default=TEMPLATE_GUIDED)
    subject: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
