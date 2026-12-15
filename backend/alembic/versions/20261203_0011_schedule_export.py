"""Store dated and four-week lessons and retain parallel slots from exports."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("schedule", sa.Column("on_date", sa.Date()))
    op.add_column("schedule", sa.Column("week_phase", sa.SmallInteger()))
    op.add_column("schedule", sa.Column("source_key", sa.String(64)))
    op.create_index("ix_schedule_on_date", "schedule", ["on_date"])
    op.create_check_constraint(
        "ck_schedule_week_phase",
        "schedule",
        "week_phase IS NULL OR (week_phase BETWEEN 1 AND 4 AND on_date IS NULL)",
    )
    op.create_unique_constraint("uq_schedule_source_key", "schedule", ["source_key"])
    op.drop_constraint("uq_schedule_group_slot", "schedule", type_="unique")
    op.create_index(
        "uq_schedule_group_slot",
        "schedule",
        ["group_id", "weekday", "starts_at", "week_type"],
        unique=True,
        postgresql_where=sa.text(
            "source_key IS NULL AND on_date IS NULL AND week_phase IS NULL"
        ),
    )
    op.create_table(
        "unscheduled_lessons",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("group", sa.String(50), nullable=False),
        sa.Column("discipline", sa.String(300), nullable=False),
        sa.Column("teacher", sa.String(200)),
        sa.Column("classroom", sa.String(50)),
        sa.Column("lesson_type", sa.String(20)),
        sa.Column("starts_at", sa.Time()),
        sa.Column("on_date", sa.Date()),
        sa.Column("weekday", sa.SmallInteger()),
        sa.Column("week_label", sa.String(60)),
        sa.Column("source_row", sa.Integer(), nullable=False),
        sa.Column("source_key", sa.String(64), nullable=False, unique=True),
    )


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM schedule WHERE on_date IS NOT NULL "
            "OR week_phase IS NOT NULL OR source_key IS NOT NULL) "
            "OR EXISTS (SELECT 1 FROM unscheduled_lessons)"
        )
    ):
        raise RuntimeError(
            "Import-specific schedule entries require a reviewed backup restoration"
        )
    op.drop_table("unscheduled_lessons")
    op.drop_index("uq_schedule_group_slot", table_name="schedule")
    op.create_unique_constraint(
        "uq_schedule_group_slot",
        "schedule",
        ["group_id", "weekday", "starts_at", "week_type"],
    )
    op.drop_constraint("uq_schedule_source_key", "schedule", type_="unique")
    op.drop_constraint("ck_schedule_week_phase", "schedule", type_="check")
    op.drop_index("ix_schedule_on_date", table_name="schedule")
    for column in ("source_key", "week_phase", "on_date"):
        op.drop_column("schedule", column)
