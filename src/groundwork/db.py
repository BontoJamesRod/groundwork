"""Database connection and migrations."""

from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

MIGRATIONS = Path(__file__).parent / "migrations"


def embedded_url(data_dir: str = ".pgdata") -> str:
    """Start (or reuse) a private Postgres inside this folder. For development only."""
    try:
        import pixeltable_pgserver
    except ImportError as e:
        raise SystemExit(
            'Set DATABASE_URL, or run: pip install -e ".[dev]" for the embedded Postgres'
        ) from e
    return pixeltable_pgserver.get_server(Path(data_dir).resolve()).get_uri()


def open_pool(url: str, size: int = 8, schema: str | None = None) -> ConnectionPool:
    kwargs = {"row_factory": dict_row, "autocommit": True}
    if schema:
        kwargs["options"] = f"-c search_path={schema}"
    return ConnectionPool(url, min_size=1, max_size=size, kwargs=kwargs, open=True)


def migrate(pool: ConnectionPool) -> list[str]:
    """Apply new migrations in order. Safe to run from several processes at once."""
    applied = []
    with pool.connection() as c, c.transaction():
        c.execute("select pg_advisory_xact_lock(711001)")
        c.execute(
            "create table if not exists schema_migrations "
            "(name text primary key, at timestamptz not null default now())"
        )
        have = {r["name"] for r in c.execute("select name from schema_migrations")}
        for f in sorted(MIGRATIONS.glob("*.sql")):
            if f.name not in have:
                c.execute(f.read_text(encoding="utf-8"))
                c.execute("insert into schema_migrations (name) values (%s)", (f.name,))
                applied.append(f.name)
    return applied


def fresh_schema(url: str, schema: str) -> None:
    """Drop and recreate a throwaway schema (tests, demo, reliability runs)."""
    import psycopg

    if not schema.startswith("gw_"):
        raise ValueError("refusing to drop a schema that is not one of ours")
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f'drop schema if exists "{schema}" cascade')
        c.execute(f'create schema "{schema}"')
