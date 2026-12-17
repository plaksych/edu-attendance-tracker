"""Keep the original recording timestamp for manual measurements."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "recognition_uploads", sa.Column("recorded_at", sa.DateTime(timezone=True))
    )


def downgrade():
    op.drop_column("recognition_uploads", "recorded_at")
