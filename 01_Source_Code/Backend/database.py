import os

from sqlalchemy import MetaData, create_engine, event, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from config import BACKEND_DIR, db_pool_settings, is_production

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def build_engine_kwargs(url: str) -> dict:
    """Build SQLAlchemy engine kwargs cleanly for SQLite vs PostgreSQL/non-SQLite."""
    if url.lower().startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    pool_cfg = db_pool_settings()
    return {
        "pool_pre_ping": True,
        "pool_size": pool_cfg["pool_size"],
        "max_overflow": pool_cfg["max_overflow"],
        "pool_recycle": pool_cfg["pool_recycle"],
    }


DATABASE_URL = os.getenv("DATABASE_URL") or f"sqlite:///{(BACKEND_DIR / 'hackfusion.db').as_posix()}"

_is_sqlite = DATABASE_URL.lower().startswith("sqlite")
_engine_kwargs = build_engine_kwargs(DATABASE_URL)
engine = create_engine(DATABASE_URL, **_engine_kwargs)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base(metadata=MetaData(naming_convention=NAMING_CONVENTION))


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


if _is_sqlite:
    event.listen(engine, "connect", _enable_sqlite_foreign_keys)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _expected_alembic_heads() -> set[str]:
    """Return Alembic head revision(s) purely from migrations/versions without running Alembic."""
    from alembic.script import ScriptDirectory

    script_dir = ScriptDirectory(str(BACKEND_DIR / "migrations"))
    return set(script_dir.get_heads())


def verify_production_schema(target_engine=None) -> None:
    """Strictly read-only schema check for production startup.

    Never runs create_all(), ALTER TABLE, Alembic stamp, or Alembic upgrade.
    Raises RuntimeError with actionable remediation when the database is unmigrated,
    outdated, or missing required tables/columns.
    """
    import models  # noqa: F401  -- ensure all ORM tables are registered on Base.metadata

    eng = target_engine if target_engine is not None else engine
    insp = inspect(eng)
    existing_tables = set(insp.get_table_names())
    problems: list[str] = []

    expected_heads = _expected_alembic_heads()
    if "alembic_version" not in existing_tables:
        problems.append("missing table 'alembic_version' (database is not stamped/migrated with Alembic)")
    else:
        with eng.connect() as conn:
            current_revs = {
                row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
            }
        if not current_revs:
            problems.append("table 'alembic_version' is empty (no revision recorded)")
        elif current_revs != expected_heads:
            problems.append(
                f"outdated/mismatched Alembic revision {sorted(current_revs)} "
                f"(expected head: {sorted(expected_heads)})"
            )

    required_tables = {t.name for t in Base.metadata.sorted_tables}
    missing_tables = sorted(required_tables - existing_tables)
    if missing_tables:
        problems.append(f"missing required tables: {missing_tables}")

    missing_columns: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        have_cols = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name not in have_cols:
                missing_columns.append(f"{table.name}.{col.name}")
    if missing_columns:
        problems.append(f"missing required columns: {sorted(missing_columns)}")

    if problems:
        details = "; ".join(problems)
        raise RuntimeError(
            f"Production database schema check failed: {details}. "
            "Automatic schema modification is disabled in production. "
            "Follow backend/MIGRATION_PROCEDURE.md to back up the database and run "
            "'alembic upgrade head' (or 'alembic stamp 0001_baseline' then 'alembic upgrade head' "
            "for verified pre-Alembic 16-table databases) before starting the server."
        )


def startup_db() -> None:
    """Initialize schema in local dev/test only; verify strictly (read-only) in production."""
    if is_production():
        verify_production_schema(engine)
        return
    init_db()


def init_db():
    """Create missing tables and add missing columns. Existing rows are kept."""
    Base.metadata.create_all(bind=engine)
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    ddl = col.type.compile(engine.dialect)
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {ddl}'))
        # Rows written by the first version of the app.
        conn.execute(text("UPDATE complaints SET status='Pending Verification' WHERE status='Pending'"))
        conn.execute(text("UPDATE complaints SET visible=0 WHERE visible IS NULL"))
        # Backfill SHA-256 claims from existing evidence without altering legacy duplicates.
        if engine.dialect.name == "sqlite":
            conn.execute(text(
                "INSERT OR IGNORE INTO evidence_claims (sha256, created_at) "
                "SELECT sha256, MIN(COALESCE(received_at, CURRENT_TIMESTAMP)) "
                "FROM evidence WHERE sha256 IS NOT NULL AND sha256 != '' "
                "GROUP BY sha256"
            ))
        elif engine.dialect.name == "postgresql":
            conn.execute(text(
                "INSERT INTO evidence_claims (sha256, created_at) "
                "SELECT sha256, MIN(COALESCE(received_at, CURRENT_TIMESTAMP)) "
                "FROM evidence WHERE sha256 IS NOT NULL AND sha256 != '' "
                "GROUP BY sha256 "
                "ON CONFLICT (sha256) DO NOTHING"
            ))
