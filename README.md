# Event Seating Reservation System

A production-ready event seating reservation system that manages 500 seats with configurable hold expiry (default 5 minutes). The system ensures zero double-bookings, handles high concurrency reliably, and provides comprehensive API documentation and test coverage.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Docker](https://img.shields.io/badge/Docker-Compatible-blue.svg)](https://www.docker.com/)

## Quick Start

### Docker (Recommended)

```bash
docker-compose up
```

API available at: `http://localhost:8000`
Interactive docs: `http://localhost:8000/docs`

### Local Development

```bash
# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -e ".[dev]"

# Initialize database (uses default path: data/data.db)
# Or explicitly specify path:
python -m src.database.migrations data/data.db

# Start server
uvicorn src.api.main:app --reload
```

---

## Documentation

| Document | Description |
|----------|-------------|
| [ARCHITECTURE.md](./ARCHITECTURE.md) | System architecture, design decisions, and technology stack |
| [USAGE.md](./USAGE.md) | API usage examples, CLI commands, and workflows |
| [TESTING.md](./TESTING.md) | Comprehensive testing documentation and best practices |
| [DEPLOYMENT.md](./DEPLOYMENT.md) | Docker, Kubernetes, and production deployment guide |
| `.kiro/specs/event-seating-reservation/` | Full requirements and design specs |

---

## Features

✅ **500-seat capacity** with configurable hold expiry  
✅ **Zero double-bookings** through database-level constraints  
✅ **One seat per user** business rule enforcement  
✅ **High concurrency support** with SQLite WAL mode  
✅ **Production-ready API** with FastAPI and OpenAPI  
✅ **Comprehensive tests** (pytest + Hypothesis)  
✅ **Docker-ready** for easy deployment  

---

## Architecture

```
Client Layer
    ↓
FastAPI HTTP Layer (Endpoints, Models, Exceptions)
    ↓
Business Logic Layer (SeatManager)
    ↓
Data Access Layer (Connection Pool)
    ↓
Database Layer (SQLite with WAL mode)
```

For detailed architecture, see [ARCHITECTURE.md](./ARCHITECTURE.md).

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | /seats/hold | Hold a seat for a user |
| POST | /seats/confirm | Confirm a held seat |
| GET | /seats/available | List available seats |
| GET | /seats/stats | Get system statistics |
| GET | /health | Health check |

---

## Quick API Examples

### Hold a Seat

```bash
curl -X POST http://localhost:8000/seats/hold \
  -H "Content-Type: application/json" \
  -d '{"user_id": "john_doe"}'
```

### Confirm a Seat

```bash
curl -X POST http://localhost:8000/seats/confirm \
  -H "Content-Type: application/json" \
  -d '{"hold_id": "hold_1_1698765432", "user_id": "john_doe"}'
```

### Get Statistics

```bash
curl http://localhost:8000/seats/stats
```

---

## Testing

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=src --cov-report=html

# Run property-based tests
pytest tests/property/

# Run concurrent tests
pytest tests/concurrent/
```

See [TESTING.md](./TESTING.md) for detailed testing documentation.

---

## Requirements Coverage

| Requirement | Status | Test Coverage |
|-------------|--------|---------------|
| 500 seats management | ✅ | `test_capacity_invariant` |
| One seat per user | ✅ | Property test: `prop_user_limit` |
| No double bookings | ✅ | Property test: `prop_seat_uniqueness` |
| 5-minute hold expiry | ✅ | `test_hold_expires_after_configured_time` |
| Auto-release expired holds | ✅ | `test_seat_becomes_available_after_expiry` |
| Concurrent request handling | ✅ | `test_concurrent_hold_stress_test` |
| Accurate seat counts | ✅ | Property test: `prop_capacity_invariant` |

---

## Technology Stack

| Component | Technology |
|-----------|-----------|
| Web Framework | FastAPI |
| Database | SQLite with aiosqlite |
| Validation | Pydantic |
| Testing | pytest + Hypothesis |
| Code Quality | Ruff, Black, MyPy |
| Deployment | Docker |

---

## Project Structure

```
safeai/
├── src/
│   ├── api/           # FastAPI endpoints, models, exceptions
│   ├── business/      # Business logic (SeatManager)
│   ├── database/      # Database connection pool, migrations
│   └── services/      # Background services (ExpiryService)
├── tests/
│   ├── property/      # Property-based tests (Hypothesis)
│   ├── unit/          # Unit tests
│   ├── examples/      # Example workflow tests
│   └── concurrent/    # Concurrent/stress tests
├── data/              # Database files (gitignored)
├── docker-compose.yml
├── Dockerfile
├── ARCHITECTURE.md
├── USAGE.md
├── TESTING.md
└── DEPLOYMENT.md
```

---

## Development

### Pre-commit Hooks

```bash
# Install pre-commit
pip install pre-commit
pre-commit install

# Run pre-commit on all files
pre-commit run --all-files
```

### Code Quality Commands

```bash
# Run linter
ruff check src/ tests/

# Format code
black src/ tests/

# Type check
mypy src/

# Run tests
pytest
```

---

## License

MIT License - See [LICENSE](LICENSE) for details.

---

## Support

For issues and questions:

1. Check [USAGE.md](./USAGE.md) for API examples
2. Review [TESTING.md](./TESTING.md) for testing guidance
3. Consult [DEPLOYMENT.md](./DEPLOYMENT.md) for deployment
4. Review [ARCHITECTURE.md](./ARCHITECTURE.md) for system design

---

## Take-Home Test Features

This implementation demonstrates:

- **Clean Architecture**: Separated layers (API, Business, Data)
- **Concurrency Handling**: SQLite WAL mode with connection pooling
- **Comprehensive Testing**: 42+ tests including property-based
- **Production Ready**: Docker, health checks, metrics
- **Developer Experience**: Auto-generated docs, testing tools
- **Documentation**: Complete guides for architecture, usage, testing