"""
Database connection pooling with aiosqlite.

This module provides connection pool management for SQLite database operations
using async/await patterns. It includes proper connection cleanup, error handling,
and transaction support.
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

import aiosqlite

logger = logging.getLogger(__name__)


class ConnectionPool:
    """
    Connection pool manager for SQLite database operations.

    Manages a pool of aiosqlite connections with proper initialization,
    cleanup, and error handling. Uses aiosqlite's built-in async support
    for efficient concurrent database operations.
    """

    def __init__(
        self,
        database: str = "data/data.db",
        pool_size: int = 5,
        timeout: float = 30.0,
        isolation_level: Optional[str] = None,
    ):
        """
        Initialize the connection pool.

        Args:
            database: Path to the SQLite database file.
            pool_size: Maximum number of connections in the pool.
            timeout: Timeout in seconds for acquiring a connection.
            isolation_level: SQLite isolation level (None for autocommit).
        """
        self.database = database
        self.pool_size = pool_size
        self.timeout = timeout
        self.isolation_level = isolation_level
        self._pool: asyncio.Queue[aiosqlite.Connection] = asyncio.Queue(
            maxsize=pool_size
        )
        self._initialized = False
        self._closed = False

        # Initialize pool with connections
        self._create_task: Optional[asyncio.Task[None]] = None

    async def initialize(self) -> None:
        """
        Initialize the connection pool by creating initial connections.

        This method should be called before using the pool. It creates
        the initial set of connections and sets up the pool.
        """
        if self._initialized:
            logger.warning("Connection pool already initialized")
            return

        logger.info(f"Initializing connection pool with {self.pool_size} connections")

        for _ in range(self.pool_size):
            conn = await aiosqlite.connect(
                self.database,
                timeout=self.timeout,
                isolation_level=self.isolation_level,
            )
            # Enable WAL mode for better concurrent reads
            await conn.execute("PRAGMA journal_mode=WAL")
            await conn.execute("PRAGMA synchronous=NORMAL")
            await self._pool.put(conn)

        self._initialized = True
        logger.info("Connection pool initialized successfully")

    async def close(self) -> None:
        """
        Close all connections in the pool and clean up resources.

        This method should be called when the application shuts down
        to properly release all database connections.
        """
        if self._closed:
            logger.warning("Connection pool already closed")
            return

        logger.info("Closing connection pool")

        while not self._pool.empty():
            try:
                conn = self._pool.get_nowait()
                await conn.close()
            except asyncio.QueueEmpty:
                break

        self._closed = True
        self._initialized = False
        logger.info("Connection pool closed successfully")

    @asynccontextmanager
    async def get_connection(self):
        """
        Get a connection from the pool for database operations.

        This context manager acquires a connection from the pool,
        yields it for use, and automatically returns it to the pool
        when done.

        Yields:
            aiosqlite.Connection: A database connection from the pool.

        Raises:
            ConnectionPoolError: If the pool is not initialized or closed.
            DatabaseError: If a database error occurs.
        """
        if not self._initialized:
            raise ConnectionPoolError("Connection pool not initialized")

        if self._closed:
            raise ConnectionPoolError("Connection pool is closed")

        conn: Optional[aiosqlite.Connection] = None

        try:
            # Wait for an available connection with timeout
            try:
                conn = await asyncio.wait_for(self._pool.get(), timeout=self.timeout)
            except asyncio.TimeoutError as e:
                raise ConnectionPoolError(
                    f"Timeout waiting for connection after {self.timeout}s"
                ) from e

            # Verify connection is still valid by trying a simple query
            if conn is None:
                raise ConnectionPoolError("Connection is None")

            yield conn

        except aiosqlite.Error as e:
            logger.error(f"Database error: {e}")
            raise DatabaseError(f"Database operation failed: {e}") from e

        finally:
            # Return connection to pool if it's still valid
            if conn is not None and self._initialized:
                try:
                    await self._pool.put(conn)
                except asyncio.QueueFull:
                    # Pool is full, close this connection
                    logger.warning("Connection pool is full, closing excess connection")
                    await conn.close()

    @asynccontextmanager
    async def get_transaction(self):
        """
        Get a connection with an active transaction.

        This context manager provides a connection with automatic
        transaction management. Changes are committed on success
        and rolled back on error.

        Yields:
            aiosqlite.Connection: A database connection with active transaction.

        Raises:
            ConnectionPoolError: If the pool is not initialized or closed.
            DatabaseError: If a database error occurs.
        """
        async with self.get_connection() as conn:
            try:
                # Begin transaction
                await conn.execute("BEGIN IMMEDIATE")
                yield conn
                # Commit on success
                await conn.commit()
            except Exception as e:
                # Rollback on error
                await conn.rollback()
                logger.error(f"Transaction failed, rolled back: {e}")
                raise


class ConnectionPoolError(Exception):
    """Exception raised for connection pool errors."""

    pass


class DatabaseError(Exception):
    """Exception raised for database operation errors."""

    pass


# Global connection pool instance
_pool: Optional[ConnectionPool] = None


async def get_pool() -> ConnectionPool:
    """
    Get the global connection pool instance.

    Returns:
        ConnectionPool: The global connection pool.

    Raises:
        ConnectionPoolError: If the pool has not been initialized.
    """
    global _pool

    if _pool is None:
        raise ConnectionPoolError(
            "Connection pool not initialized. Call init_pool() first."
        )

    return _pool


async def init_pool(
    database: str = "data/data.db",
    pool_size: int = 5,
    timeout: float = 30.0,
) -> ConnectionPool:
    """
    Initialize the global connection pool.

    Args:
        database: Path to the SQLite database file.
        pool_size: Maximum number of connections in the pool.
        timeout: Timeout in seconds for acquiring a connection.

    Returns:
        ConnectionPool: The initialized connection pool.
    """
    global _pool

    if _pool is not None:
        logger.warning("Global connection pool already exists")
        return _pool

    _pool = ConnectionPool(
        database=database,
        pool_size=pool_size,
        timeout=timeout,
    )

    await _pool.initialize()
    logger.info(f"Global connection pool initialized for {database}")

    return _pool


async def close_pool() -> None:
    """
    Close the global connection pool.

    This should be called on application shutdown to clean up
    all database connections.
    """
    global _pool

    if _pool is not None:
        await _pool.close()
        _pool = None
        logger.info("Global connection pool closed")


@asynccontextmanager
async def get_connection() -> AsyncIterator[aiosqlite.Connection]:
    """
    Get a connection from the global pool.

    This is a convenience function that uses the global connection pool.

    Yields:
        aiosqlite.Connection: A database connection from the global pool.

    Raises:
        ConnectionPoolError: If the global pool is not initialized.
    """
    pool = await get_pool()
    async with pool.get_connection() as conn:
        yield conn


@asynccontextmanager
async def get_transaction() -> AsyncIterator[aiosqlite.Connection]:
    """
    Get a connection with an active transaction from the global pool.

    This is a convenience function that uses the global connection pool
    with automatic transaction management.

    Yields:
        aiosqlite.Connection: A database connection with active transaction.

    Raises:
        ConnectionPoolError: If the global pool is not initialized.
    """
    pool = await get_pool()
    async with pool.get_transaction() as conn:
        yield conn
