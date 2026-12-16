"""
Tests for the connection pool implementation.
"""

import asyncio
import os
import tempfile

import pytest
import pytest_asyncio

from src.database.connection import (
    ConnectionPool,
    ConnectionPoolError,
    DatabaseError,
    close_pool,
    get_connection,
    get_pool,
    get_transaction,
    init_pool,
)


@pytest_asyncio.fixture
async def temp_database():
    """Create a temporary database file for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    yield db_path
    
    # Cleanup
    if os.path.exists(db_path):
        os.unlink(db_path)
    # Also clean up WAL files
    for ext in [".db-wal", ".db-shm"]:
        wal_path = db_path + ext
        if os.path.exists(wal_path):
            os.unlink(wal_path)


@pytest_asyncio.fixture
async def pool(temp_database):
    """Create a connection pool for testing."""
    await init_pool(database=temp_database, pool_size=3, timeout=5.0)
    
    yield await get_pool()
    
    await close_pool()


class TestConnectionPool:
    """Tests for the ConnectionPool class."""
    
    @pytest.mark.asyncio
    async def test_initialization(self, temp_database):
        """Test that the connection pool initializes correctly."""
        pool = ConnectionPool(database=temp_database, pool_size=2)
        
        await pool.initialize()
        
        assert pool._initialized is True
        assert pool._pool.qsize() == 2
        
        await pool.close()
    
    @pytest.mark.asyncio
    async def test_get_connection(self, pool):
        """Test getting a connection from the pool."""
        async with pool.get_connection() as conn:
            assert conn is not None
        
        # Connection should be returned to pool
        assert pool._pool.qsize() == pool.pool_size
    
    @pytest.mark.asyncio
    async def test_get_connection_with_query(self, pool):
        """Test executing a query with a pooled connection."""
        async with pool.get_connection() as conn:
            # Create a test table
            await conn.execute(
                "CREATE TABLE test (id INTEGER PRIMARY KEY, name TEXT)"
            )
            await conn.commit()
            
            # Insert and select data
            await conn.execute("INSERT INTO test (name) VALUES (?)", ("test",))
            await conn.commit()
            
            cursor = await conn.execute("SELECT * FROM test")
            row = await cursor.fetchone()
            
            assert row is not None
            assert row[1] == "test"
    
    @pytest.mark.asyncio
    async def test_transaction_commit(self, pool):
        """Test that transactions commit correctly."""
        async with pool.get_transaction() as conn:
            await conn.execute(
                "CREATE TABLE test_transaction (id INTEGER PRIMARY KEY)"
            )
            await conn.execute("INSERT INTO test_transaction (id) VALUES (1)")
        
        # Verify data persists after commit
        async with pool.get_connection() as conn:
            cursor = await conn.execute("SELECT * FROM test_transaction")
            row = await cursor.fetchone()
            assert row is not None
    
    @pytest.mark.asyncio
    async def test_transaction_rollback_on_error(self, pool):
        """Test that transactions rollback on error."""
        try:
            async with pool.get_transaction() as conn:
                await conn.execute("INSERT INTO non_existent VALUES (1)")
        except DatabaseError:
            pass
        
        # Table should not exist (insert was rolled back)
        async with pool.get_connection() as conn:
            cursor = await conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='non_existent'"
            )
            row = await cursor.fetchone()
            assert row is None
    
    @pytest.mark.asyncio
    async def test_pool_exhaustion(self, temp_database):
        """Test behavior when pool is exhausted."""
        pool = ConnectionPool(database=temp_database, pool_size=1, timeout=0.1)
        await pool.initialize()
        
        # Get the single connection
        async with pool.get_connection():
            # Try to get another connection - should timeout
            with pytest.raises(ConnectionPoolError):
                async with pool.get_connection():
                    pass
        
        await pool.close()
    
    @pytest.mark.asyncio
    async def test_close_pool(self, pool):
        """Test closing the connection pool."""
        await pool.close()
        
        assert pool._closed is True
        assert pool._pool.qsize() == 0
        
        # Try to get connection from closed pool
        with pytest.raises(ConnectionPoolError):
            async with pool.get_connection():
                pass
    
    @pytest.mark.asyncio
    async def test_wal_mode_enabled(self, temp_database):
        """Test that WAL mode is enabled for better concurrency."""
        pool = ConnectionPool(database=temp_database, pool_size=1)
        await pool.initialize()
        
        async with pool.get_connection() as conn:
            cursor = await conn.execute("PRAGMA journal_mode")
            row = await cursor.fetchone()
            assert row[0] == "wal"
        
        await pool.close()


class TestGlobalPool:
    """Tests for the global connection pool functions."""
    
    @pytest.mark.asyncio
    async def test_get_pool_before_init(self, temp_database):
        """Test that getting pool before init raises error."""
        # Make sure no global pool exists
        global _pool
        _pool = None
        
        with pytest.raises(ConnectionPoolError):
            await get_pool()
    
    @pytest.mark.asyncio
    async def test_get_connection_global(self, temp_database):
        """Test getting connection from global pool."""
        await init_pool(database=temp_database, pool_size=2)
        
        async with get_connection() as conn:
            assert conn is not None
        
        await close_pool()
    
    @pytest.mark.asyncio
    async def test_get_transaction_global(self, temp_database):
        """Test getting transaction from global pool."""
        await init_pool(database=temp_database, pool_size=2)
        
        async with get_transaction() as conn:
            await conn.execute("CREATE TABLE test (id INTEGER)")
            await conn.execute("INSERT INTO test VALUES (1)")
        
        # Verify commit
        async with get_connection() as conn:
            cursor = await conn.execute("SELECT * FROM test")
            row = await cursor.fetchone()
            assert row is not None
        
        await close_pool()


class TestErrorHandling:
    """Tests for error handling in the connection pool."""
    
    @pytest.mark.asyncio
    async def test_database_error_wrapping(self, pool):
        """Test that database errors are properly wrapped."""
        with pytest.raises(DatabaseError) as exc_info:
            async with pool.get_connection() as conn:
                # Try to execute invalid SQL
                await conn.execute("INVALID SQL SYNTAX")
        
        assert "Database operation failed" in str(exc_info.value)
    
    @pytest.mark.asyncio
    async def test_uninitialized_pool_error(self, temp_database):
        """Test error when using uninitialized pool."""
        pool = ConnectionPool(database=temp_database, pool_size=2)
        
        with pytest.raises(ConnectionPoolError) as exc_info:
            async with pool.get_connection():
                pass
        
        assert "not initialized" in str(exc_info.value)
