import os
from sqlalchemy import create_engine, text
from dotenv import load_dotenv
from src.service_layer.unit_of_work import resolve_database_url

BASE_MIGRATIONS = [
    # Support optional lunch breaks in work_schedules
    "ALTER TABLE work_schedules ADD COLUMN IF NOT EXISTS has_lunch_break BOOLEAN DEFAULT TRUE;",
    "ALTER TABLE work_schedules ALTER COLUMN expected_lunch_start DROP NOT NULL;",
    "ALTER TABLE work_schedules ALTER COLUMN expected_lunch_end DROP NOT NULL;",

    # Support optional lunch breaks in journey_types
    "ALTER TABLE journey_types ADD COLUMN IF NOT EXISTS has_lunch_break BOOLEAN DEFAULT TRUE;",
    "ALTER TABLE journey_types ALTER COLUMN expected_lunch_start DROP NOT NULL;",
    "ALTER TABLE journey_types ALTER COLUMN expected_lunch_end DROP NOT NULL;",

    # Support optional lunch breaks in daily_pontos
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS has_lunch_break BOOLEAN DEFAULT TRUE;",

    # Support individual anomaly approval
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS arrival_late_approved BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_start_late_approved BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_end_late_approved BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS departure_early_approved BOOLEAN DEFAULT FALSE;",

    # Support individual anomaly excuse
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS arrival_late_excused BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_start_late_excused BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_end_late_excused BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS departure_early_excused BOOLEAN DEFAULT FALSE;",

    # Support individual anomaly review status
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS arrival_late_reviewed BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_start_late_reviewed BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_end_late_reviewed BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS departure_early_reviewed BOOLEAN DEFAULT FALSE;",

    # Support early lunch start anomaly (independent from late lunch start)
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_start_early BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_start_early_approved BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_start_early_excused BOOLEAN DEFAULT FALSE;",
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS lunch_start_early_reviewed BOOLEAN DEFAULT FALSE;",

    # Employee anomaly justification text (reviewed by the manager)
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS justification VARCHAR(1000);",

    # Replace "!" password sentinel with an explicit password_set flag
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS password_set BOOLEAN NOT NULL DEFAULT FALSE;",
    "UPDATE users SET password_set = TRUE WHERE password_hash <> '_unset_password_' AND password_hash <> '!';",
    "UPDATE users SET password_hash = '_unset_password_' WHERE password_hash = '!';",

    # Team ownership model (manager scoping / IDOR hardening). The teams table is
    # created by metadata.create_all on fresh databases; this covers existing ones.
    "CREATE TABLE IF NOT EXISTS teams (id SERIAL PRIMARY KEY, name VARCHAR(100) UNIQUE NOT NULL, secretariat VARCHAR(100));",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS team_id INTEGER REFERENCES teams(id);",
    # Backfill a default team so existing users remain scoped together until
    # administrators reorganise teams through the Teams admin page.
    "INSERT INTO teams (name) SELECT 'Geral' WHERE NOT EXISTS (SELECT 1 FROM teams);",
    "UPDATE users SET team_id = (SELECT id FROM teams WHERE name = 'Geral') WHERE team_id IS NULL;",

    # Optional team lead (workforce expansion, Phase D). Idempotent on Postgres;
    # fresh databases get the column via metadata.create_all.
    "ALTER TABLE teams ADD COLUMN IF NOT EXISTS lead_user_id INTEGER REFERENCES users(id);",

    # Soft deactivation (Phase F): keep the user row so workforce history and FK
    # references survive; deactivated users are hidden from login and active lists.
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;",

    # Tasks as objectives linked to a calendar event (workforce expand): tasks can
    # refer to an event they help deliver. Nullable so existing tasks stay valid.
    "ALTER TABLE team_tasks ADD COLUMN IF NOT EXISTS event_id INTEGER REFERENCES team_events(id);",

    # Kanban board stages: rename the legacy task statuses to the new board stage
    # values (backlog / in_execution). "done" and "cancelled" are unchanged.
    "UPDATE team_tasks SET status = 'backlog' WHERE status = 'todo';",
    "UPDATE team_tasks SET status = 'in_execution' WHERE status = 'in_progress';",

    # Metas (gamified accomplishments): a goal target date and a points reward.
    "ALTER TABLE accomplishments ADD COLUMN IF NOT EXISTS target_date DATE;",
    "ALTER TABLE accomplishments ADD COLUMN IF NOT EXISTS points INTEGER NOT NULL DEFAULT 0;",

    # OKR x Kanban: a task card may be a key result / initiative of an
    # objective (accomplishment). Nullable so existing tasks stay valid.
    "ALTER TABLE team_tasks ADD COLUMN IF NOT EXISTS accomplishment_id INTEGER REFERENCES accomplishments(id) ON DELETE SET NULL;",

    # Future absence/lateness justifications: add a kind (falta/atraso) and allow
    # stage/direction/proposed_time to be null for a full-day absence.
    "ALTER TABLE clock_requests ADD COLUMN IF NOT EXISTS kind VARCHAR(20) NOT NULL DEFAULT 'atraso';",
    "ALTER TABLE clock_requests ALTER COLUMN stage DROP NOT NULL;",
    "ALTER TABLE clock_requests ALTER COLUMN direction DROP NOT NULL;",
    "ALTER TABLE clock_requests ALTER COLUMN proposed_time DROP NOT NULL;",

    # Extra-hours authorization: positive balance is capped by the minutes a
    # manager authorized for each day. The extra_hours_requests table itself is
    # created by metadata.create_all.
    "ALTER TABLE daily_pontos ADD COLUMN IF NOT EXISTS authorized_extra_minutes INTEGER NOT NULL DEFAULT 0;",
]


def run_base_migrations(engine):
    with engine.connect() as conn:
        for sql in BASE_MIGRATIONS:
            try:
                print(f"Executing: {sql}")
                conn.execute(text(sql))
                conn.commit()
                print("Success.")
            except Exception as e:
                print(f"Error executing migration: {e}")
                conn.rollback()


def main():
    load_dotenv()
    print(f"Connecting to database...")
    engine = create_engine(resolve_database_url())
    run_base_migrations(engine)
    print("Migrations completed.")


if __name__ == "__main__":
    main()