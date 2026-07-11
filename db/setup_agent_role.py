"""
Provision the SELECT-only Postgres role used for LLM-generated SQL (issue #24).

Reads the role name and password out of AGENT_DATABASE_URL (single source of
truth -- the script and the runtime can never disagree), connects as the admin
user from DATABASE_URL, and creates the role or updates its password, then
(re)grants read access. Idempotent -- safe to re-run any time, mirroring
schema.sql's design. New tables created later by the admin user are covered
by the ALTER DEFAULT PRIVILEGES grant, so this script only needs re-running
if the role or its password should change.

Usage: venv/Scripts/python db/setup_agent_role.py
"""
import os
import sys
from urllib.parse import unquote, urlsplit

import psycopg2
from psycopg2 import sql
from dotenv import load_dotenv

load_dotenv()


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
        cur.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(
            sql.Identifier(role)))
        cur.execute(sql.SQL(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {}"
        ).format(sql.Identifier(role)))
        print(f"Granted CONNECT, USAGE, and SELECT (current + future tables) to {role}.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
