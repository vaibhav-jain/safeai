# Event Seating Reservation System - Deployment Guide

## Overview

This guide covers deployment options for the Event Seating Reservation System, from local development to production-ready deployments.

---

## Development Environment

### Local Development (Recommended for Testing)

```bash
# Clone and navigate
cd /Users/prime/workspace/safeai

# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -e ".[dev]"

# Initialize database (uses default path: data/data.db)
# Or explicitly specify path:
python -m src.database.migrations data/data.db

# Start development server with auto-reload
uvicorn src.api.main:app --reload --host 0.0.0.0 --port 8000

# API available at http://localhost:8000
```

### Docker Development

```bash
# Build development image
docker build -t safeai-dev:latest -f Dockerfile.dev .

# Run with live reload
docker run -p 8000:8000 \
  -v $(pwd)/src:/app/src \
  -v $(pwd)/data:/app/data \
  safeai-dev:latest
```

---

## Docker Deployment

### Production Docker Image

**Build**:
```bash
docker build -t safeai:latest .
```

**Run**:
```bash
# Basic run
docker run -d -p 8000:8000 --name safeai safeai:latest

# With volume for data persistence
docker run -d -p 8000:8000 \
  -v $(pwd)/data:/app/data \
  --name safeai \
  safeai:latest

# With custom configuration
docker run -d -p 8000:8000 \
  -e DATABASE_PATH=/app/data/data.db \
  -e POOL_SIZE=10 \
  -v $(pwd)/data:/app/data \
  --name safeai \
  safeai:latest
```

### Docker Compose

**File**: `docker-compose.yml`

```yaml
version: "3.8"

services:
  app:
    build: .
    ports:
      - "8000:8000"
    environment:
      - DATABASE_PATH=/app/data/data.db
      - POOL_SIZE=5
      - HOLD_EXPIRY_MINUTES=5
    volumes:
      - ./data:/app/data
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 10s
    deploy:
      resources:
        limits:
          cpus: '1'
          memory: 256M
        reservations:
          cpus: '0.5'
          memory: 128M
```

**Commands**:
```bash
# Start services
docker-compose up -d

# View logs
docker-compose logs -f

# Stop services
docker-compose down

# Stop and remove volumes
docker-compose down -v

# Restart service
docker-compose restart app
```

---

## Kubernetes Deployment

### Basic Deployment

**File**: `k8s/deployment.yaml`

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: safeai
  labels:
    app: safeai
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
        env:
        - name: DATABASE_PATH
          value: "/app/data/data.db"
        - name: POOL_SIZE
          value: "10"
        volumeMounts:
        - name: data-volume
          mountPath: /app/data
        resources:
          requests:
            memory: "128Mi"
            cpu: "100m"
          limits:
            memory: "256Mi"
            cpu: "200m"
        readinessProbe:
          httpGet:
            path: /health
            port: 8000
          initialDelaySeconds: 10
          periodSeconds: 10
        livenessProbe:
          httpGet:
            path: /health
            port: 8000
          initialDelaySeconds: 30
          periodSeconds: 30
      volumes:
      - name: data-volume
        emptyDir: {}
---
apiVersion: v1
kind: Service
metadata:
  name: safeai-service
spec:
  selector:
    app: safeai
  ports:
  - port: 80
    targetPort: 8000
  type: LoadBalancer
```

### Helm Chart

**File**: `charts/safeai/Chart.yaml`

```yaml
apiVersion: v2
name: safeai
description: Event Seating Reservation System
type: application
version: 1.0.0
appVersion: "1.0.0"
```

**File**: `charts/safeai/values.yaml`

```yaml
replicaCount: 3

image:
  repository: safeai
  tag: latest
  pullPolicy: IfNotPresent

containerPort: 8000

service:
  type: LoadBalancer
  port: 80
  targetPort: 8000

resources:
  limits:
    cpu: 200m
    memory: 256Mi
  requests:
    cpu: 100m
    memory: 128Mi

healthCheck:
  path: /health
  port: 8000
  initialDelaySeconds: 10
  periodSeconds: 10
