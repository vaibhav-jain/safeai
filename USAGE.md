# Event Seating Reservation System - Usage Guide

## Getting Started

### 1. Quick Start (Docker)

```bash
# Build and run with Docker Compose
docker-compose up --build

# API will be available at http://localhost:8000
```

### 2. Development Setup (Local)

```bash
# Clone and navigate to project
cd /Users/prime/workspace/safeai

# Create and activate virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -e ".[dev]"

# Initialize database (uses default path: data/data.db)
# Or explicitly specify path:
python -m src.database.migrations data/data.db

# Start development server
uvicorn src.api.main:app --reload
```

---

## API Usage Examples

### Authentication (Simulated)

Since this is a demo system, user authentication is simulated via the `user_id` field. In production, you would integrate with OAuth2, JWT, or another auth system.

### Hold a Seat

**Endpoint**: `POST /seats/hold`

```bash
curl -X POST http://localhost:8000/seats/hold \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "john_doe_123",
    "hold_minutes": 5
  }'
```

**Response** (Success):
```json
{
  "success": true,
  "hold": {
    "seat_id": 1,
    "seat_number": 42,
    "user_id": "john_doe_123",
    "hold_expires_at": "2024-01-01T12:05:00",
    "hold_id": "hold_1_1704112200"
  },
  "error": null,
  "available_seats_count": 499
}
```

**Response** (No Seats Available):
```json
{
  "success": false,
  "hold": null,
  "error": "No seats available",
  "available_seats_count": 0
}
```

**Response** (User Already Has Hold):
```json
{
  "success": false,
  "hold": null,
  "error": "User already has an active hold",
  "available_seats_count": 499
}
```

### Confirm a Held Seat

**Endpoint**: `POST /seats/confirm`

```bash
curl -X POST http://localhost:8000/seats/confirm \
  -H "Content-Type: application/json" \
  -d '{
    "hold_id": "hold_1_1704112200",
    "user_id": "john_doe_123"
  }'
```

**Response** (Success):
```json
{
  "success": true,
  "hold": {
    "seat_id": 1,
    "seat_number": 42,
    "user_id": "john_doe_123",
    "hold_expires_at": null,
    "hold_id": "hold_1_1704112200"
  },
  "error": null,
  "available_seats_count": 499
}
```

**Response** (Hold Expired):
```json
{
  "success": false,
  "hold": null,
  "error": "Hold has expired",
  "available_seats_count": null
}
```

**Response** (Wrong User):
```json
{
  "success": false,
  "hold": null,
  "error": "You can only confirm your own seat hold",
  "available_seats_count": null
}
```

### List Available Seats

**Endpoint**: `GET /seats/available`

```bash
curl http://localhost:8000/seats/available
```

**Response**:
```json
{
  "seats": [
    {
      "id": 2,
      "seat_number": 1,
      "status": "available",
      "user_id": null,
      "hold_expires_at": null,
      "confirmed_at": null,
      "created_at": "2024-01-01T10:00:00"
    },
    {
      "id": 3,
      "seat_number": 2,
      "status": "available",
      "user_id": null,
      "hold_expires_at": null,
      "confirmed_at": null,
      "created_at": "2024-01-01T10:00:00"
    }
  ],
  "total_available": 498
}
```

### Get System Statistics

**Endpoint**: `GET /seats/stats`

```bash
curl http://localhost:8000/seats/stats
```

**Response**:
```json
{
  "total_seats": 500,
  "available": 498,
  "held": 1,
  "confirmed": 1,
  "expiry_minutes": 5
}
```

### Health Check

**Endpoint**: `GET /health`

```bash
curl http://localhost:8000/health
```

**Response**:
```json
{
  "status": "healthy",
  "timestamp": "2024-01-01T10:00:00",
  "database": "connected"
}
```

---

## Interactive API Documentation

FastAPI automatically generates interactive API documentation:

### Swagger UI

Navigate to: `http://localhost:8000/docs`

Features:
- Interactive request testing
- Request/response schemas
- Try it out functionality
- Full endpoint documentation

### ReDoc

Navigate to: `http://localhost:8000/redoc`

Features:
- Clean, readable documentation
- Scrollable examples
- Schema references

---

## CLI Usage

### Initialize Database

```bash
# Create database with 500 seats (uses default path: data/data.db)
python -m src.database.migrations data/data.db

# Check migration status
python -c "import asyncio; from src.database.migrations import get_migration_status; asyncio.run(get_migration_status('data/data.db'))"
```

### Run Tests

```bash
# Run all tests
pytest

# Run specific test file
pytest tests/unit/test_seat_manager.py

# Run with coverage
pytest --cov=src --cov-report=html

# Run property-based tests
pytest tests/property/ -v

# Run concurrent tests
pytest tests/concurrent/ -v

# Run specific test pattern
pytest -k "test_hold_available"
```

### Start Development Server

```bash
# Development server with auto-reload
uvicorn src.api.main:app --reload

# Production server
uvicorn src.api.main:app --host 0.0.0.0 --port 8000

# Custom workers for production
uvicorn src.api.main:app --workers 4
```

---

## Example Workflows

### Workflow: Complete Seat Reservation

```bash
# 1. Check current statistics
curl http://localhost:8000/seats/stats

# 2. Hold a seat
HOLD_RESPONSE=$(curl -s -X POST http://localhost:8000/seats/hold \
  -H "Content-Type: application/json" \
  -d '{"user_id": "alice_123"}')

echo "Hold response: $HOLD_RESPONSE"

# 3. Extract hold_id from response (save this for confirmation)
HOLD_ID=$(echo $HOLD_RESPONSE | jq -r '.hold.hold_id')

# 4. Confirm the held seat (within 5 minutes)
curl -s -X POST http://localhost:8000/seats/confirm \
  -H "Content-Type: application/json" \
  -d "{\"hold_id\": \"$HOLD_ID\", \"user_id\": \"alice_123\"}"

# 5. Verify confirmation
curl http://localhost:8000/seats/stats
```

