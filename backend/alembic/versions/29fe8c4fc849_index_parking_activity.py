"""Index parking activity for current vehicles, recent entries, and payments."""
from alembic import op


revision = "29fe8c4fc849"
down_revision = "1c1898fdbb15"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_parking_sessions_entered_at", "parking_sessions", ["entered_at"])
    op.create_index("ix_parking_sessions_status_entered_at", "parking_sessions", ["status", "entered_at"])
    op.create_index("ix_parking_sessions_paid_at", "parking_sessions", ["paid_at"])


def downgrade() -> None:
    op.drop_index("ix_parking_sessions_paid_at", table_name="parking_sessions")
    op.drop_index("ix_parking_sessions_status_entered_at", table_name="parking_sessions")
    op.drop_index("ix_parking_sessions_entered_at", table_name="parking_sessions")
