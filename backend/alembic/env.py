"""Alembic environment.

Uses the application's own engine, so migrations always run against whatever
DATABASE_URL the app itself would use. Logging is left to the caller: this runs
inside the API process at startup, and `fileConfig` would silence its loggers.
"""

from alembic import context

from app.db.base import Base
from app.db.session import IS_SQLITE, engine
from app import models  # noqa: F401  (registers every table on Base.metadata)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=engine.url.render_as_string(hide_password=False),
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=IS_SQLITE,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with engine.connect() as connection:
        if IS_SQLITE:
            # Batch mode rebuilds a table by dropping and re-creating it. With
            # foreign keys enforced (the app turns them on for every
            # connection), dropping `organizations` or `leads` would cascade and
            # delete every child row. The pragma only works outside a
            # transaction, so set it before Alembic opens one.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # SQLite cannot ALTER most things in place; batch mode rebuilds the table.
            render_as_batch=IS_SQLITE,
        )
        with context.begin_transaction():
            context.run_migrations()
        if IS_SQLITE:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
