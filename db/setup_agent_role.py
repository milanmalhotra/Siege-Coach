"""
Provision the SELECT-only Postgres role used for LLM-generated SQL (issue #24).

Reads the role name and password out of AGENT_DATABASE_URL (single source of
truth -- the script and the runtime can never disagree), connects as the admin
user from DATABASE_URL, and creates the role or updates its password, then
(re)grants read access. Idempotent -- safe to re-run any time, mirroring
schema.sql's design.

Grants SELECT on exactly the tables schema_context.py's RAG chunks expose to
LLM-generated SQL (scripts/embed_schema.py's CHUNKS list) -- not a blanket grant
on the whole schema, so replay_*/live_stats_cache/schema_embeddings stay
unreadable by agent-generated SQL even though the prompt-level guardrail
already keeps the model from querying them. Deliberately no ALTER DEFAULT
PRIVILEGES grant either: a new table should require adding it to
AGENT_READABLE_TABLES and re-running this script, not silently becoming
agent-readable the moment it's created.

Usage: venv/Scripts/python db/setup_agent_role.py
"""
import os
import sys
from urllib.parse import unquote, urlsplit

import psycopg2
from psycopg2 import sql
from dotenv import load_dotenv

load_dotenv()

# Must match the tables scripts/embed_schema.py's CHUNKS list actually documents for the
# historical text-to-SQL path -- update both together.
AGENT_READABLE_TABLES = [
    "operators", "weapons", "operator_weapons", "maps", "ranks", "rank_tiers", "seasons",
    "round_performance",
]


def main():
    agent_url = os.getenv("AGENT_DATABASE_URL")
    if not agent_url:
        sys.exit(
            "AGENT_DATABASE_URL is not set -- add it to .env first, e.g.\n"
            "AGENT_DATABASE_URL=postgresql://siege_agent_ro:<password>@localhost/siege_coach"
        )

    parsed = urlsplit(agent_url)
    role = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    if not role or not password:
        sys.exit("AGENT_DATABASE_URL must include both a username and a password.")

    admin_url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    conn = psycopg2.connect(admin_url)
    # Role/grant DDL shouldn't sit in an open transaction; commit each step.
    conn.autocommit = True
    try:
        cur = conn.cursor()
        cur.execute("SELECT current_database()")
        dbname = cur.fetchone()[0]

        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
        if cur.fetchone():
            cur.execute(
                sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD %s").format(sql.Identifier(role)),
                (password,),
            )
            print(f"Role {role} already exists -- password updated.")
        else:
            cur.execute(
                sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD %s").format(sql.Identifier(role)),
                (password,),
            )
            print(f"Role {role} created.")

        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(dbname), sql.Identifier(role)))
        cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)))

        # GRANT is additive -- explicitly revoke first so re-running this script actually
        # narrows access for a role that previously held the old blanket ALL TABLES grant,
        # rather than just layering a scoped grant on top of one that's still in effect.
        cur.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {}").format(
            sql.Identifier(role)))
        cur.execute(sql.SQL(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE SELECT ON TABLES FROM {}"
        ).format(sql.Identifier(role)))
        cur.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(
            sql.SQL(", ").join(sql.Identifier(t) for t in AGENT_READABLE_TABLES),
            sql.Identifier(role),
        ))
        print(f"Granted CONNECT, USAGE, and SELECT on {len(AGENT_READABLE_TABLES)} table(s) "
              f"({', '.join(AGENT_READABLE_TABLES)}) to {role}.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
