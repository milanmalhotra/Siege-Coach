"""
One-time backfill: repairs replay_engagements rows whose outcome was mislabeled by the
pre-fix derive_engagements() (siege_coach_backend/data/replay_ingest.py). That version collapsed two distinct
cases into "shooter_won_after_return_fire": the shooter firing first and taking a return shot,
and the victim firing first (getting the drop) but still losing the trade. Only the second case
was wrong -- it should be "shooter_won_despite_taking_first_shot". first_shooter/player_a/
player_b are already correct in every existing row, so this is a pure data fix: no re-ingestion
of replay files needed.

Run once, after the derive_engagements() fix ships:
    venv/Scripts/python db/backfill_engagement_outcomes.py
"""

from load import get_conn


def backfill_engagement_outcomes(cur):
    cur.execute(
        """
        UPDATE replay_engagements
        SET outcome = 'shooter_won_despite_taking_first_shot'
        WHERE outcome = 'shooter_won_after_return_fire' AND first_shooter = player_b
        """
    )
    return cur.rowcount


def main():
    conn = get_conn()
    conn.autocommit = False
    cur = conn.cursor()
    try:
        total = backfill_engagement_outcomes(cur)
        conn.commit()
        print(f"Backfilled {total} rows.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
