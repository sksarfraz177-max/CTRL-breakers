"""Alembic migration environment for HackFusion 4.0.

Key safety guarantees:
- Reads DATABASE_URL dynamically (Alembic -x / sqlalchemy.url / env DATABASE_URL / backend default).
- Never imports main.py (so migrations never trigger init_db() side effects).
- Disables SQLite foreign keys ONLY around transactional batch migrations, runs
  PRAGMA foreign_key_check before committing, aborts on any violation, and always
  re-enables PRAGMA foreign_keys=ON afterward.
"""
from logging.config import fileConfig
import os
from pathlib import Path
import sys

from alembic import context
from sqlalchemy import create_engine, pool, text

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_env  # noqa: E402

# Load backend/.env only for unset variables (never overrides explicit DATABASE_URL).
load_env()

import database  # noqa: E402
import models  # noqa: F401, E402  -- register all ORM tables on Base.metadata

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = database.Base.metadata


def _resolve_database_url() -> str:
    x_args = context.get_x_argument(as_dictionary=True)
    if x_args.get("db_url"):
        return str(x_args["db_url"]).strip()
    configured = (config.get_main_option("sqlalchemy.url") or "").strip()
    if configured:
        return configured
    env_url = (os.getenv("DATABASE_URL") or "").strip()
    if env_url:
        return env_url
    return database.DATABASE_URL


def run_migrations_offline() -> None:
    url = _resolve_database_url()
    is_sqlite = url.lower().startswith("sqlite")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=is_sqlite,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _resolve_database_url()
    is_sqlite = url.lower().startswith("sqlite")
    engine_kwargs = {"poolclass": pool.NullPool}
    if is_sqlite:
        engine_kwargs["connect_args"] = {"check_same_thread": False}
    connectable = create_engine(url, **engine_kwargs)

    try:
        with connectable.connect() as connection:
            if is_sqlite:
                # SQLite ignores PRAGMA foreign_keys=OFF inside an active transaction.
                # Turn FKs off before batch rebuilds, verify integrity before committing,
                # and always re-enable PRAGMA foreign_keys=ON in the finally block.
                autocommit_conn = connection.execution_options(isolation_level="AUTOCOMMIT")
                autocommit_conn.execute(text("PRAGMA foreign_keys=OFF"))
                try:
                    context.configure(
                        connection=connection,
                        target_metadata=target_metadata,
                        render_as_batch=True,
                        compare_type=True,
                        transactional_ddl=True,
                    )
                    with context.begin_transaction():
                        context.run_migrations()
                        violations = connection.execute(text("PRAGMA foreign_key_check")).fetchall()
                        if violations:
                            raise RuntimeError(f"SQLite foreign_key_check failed: {violations}")
                finally:
                    autocommit_conn.execute(text("PRAGMA foreign_keys=ON"))
            else:
                context.configure(
                    connection=connection,
                    target_metadata=target_metadata,
                    render_as_batch=False,
                    compare_type=True,
                )
                with context.begin_transaction():
                    context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
