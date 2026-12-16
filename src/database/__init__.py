# Database package
from .connection import (
    ConnectionPool,
    ConnectionPoolError,
    DatabaseError,
    get_pool,
    init_pool,
    close_pool,
    get_connection,
    get_transaction,
)
from .schema import (
    DATABASE_PATH,
    SEATS_SCHEMA,
    INDEXES,
    INSERT_INITIAL_SEATS,
    INSERT_INITIAL_SEATS_CTE,
    get_schema,
    get_indexes,
    get_insert_initial_seats,
)
from .migrations import (
    create_tables,
    seed_seats,
    run_migrations,
    get_migration_status,
)
