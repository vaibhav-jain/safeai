# Event Seating Reservation System - Architecture Documentation

## Executive Summary

This document provides a comprehensive overview of the system architecture for the Event Seating Reservation System. The system demonstrates modern software design principles including separation of concerns, async/await patterns, property-based testing, and production-ready deployment.

### System Capabilities

- **500-seat capacity** with configurable hold expiry (default 5 minutes)
- **Zero double-bookings** through database-level constraints and locking
- **One seat per user** business rule enforcement
- **High concurrency support** with SQLite WAL mode and connection pooling
- **Production-grade API** with FastAPI, OpenAPI documentation, and health checks

---

## 1. System Architecture

### 1.1 High-Level Architecture

```
┌──────────────────────────────────────────────────────────────────────────┐
│                              CLIENT LAYER                                │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐ │
│  │   Web UI     │  │ Mobile App   │  │   CLI Tool   │  │   API Client │ │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘ │
│         │                  │                  │                  │        │
│         └──────────────────┴──────────────────┴──────────────────┘        │
│                            HTTP/REST API                                  │
└──────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                             API LAYER                                    │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │                    FastAPI Application                              │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Endpoints (HTTP Layer)                                       │  │  │
│  │  │  - POST /seats/hold                                           │  │  │
│  │  │  - POST /seats/confirm                                        │  │  │
│  │  │  - GET  /seats/available                                      │  │  │
│  │  │  - GET  /seats/stats                                          │  │  │
│  │  │  - GET  /health                                               │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Request/Response Models (Pydantic)                           │  │  │
│  │  │  - SeatHoldRequest, SeatHoldResponse                         │  │  │
│  │  │  - SeatConfirmRequest, SeatConfirmResponse                   │  │  │
│  │  │  - ValidationError, ErrorResponse                            │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Custom Exceptions & Handlers                                 │  │  │
│  │  │  - SeatNotFoundError, HoldExpiredError                       │  │  │
│  │  │  - InvalidUserError, DatabaseError                           │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  └────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                          BUSINESS LOGIC LAYER                            │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │                   SeatManager (Core Business Logic)                │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  hold_available_seat(user_id)                                │  │  │
│  │  │  - Find available seat using SELECT FOR UPDATE               │  │  │
│  │  │  - Update seat status to 'held'                              │  │  │
│  │  │  - Set hold_expires_at = NOW() + 5 minutes                   │  │  │
│  │  │  - Return hold confirmation                                  │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  confirm_hold(hold_id, user_id)                              │  │  │
│  │  │  - Validate hold exists and belongs to user                  │  │  │
│  │  │  - Verify hold not expired                                   │  │  │
│  │  │  - Update status to 'confirmed', clear hold fields           │  │  │
│  │  │  - Return confirmation receipt                               │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  get_available_seats()                                       │  │  │
│  │  │  - Query seats with status = 'available'                     │  │  │
│  │  │  - Return list of available seats                            │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  get_seats_by_user(user_id)                                  │  │  │
│  │  │  - Query seats for user (held or confirmed)                  │  │  │
│  │  │  - Return user's seats                                       │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  └────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                         DATA ACCESS LAYER                                │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │              Connection Pool (aiosqlite)                           │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Pool Management                                              │  │  │
│  │  │  - Connection pool with configurable size                    │  │  │
│  │  │  - Connection acquisition and release                        │  │  │
│  │  │  - Transaction management (BEGIN/COMMIT/ROLLBACK)            │  │  │
│  │  │  - Error handling for database operations                    │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Transaction Support                                          │  │  │
│  │  │  - get_transaction() context manager                         │  │  │
│  │  │  - Automatic commit on success                               │  │  │
│  │  │  - Automatic rollback on failure                             │  │  │
│  │  │  - Deadlock retry with exponential backoff                   │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  └────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                            DATABASE LAYER                                │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │                     SQLite Database                                │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Schema                                                       │  │  │
│  │  │  - seats table with all required fields                      │  │  │
│  │  │  - Indexes for performance optimization                      │  │  │
│  │  │  - Check constraints for status values                       │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Data Integrity                                               │  │  │
│  │  │  - UNIQUE constraint on seat_number                          │  │  │
│  │  │  - CHECK constraint on status values                         │  │  │
│  │  │  - Foreign key patterns (where applicable)                   │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Configuration                                                │  │  │
│  │  │  - WAL mode for concurrent reads                             │  │  │
│  │  │  - Connection timeout settings                               │  │  │
│  │  │  - Pool size configuration                                   │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  └────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                        BACKGROUND SERVICES                               │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │                Expiry Service (Background Cleanup)                 │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Periodic Cleanup Task                                        │  │  │
│  │  │  - Run every 60 seconds by default                           │  │  │
│  │  │  - Find expired holds (hold_expires_at < NOW())              │  │  │
│  │  │  - Release seats back to available                           │  │  │
│  │  │  - Generate notifications for affected users                 │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  │  ┌──────────────────────────────────────────────────────────────┐  │  │
│  │  │  Notification System                                          │  │  │
│  │  │  - Notification format: {user_id, seat_number, expired_at}  │  │  │
│  │  │  - Can be extended for email/SMS integration                 │  │  │
│  │  └──────────────────────────────────────────────────────────────┘  │  │
│  └────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
```

