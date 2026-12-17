"""Normalize room names, store additional rooms and freeze inference profiles."""

from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("classrooms", "recognition_jobs"):
        op.add_column(
            table,
            sa.Column(
                "lecture_hall", sa.Boolean(), nullable=False, server_default=sa.false()
            ),
        )
    op.add_column("camera_captures", sa.Column("lecture_confidence", sa.Float()))
    op.add_column("camera_captures", sa.Column("room_snapshot", sa.Integer()))
    op.add_column("camera_captures", sa.Column("room_mode_snapshot", sa.String(30)))
    op.add_column(
        "recognition_uploads",
        sa.Column(
            "recorded_classroom_id",
            sa.Integer(),
            sa.ForeignKey("classrooms.id", ondelete="RESTRICT"),
        ),
    )
    op.create_table(
        "schedule_extra_rooms",
        sa.Column(
            "schedule_id",
            sa.Integer(),
            sa.ForeignKey("schedule.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "classroom_id",
            sa.Integer(),
            sa.ForeignKey("classrooms.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
    )
    # Keep schedule/session IDs intact. Never let a cascading FK delete a lesson or camera.
    op.execute("""DO $$
    DECLARE
        old_room record;
        part text;
        normalized text;
        target_id integer;
        room_ids integer[];
    BEGIN
        FOR old_room IN SELECT * FROM classrooms
          WHERE number ~ '[,;]' OR number='217205' OR number ~ '^([1-4]-|0?9-+)[0-9]{3}$'
             OR number ~ '^[1-46]-[0-9]{2}$' OR number IN ('221а','221А') OR trim(number) ~ '^[Лл][[:space:]]*[-‐‑‒–—−]?[[:space:]]*[0-9]+$'
          ORDER BY (number ~ '[,;]' OR number='217205'), id
        LOOP
            room_ids := ARRAY[]::integer[];
            FOREACH part IN ARRAY regexp_split_to_array(regexp_replace(old_room.number,'^217205$','217,205'), '[,;]+') LOOP
                normalized := btrim(part);
                IF normalized = '' THEN CONTINUE; END IF;
                IF normalized ~ '^[1-46]-[0-9]{2}$' THEN normalized := '1' || right(normalized,2);
                ELSIF normalized ~ '^[1-4]-[0-9]{3}$' THEN normalized := right(normalized,3);
                ELSIF normalized ~ '^0?9-+[0-9]{3}$' THEN normalized := '9-' || right(normalized,3);
                ELSIF normalized IN ('221а','221А') THEN normalized := '221';
                END IF;
                IF normalized ~ '^[Лл][[:space:]]*[-‐‑‒–—−]?[[:space:]]*[0-9]+$' THEN
                    normalized := 'Л' || substring(normalized FROM '[0-9]+$');
                END IF;
                SELECT id INTO target_id FROM classrooms WHERE number=normalized;
                IF target_id IS NULL THEN
                    IF old_room.number !~ '[,;]' AND old_room.number <> '217205' THEN
                        UPDATE classrooms SET number=normalized WHERE id=old_room.id;
                        target_id := old_room.id;
                    ELSE
                        INSERT INTO classrooms(number,aggregation_mode) VALUES (normalized,'single') RETURNING id INTO target_id;
                    END IF;
                END IF;
                IF NOT target_id=ANY(room_ids) THEN room_ids:=array_append(room_ids,target_id); END IF;
            END LOOP;
            IF cardinality(room_ids)=0 THEN RAISE EXCEPTION 'No valid room for %', old_room.id; END IF;
            IF room_ids[1]=old_room.id THEN CONTINUE; END IF;
            IF EXISTS (SELECT FROM classroom_cameras WHERE classroom_id=old_room.id)
            THEN
                IF cardinality(room_ids)>1 OR EXISTS(SELECT FROM classroom_cameras WHERE classroom_id=room_ids[1]) THEN
                    RAISE EXCEPTION 'Ambiguous camera assignment for %', old_room.id;
                END IF;
                UPDATE classroom_cameras SET classroom_id=room_ids[1] WHERE classroom_id=old_room.id;
            END IF;
            IF old_room.capacity IS NOT NULL OR old_room.aggregation_mode <> 'single' THEN
                RAISE EXCEPTION 'Resolve configured classroom % before merging', old_room.id;
            END IF;
            INSERT INTO schedule_extra_rooms(schedule_id,classroom_id)
                SELECT s.id, other_id FROM schedule s CROSS JOIN unnest(room_ids[2:]) AS other_id
                WHERE s.classroom_id=old_room.id;
            UPDATE schedule SET classroom_id=room_ids[1] WHERE classroom_id=old_room.id;
            IF EXISTS(SELECT FROM schedule WHERE classroom_id=old_room.id) THEN RAISE EXCEPTION 'Room still used'; END IF;
            DELETE FROM classrooms WHERE id=old_room.id;
        END LOOP;
    END $$""")
    op.execute("""UPDATE classrooms SET lecture_hall=true
        WHERE trim(number) IN ('219','424','255','458') OR number ~ '^Л[0-9]+$'""")
    op.execute("""UPDATE camera_captures SET room_snapshot=c.id, room_mode_snapshot=c.aggregation_mode::text,
        lecture_confidence=CASE WHEN c.lecture_hall THEN 0.18 END
        FROM classroom_cameras cc JOIN classrooms c ON c.id=cc.classroom_id
        WHERE camera_captures.camera_id=cc.camera_id AND camera_captures.status='pending'""")


def downgrade():
    op.execute("""DO $$ BEGIN
        IF EXISTS(SELECT FROM schedule_extra_rooms) THEN
            RAISE EXCEPTION 'Restore pre-upgrade backup to retain composite schedules';
        END IF;
    END $$""")
    op.drop_table("schedule_extra_rooms")
    op.drop_column("recognition_uploads", "recorded_classroom_id")
    for name in ("room_snapshot", "room_mode_snapshot", "lecture_confidence"):
        op.drop_column("camera_captures", name)
    op.drop_column("recognition_jobs", "lecture_hall")
    op.drop_column("classrooms", "lecture_hall")
