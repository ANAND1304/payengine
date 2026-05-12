# PayEngine — Merchant Settlement System

A production-grade Fintech Payout Engine similar to Razorpay's 
merchant settlement system.

## Tech Stack
- **Backend:** Django + Django REST Framework
- **Database:** PostgreSQL (SQLite for dev)
- **Queue:** Celery + Redis
- **Frontend:** HTML + Tailwind CSS + Vanilla JavaScript

## Core Features
- Immutable ledger system (no stored balance)
- SELECT FOR UPDATE concurrency handling
- Idempotency (no duplicate payouts)
- State machine for payout lifecycle
- All amounts in paise (no floats)
- Background job processing with retry logic

## How to Run

### 1. Install dependencies
pip install -r requirements.txt

### 2. Set environment variables
set DJANGO_SECRET_KEY=your-secret-key
set DEBUG=True
set ALLOWED_HOSTS=localhost,127.0.0.1

### 3. Run migrations
python manage.py migrate

### 4. Seed demo data
python manage.py seed_data

### 5. Start server
python manage.py runserver

### 6. Open dashboard
Open frontend/public/index.html in browser
OR serve it: python -m http.server 5500

## API Endpoints
- POST /api/v1/merchants/{id}/payouts
- GET  /api/v1/merchants/{id}/balance
- GET  /api/v1/merchants/{id}/payouts/list
- GET  /api/v1/merchants/{id}/ledger
- POST /api/v1/merchants/{id}/credit

## System Design
- Ledger balance = SUM(credits) - SUM(debits) via DB query
- SELECT FOR UPDATE prevents race conditions
- Idempotency-Key header prevents duplicate payouts
- Celery processes payouts: 70% success, 20% fail, 10% stuck
- Exponential backoff retry: 30s, 60s, 120s, max 3 attempts