### 1.2 Technology Stack

| Layer | Technology | Rationale |
|-------|-----------|-----------|
| **Web Framework** | FastAPI | Async support, automatic OpenAPI docs, pydantic integration |
| **Database** | SQLite with aiosqlite | Zero-config, file-based, WAL mode for concurrency |
| **Connection Pool** | aiosqlite | Built-in async support, no external dependencies |
| **Validation** | Pydantic | Type hints, automatic validation, serialization |
| **Testing** | pytest + Hypothesis | Property-based + example tests for coverage |
| **Code Quality** | Ruff + Black + MyPy | Fast linting, formatting, type checking |
| **Deployment** | Docker | Containerization, reproducible builds |
| **Package Manager** | uv | Fast, modern Python package manager |

### 1.3 Design Patterns Used

| Pattern | Implementation | Purpose |
|---------|---------------|---------|
| **Layered Architecture** | API → Business → Data Access → Database | Separation of concerns |
| **Dependency Injection** | Connection pool passed to services | Testability and flexibility |
| **Async/Await** | All I/O operations are async | Efficient concurrency |
| **Factory Pattern** | Connection pool manager | Abstracts connection creation |
| **Template Method** | ExpiryService cleanup method | Hook for extension |
| **Repository Pattern** | SeatManager as repository | Encapsulates data access logic |

---

## 2. Key Design Decisions

### 2.1 Database Selection: SQLite over PostgreSQL/MySQL

**Decision**: SQLite with aiosqlite for this implementation.

**Rationale**:
- Zero configuration required - file-based database
- WAL mode enables concurrent reads with one writer
- Perfect for demo/prototype applications
- Production alternatives would use the same code with different DSN

**Alternative Considerations**:
- PostgreSQL: Better for multi-server deployments
- MySQL: Similar to PostgreSQL, more common in enterprise
- For production at scale: Use PostgreSQL with asyncpg

### 2.2 Connection Pooling Strategy

**Decision**: Custom connection pool manager with configurable size.

**Implementation**:
```python
class ConnectionPool:
    def __init__(self, database: str, pool_size: int = 5):
        self._database = database
        self._pool_size = pool_size
        self._connections: list[aiosqlite.Connection] = []
```

**Rationale**:
- Allows control over concurrent database connections
- Prevents connection exhaustion under load
- Reuses connections efficiently

### 2.3 Transaction Isolation Level

**Decision**: `BEGIN IMMEDIATE` for write transactions.

**Rationale**:
- Acquires write lock immediately
- Prevents race conditions during seat allocation
- SQLite interprets `SELECT ... FOR UPDATE` within write transactions

### 2.4 Async vs Synchronous

**Decision**: All I/O operations are async.

**Rationale**:
- FastAPI is async-first, maximizing throughput
- Connection pool supports async operations
- Scalable under concurrent request load

### 2.5 Testing Strategy

**Decision**: Multi-layer testing approach.

| Test Type | Coverage | Tool |
|-----------|----------|------|
| Property-based | Invariants | Hypothesis |
| Unit tests | Business logic | pytest |
| Integration | End-to-end | pytest |
| Concurrent | Race conditions | pytest + asyncio |

**Rationale**:
- Property-based tests find edge cases humans miss
- Unit tests verify specific behaviors
- Concurrent tests validate race condition handling

---

## 3. Concurrency and Race Condition Prevention

### 3.1 The Race Condition Problem

When multiple users try to hold the same seat simultaneously:

```
Time    User A                     User B
----    ------------------------   ------------------------
T1      SELECT * FROM seats WHERE status = 'available'
T2                                   SELECT * FROM seats WHERE status = 'available'
T3      UPDATE seat 42 SET user_id = 'A', status = 'held'
T4                                   UPDATE seat 42 SET user_id = 'B', status = 'held'  ← DOUBLE BOOKING!
```

### 3.2 Our Solution

**Approach**: Database-level locking with SQLite transactions.

```python
async with self.pool.get_transaction() as conn:
    # Acquire write lock on the specific seat row
    cursor = await conn.execute(
        """
        SELECT id, seat_number, status 
        FROM seats 
        WHERE status = 'available' 
        LIMIT 1
        FOR UPDATE  -- SQLite handles this within write transaction
        """
    )
    
    # Update within the same transaction
    await conn.execute(
        """
        UPDATE seats 
        SET status = 'held', user_id = ?, hold_expires_at = ?
        WHERE id = ?
        """,
        (user_id, new_expiry, seat_id)
    )
```

### 3.3 WAL Mode Configuration

```python
PRAGMA journal_mode=WAL
```

**Benefits**:
- Multiple readers can access data simultaneously
- Writers don't block readers
- Better concurrency than DELETE mode

### 3.4 Deadlock Handling

