# Makefile for Event Seating Reservation System

.PHONY: help install lint format test test-unit test-concurrent test-property test-examples test-integration coverage docker-up docker-down docker-build docker-run docker-migrate docker-seed docker-test db-migrate db-seed db-status clean all

# Configuration
PYTHON := python3
PIP := $(PYTHON) -m pip
PYTEST := pytest
COVERAGE := pytest --cov=src --cov-report=term-missing
DATABASE_PATH ?= data/data.db
DOCKER_COMPOSE := docker-compose

# Default target
help:
	@echo "Event Seating Reservation System - Makefile"
	@echo ""
	@echo "Development Commands:"
	@echo "  install         Install Python dependencies"
	@echo "  lint            Run ruff linter"
	@echo "  format          Run black formatter (dry-run)"
	@echo "  format-fix      Run black formatter (applies changes)"
	@echo "  typecheck       Run mypy type checker"
	@echo ""
	@echo "Test Commands:"
	@echo "  test            Run all tests"
	@echo "  test-unit       Run unit tests"
	@echo "  test-concurrent Run concurrent tests"
	@echo "  test-property   Run property-based tests"
	@echo "  test-examples   Run example tests"
	@echo "  coverage        Run tests with coverage report"
	@echo ""
	@echo "Docker Commands:"
	@echo "  docker-build    Build Docker image"
	@echo "  docker-up       Start Docker services"
	@echo "  docker-down     Stop Docker services"
	@echo "  docker-run      Run the application in Docker"
	@echo "  docker-test     Run tests in Docker"
	@echo "  docker-migrate  Run database migrations in Docker"
	@echo "  docker-seed     Seed database in Docker"
	@echo ""
	@echo "Database Commands:"
	@echo "  db-migrate      Run database migrations"
	@echo "  db-seed         Seed database with 500 seats"
	@echo "  db-status       Check database migration status"
	@echo "  db-reset        Reset database (drops and recreates)"
	@echo ""
	@echo "Cleanup Commands:"
	@echo "  clean           Remove cache and build artifacts"
	@echo "  clean-all       Remove cache, build artifacts, and venv"

# Development Commands
install:
	$(PIP) install -r requirements.txt
	$(PIP) install -e .

lint:
	@echo "Running ruff linter..."
	ruff check src/ tests/
	@echo "Running mypy type checker..."
	mypy src/

format:
	@echo "Running black formatter (dry-run)..."
	black --check src/ tests/

format-fix:
	@echo "Running black formatter..."
	black src/ tests/

typecheck:
	mypy src/

# Test Commands
test:
	@echo "Running all tests..."
	$(PYTHON) run_all_tests.py $(args)

test-unit:
	@echo "Running unit tests..."
	$(PYTEST) tests/unit/ -v

test-concurrent:
	@echo "Running concurrent tests..."
	$(PYTEST) tests/concurrent/ -v

test-property:
	@echo "Running property-based tests..."
	$(PYTEST) tests/property/ -v

test-examples:
	@echo "Running example tests..."
	$(PYTEST) tests/examples/ -v

coverage:
	@echo "Running tests with coverage..."
	$(PYTEST) tests/ --cov=src --cov-report=term-missing -v

# Docker Commands
docker-build:
	@echo "Building Docker image..."
	$(DOCKER_COMPOSE) build

docker-up:
	@echo "Starting Docker services..."
	$(DOCKER_COMPOSE) up -d

docker-down:
	@echo "Stopping Docker services..."
	$(DOCKER_COMPOSE) down

docker-run:
	@echo "Running application in Docker..."
	$(DOCKER_COMPOSE) up --build

docker-test:
	@echo "Running tests in Docker..."
	$(DOCKER_COMPOSE) run --rm app pytest tests/ -v

docker-migrate:
	@echo "Running database migrations in Docker..."
	$(DOCKER_COMPOSE) run --rm app $(PYTHON) -m src.database.migrations

docker-seed:
	@echo "Seeding database in Docker..."
	$(DOCKER_COMPOSE) run --rm app $(PYTHON) -m src.database.migrations

# Database Commands
db-migrate:
	@echo "Running database migrations..."
	$(PYTHON) -m src.database.migrations $(DATABASE_PATH)

db-seed:
	@echo "Seeding database with 500 seats..."
	$(PYTHON) -m src.database.migrations $(DATABASE_PATH)

db-status:
	@echo "Checking database status..."
	$(PYTHON) -c "import asyncio; from src.database.migrations import get_migration_status; asyncio.run(get_migration_status('$(DATABASE_PATH)'))"

db-reset:
	@echo "Resetting database..."
	rm -f $(DATABASE_PATH) $(DATABASE_PATH)-wal $(DATABASE_PATH)-shm
	$(PYTHON) -m src.database.migrations $(DATABASE_PATH)

# Cleanup Commands
clean:
	@echo "Removing cache and build artifacts..."
	rm -rf __pycache__ .pytest_cache .coverage .mypy_cache
	rm -rf src/__pycache__ src/api/__pycache__ src/business/__pycache__
	rm -rf src/cli/__pycache__ src/database/__pycache__ src/services/__pycache__
	rm -rf tests/__pycache__ tests/unit/__pycache__ tests/concurrent/__pycache__
	rm -rf tests/property/__pycache__ tests/examples/__pycache__
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true

clean-all: clean
	@echo "Removing virtual environment..."
	rm -rf .venv

# Target that runs everything
all: install lint test