### Workflow: Multiple Users Concurrent

```python
import asyncio
import aiohttp

async def hold_seat(session, user_id):
    async with session.post(
        "http://localhost:8000/seats/hold",
        json={"user_id": user_id}
    ) as resp:
        return await resp.json()

async def main():
    async with aiohttp.ClientSession() as session:
        # 50 users trying to hold seats simultaneously
        tasks = [hold_seat(session, f"user_{i}") for i in range(50)]
        results = await asyncio.gather(*tasks)
        
        successful = sum(1 for r in results if r['success'])
        print(f"Successful holds: {successful}/50")
        
        # Check final statistics
        async with session.get("http://localhost:8000/seats/stats") as resp:
            stats = await resp.json()
            print(f"Final stats: {stats}")

asyncio.run(main())
```

### Workflow: Expired Hold Scenario

```bash
# 1. Hold a seat with 1-minute expiry
curl -X POST http://localhost:8000/seats/hold \
  -H "Content-Type: application/json" \
  -d '{"user_id": "bob_456", "hold_minutes": 1}'

# 2. Wait 1+ minutes (or for background cleanup to run)

# 3. Try to confirm (should fail with "Hold has expired")
curl -X POST http://localhost:8000/seats/confirm \
  -H "Content-Type: application/json" \
  -d '{"hold_id": "hold_1_1704112200", "user_id": "bob_456"}'

# 4. Verify seat is now available
curl http://localhost:8000/seats/stats
```

---

## Error Handling

### Common Errors

| Error | HTTP Status | Description | Solution |
|-------|-------------|-------------|----------|
| Seat not found | 404 | Invalid seat number or ID | Check seat exists |
| Hold expired | 410 | Confirmed after expiry | Hold new seat |
| Invalid user | 403 | Wrong user for hold | Use correct user_id |
| No seats available | 422 | All 500 seats held | Wait or retry later |
| User has hold | 422 | User already has active hold | Confirm or wait for expiry |

### Error Response Format

```json
{
  "error": true,
  "detail": "Error message",
  "status_code": 404
}
```

---

## Environment Variables

```bash
# Database path
DATABASE_PATH="data/data.db"

# Port
PORT=8000

# Hold expiry (minutes)
HOLD_EXPIRY_MINUTES=5

# Pool size
POOL_SIZE=5
```

---

## Docker Commands

### Build Image

```bash
docker build -t safeai:latest .
```

### Run Container

```bash
# Run in foreground
docker run -p 8000:8000 safeai:latest

# Run in background
docker run -d -p 8000:8000 --name safeai safeai:latest

# With custom database path
docker run -d -p 8000:8000 \
  -e DATABASE_PATH=/app/data/data.db \
  -v $(pwd)/data:/app/data \
  safeai:latest
```

### Docker Compose

```bash
# Start services
docker-compose up -d

# View logs
docker-compose logs -f

# Stop services
docker-compose down

# Stop and remove volumes
docker-compose down -v
```

---

## Testing Best Practices

### Unit Testing

```bash
# Run specific test class
pytest tests/unit/test_seat_manager.py::TestSeatManager::test_hold_available_seat_success

# Run with verbose output
pytest -v tests/unit/

# Run with specific marker
pytest -m "property"
```

### Property-Based Testing

```bash
# Run property tests with more examples
pytest tests/property/ -v --hypothesis-statistics

# Run with phase limit (debugging)
pytest tests/property/ -v --hypothesis-phases=generate
```

### Concurrent Testing

```bash
# Run concurrent tests
pytest tests/concurrent/ -v

# Run with asyncio timeout
pytest tests/concurrent/ -v -k "test_concurrent" --asyncio-mode=auto
```

---

## Performance Considerations

### Current Capacity

- **Seats**: 500
- **Concurrent users**: ~100 (tested)
- **Hold expiry**: 5 minutes (configurable)
- **Cleanup interval**: 60 seconds

### Optimization Tips

1. **Connection Pool**: Adjust pool size based on expected concurrent users
2. **Cache**: For higher traffic, add Redis cache for available seats
3. **Database**: For production at scale, migrate to PostgreSQL

---

## Monitoring

### Health Checks

```bash
# API health
curl http://localhost:8000/health

# Database connectivity
curl http://localhost:8000/seats/stats
```

### Metrics to Monitor

- **Available seats**: Capacity planning
- **Hold count**: User behavior analysis
- **Error rate**: System health
- **Response time**: Performance

### Log Files

```bash
# Docker logs
docker logs -f safeai-app-1
```

---

## Troubleshooting

### Database Locked Error

**Error**: "database is locked"

**Solution**:
```bash
# Ensure WAL mode (uses default path: data/data.db)
python -c "import asyncio; from src.database.connection import init_pool; asyncio.run(init_pool('data/data.db', wal_mode=True))"
```

### Port Already in Use

**Error**: "Address already in use"

**Solution**:
```bash
# Change port
uvicorn src.api.main:app --port 8001

# Or kill existing process
lsof -ti:8000 | xargs kill
```

### Tests Failing

**Error**: "No module found" or import errors

**Solution**:
```bash
# Ensure in virtual environment
source venv/bin/activate

# Reinstall dependencies
pip install -e ".[dev]"
```

---

## Support

For additional help:

1. Review API docs: `http://localhost:8000/docs`
2. Check test examples in `tests/examples/`
3. Review design document in `.kiro/specs/event-seating-reservation/design.md`
4. Check architecture in `ARCHITECTURE.md`