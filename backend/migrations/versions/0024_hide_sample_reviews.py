"""take the sample reviews off the public site

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-28 12:00:00.000000

Migration 0009 published placeholder reviews nobody wrote. They stay in the admin list (hidden), and real reviews are
not touched. The downgrade does not publish them again.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HIDE_SAMPLES = "UPDATE testimonials SET status = 'hidden' WHERE source = 'sample' AND status = 'approved'"


def upgrade() -> None:
    op.execute(HIDE_SAMPLES)


def downgrade() -> None:
    pass