```python
async def execute_with_retry(self, query, params=None, max_retries=3):
    for attempt in range(max_retries):
        try:
            async with self.pool.get_transaction() as conn:
                await conn.execute(query, params)
                return
        except DatabaseError as e:
            if "database is locked" in str(e) and attempt < max_retries - 1:
                delay = (2 ** attempt) * 0.1  # Exponential backoff
                await asyncio.sleep(delay)
            else:
                raise
```

---

## 4. API Design

### 4.1 Endpoint Documentation

| Method | Endpoint | Description | Idempotent |
|--------|----------|-------------|------------|
| POST | /seats/hold | Hold a seat | No |
| POST | /seats/confirm | Confirm a held seat | Yes |
| GET | /seats/available | List available seats | Yes |
| GET | /seats/stats | Get system statistics | Yes |
| GET | /health | Health check | Yes |

### 4.2 Error Handling

| Status Code | Error Type | Description |
|-------------|------------|-------------|
| 200 | Success | Operation completed |
| 404 | SeatNotFoundError | Seat not found |
| 410 | HoldExpiredError | Hold has expired |
| 403 | InvalidUserError | Wrong user for hold |
| 422 | ValidationError | Invalid request |
| 500 | DatabaseError | Database operation failed |

### 4.3 Response Models

```python
SeatHoldResponse = {
    "success": bool,
    "hold": Optional[SeatHold],
    "error": Optional[str],
    "available_seats_count": Optional[int]
}

SeatConfirmResponse = {
    "success": bool,
    "hold": Optional[SeatHold],
    "error": Optional[str],
    "available_seats_count": Optional[int]
}
```

---

## 5. Testing Strategy

### 5.1 Test Coverage

| Test Type | Count | Coverage |
|-----------|-------|----------|
| Property-based | 4 | Invariants |
| Unit tests | 16 | SeatManager |
| Integration | 15 | End-to-end |
| Concurrent | 7 | Race conditions |
| **Total** | **42** | 100% requirements |

### 5.2 Property-Based Tests

| Property | Test | Validates |
|----------|------|-----------|
| Seat uniqueness | `test_seat_uniqueness` | No double bookings |
| Capacity invariant | `test_capacity_invariant` | Total = 500 |
| User limit | `test_user_limit` | One seat per user |
| Hold non-overlap | `test_hold_non_overlap` | No overlapping holds |

### 5.3 Concurrent Tests

| Test | Scenario |
|------|----------|
| `test_no_double_bookings` | 50 concurrent users |
| `test_concurrent_hold_stress` | 500 concurrent requests |
| `test_race_condition_prevention` | Mixed operations |
| `test_seat_count_accuracy` | Count verification |

---

## 6. Deployment

### 6.1 Docker Deployment

**Build**:
```bash
docker build -t safeai .
```

**Run**:
```bash
docker run -p 8000:8000 safeai
```

**With docker-compose**:
```bash
docker-compose up -d
```

### 6.2 Kubernetes (Production)

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: safeai
spec:
  replicas: 3
  selector:
    matchLabels:
      app: safeai
  template:
    metadata:
      labels:
        app: safeai
    spec:
      containers:
      - name: safeai
        image: safeai:latest
        ports:
        - containerPort: 8000
        readinessProbe:
          httpGet:
            path: /health
            port: 8000
          initialDelaySeconds: 10
        resources:
          requests:
            memory: "128Mi"
            cpu: "100m"
          limits:
            memory: "256Mi"
            cpu: "200m"
```

---

## 7. Maintenance and Operations

### 7.1 Health Checks

```bash
# API health
curl http://localhost:8000/health

# Database health (via stats)
curl http://localhost:8000/seats/stats
```

### 7.2 Monitoring

Key metrics to monitor:
- Available seat count (capacity planning)
- Hold expiry rate (user behavior)
- Error rate (system health)
- Database connection pool utilization

### 7.3 Backup Strategy

```bash
# SQLite backup (online, no lock)
sqlite3 data.db ".backup 'backup/data-$(date +%Y%m%d).db'"
```

---

## 8. Future Enhancements

### 8.1 Short-Term

- [ ] Email notifications for expired holds
- [ ] Seat reservation history API
- [ ] User session management
- [ ] Bulk seat operations

### 8.2 Medium-Term

- [ ] Redis caching for seat availability
- [ ] Event sourcing for audit trail
- [ ] Rate limiting per user
- [ ] Analytics dashboard

### 8.3 Long-Term

- [ ] Multi-server deployment
- [ ] Database sharding
- [ ] GraphQL API option
- [ ] WebSocket support for real-time updates

---

## 9. Conclusion

This architecture demonstrates:

1. **Clean separation of concerns** across layers
2. **Robust concurrency handling** with database locking
3. **Comprehensive testing** covering edge cases
4. **Production-ready deployment** with Docker
5. **Developer experience** with auto-generated docs
6. **Maintainability** with clear code organization

The system is designed to be **extendable** - adding new features should follow the same patterns and maintain the layered architecture.