```

**Deploy**:
```bash
# Add repo and install
helm install safeai ./charts/safeai

# Upgrade
helm upgrade safeai ./charts/safeai

# Uninstall
helm uninstall safeai
```

---

## Production Deployment

### Environment Configuration

**File**: `prod.env`

```bash
# Application settings
DATABASE_PATH=/app/data/data.db
POOL_SIZE=10
HOLD_EXPIRY_MINUTES=5

# Server settings
HOST=0.0.0.0
PORT=8000
WORKERS=4

# Logging
LOG_LEVEL=INFO
```

### Production Docker Compose

**File**: `docker-compose.prod.yml`

```yaml
version: "3.8"

services:
  app:
    build: .
    ports:
      - "8000:8000"
    env_file:
      - prod.env
    volumes:
      - ./data:/app/data
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 10s
    deploy:
      replicas: 3
      resources:
        limits:
          cpus: '2'
          memory: 512M
        reservations:
          cpus: '0.5'
          memory: 128M
    networks:
      - safeai-network
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"

networks:
  safeai-network:
    driver: bridge
```

**Deploy**:
```bash
# Start in production mode
docker-compose -f docker-compose.prod.yml up -d

# View logs
docker-compose -f docker-compose.prod.yml logs -f

# Scale
docker-compose -f docker-compose.prod.yml up --scale app=5
```

### Production Server Options

```bash
# Gunicorn (recommended for production)
gunicorn src.api.main:app \
  --bind 0.0.0.0:8000 \
  --workers 4 \
  --worker-class uvicorn.workers.UvicornWorker \
  --timeout 120 \
  --access-logfile - \
  --error-logfile - \
  --log-level info

# Uvicorn with production settings
uvicorn src.api.main:app \
  --host 0.0.0.0 \
  --port 8000 \
  --workers 4 \
  --loop uvloop \
  --http httptools
```

---

## Cloud Deployment

### AWS ECS

**Task Definition**:

```json
{
  "family": "safeai",
  "containerDefinitions": [{
    "name": "safeai",
    "image": "your-registry/safeai:latest",
    "portMappings": [{
      "containerPort": 8000,
      "hostPort": 8000
    }],
    "environment": [{
      "name": "DATABASE_PATH",
      "value": "/app/data/data.db"
    }],
    "memory": 256,
    "cpu": 100,
    "healthCheck": {
      "command": ["CMD", "curl", "-f", "http://localhost:8000/health"],
      "interval": 30,
      "timeout": 10,
      "retries": 3
    }
  }]
}
```

### Azure Container Instances

```bash
az container create \
  --resource-group safeai-rg \
  --name safeai \
  --image safeai:latest \
  --dns-name-label safeai-$(date +%s) \
  --ports 8000 \
  --environment-variables \
    DATABASE_PATH=/app/data/data.db \
    POOL_SIZE=10
```

### Google Cloud Run

```bash
# Build and push
gcloud builds submit --tag gcr.io/YOUR_PROJECT/safeai:latest

# Deploy
gcloud run deploy safeai \
  --image gcr.io/YOUR_PROJECT/safeai:latest \
  --platform managed \
  --port 8000 \
  --set-env-vars DATABASE_PATH=/app/data/data.db
```

---

## Monitoring and Observability

### Health Checks

```bash
# API health
curl http://localhost:8000/health

# Database connectivity
curl http://localhost:8000/seats/stats

# Check container health
docker inspect --format='{{.State.Health.Status}}' safeai
```

### Logging

**Docker Logs**:
```bash
# All container logs
docker logs -f safeai

# Follow with timestamps
docker logs -f -t safeai

# Last 100 lines
docker logs --tail 100 safeai
```

**Structured Logging** (add to `pyproject.toml`):
```toml
[tool.pytest.ini_options]
addopts = "-v --log-cli-level=INFO"
```

### Metrics

```python
# Export metrics endpoint (add to main.py)
@app.get("/metrics")
async def metrics():
    stats = await get_statistics()
    return {
        "available_seats": stats["available"],
        "held_seats": stats["held"],
        "confirmed_seats": stats["confirmed"],
        "error_rate": get_error_rate(),
        "response_times": get_response_times(),
    }
