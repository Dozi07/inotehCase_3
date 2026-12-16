from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.execute("""CREATE TABLE events (
        id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT clock_timestamp(),
        actor text NOT NULL, action text NOT NULL, run_id uuid, ordinal integer, note text NOT NULL DEFAULT ''
    )""")
    op.execute("CREATE INDEX event_run ON events(run_id,id)")
    op.execute("""CREATE TABLE schedules (
        system_key text PRIMARY KEY, minutes integer NOT NULL, due timestamptz NOT NULL
    )""")


def downgrade():
    op.drop_table("schedules")
    op.drop_table("events")