```

### Prometheus Integration

```yaml
# prometheus.yml
scrape_configs:
  - job_name: 'safeai'
    static_configs:
      - targets: ['localhost:8000']
    metrics_path: /metrics
```

---

## Backup and Recovery

### Database Backup

**SQLite Backup (online)**:
```bash
sqlite3 data.db ".backup 'backup/data-$(date +%Y%m%d).db'"
```

**Automated Backup Script**:
```bash
#!/bin/bash
# backup.sh
BACKUP_DIR="/backups/safeai"
DATE=$(date +%Y%m%d_%H%M%S)
sqlite3 /app/data/database.db ".backup '${BACKUP_DIR}/backup-${DATE}.db'"
```

### Restore

```bash
# Restore from backup
cp backup/data-20240101.db data.db
# Restart container to apply
docker-compose restart app
```

---

## Security

### SSL/TLS

**With Nginx Reverse Proxy**:
```nginx
server {
    listen 443 ssl;
    server_name safeai.example.com;

    ssl_certificate /etc/ssl/certs/safeai.crt;
    ssl_certificate_key /etc/ssl/private/safeai.key;

    location / {
        proxy_pass http://localhost:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

**Docker Compose with SSL**:
```yaml
version: "3.8"

services:
  app:
    build: .
    volumes:
      - ./data:/app/data
      - ./ssl:/etc/ssl/safeai
  nginx:
    image: nginx:alpine
    ports:
      - "443:443"
    volumes:
      - ./nginx.conf:/etc/nginx/nginx.conf:ro
      - ./ssl:/etc/ssl/safeai:ro
    depends_on:
      - app
```

### Environment Variables

```bash
# Never commit secrets
DATABASE_URL=sqlite:////app/data/database.db
SECRET_KEY=your-secret-key-here

# Use .env file (gitignored)
cat .env
DATABASE_URL=sqlite:////app/data/database.db
SECRET_KEY=your-secret-key-here
```

---

## Troubleshooting

### Container Not Starting

```bash
# Check logs
docker logs safeai

# Check status
docker inspect --format='{{.State.Status}}' safeai

# Start with more verbose logging
docker run -e LOG_LEVEL=DEBUG safeai:latest
```

### Health Check Failures

```bash
# Manually test health endpoint
docker exec safeai curl http://localhost:8000/health

# Check database
docker exec safeai sqlite3 /app/data/database.db "SELECT COUNT(*) FROM seats;"
```

### Port Conflicts

```bash
# Find process using port
lsof -i :8000

# Or use different port
docker-compose up -p 8001:8000
```

---

## Performance Tuning

### Connection Pool Size

```bash
# For high concurrency, increase pool size
docker run -e POOL_SIZE=20 safeai:latest
```

### Database Optimization

```python
# Add to migrations
PRAGMA journal_mode=WAL
PRAGMA synchronous=NORMAL
PRAGMA cache_size=10000
PRAGMA temp_store=MEMORY
```

### Uvicorn Worker Configuration

```bash
# More workers for CPU-bound operations
uvicorn src.api.main:app --workers 8

# Use uvloop for faster async
uvicorn src.api.main:app --loop uvloop
```

---

## Updating the Deployment

### Rolling Update (Kubernetes)

```bash
# Update image
kubectl set image deployment/safeai safeai=safeai:latest

# Check rollout status
kubectl rollout status deployment/safeai

# Rollback if needed
kubectl rollout undo deployment/safeai
```

### Docker Compose Rolling Update

```bash
# Pull latest image and restart
docker-compose pull
docker-compose up -d
```

---

## Cost Optimization

### Spot Instances (AWS)

```bash
# Use spot instances for lower cost
aws ec2 request-spot-instances \
  --spot-price "0.05" \
  --instance-count 1 \
  --type "one-time"
```

### Auto-scaling

```yaml
# Kubernetes HPA
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: safeai-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: safeai
  minReplicas: 2
  maxReplicas: 10
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70
```