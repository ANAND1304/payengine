#!/usr/bin/env bash
# setup.sh — Bootstrap PayEngine locally (no Docker)
set -e

echo "=== PayEngine Local Setup ==="

# ── Backend ──────────────────────────────────────────────────────────────────
cd "$(dirname "$0")/backend"

echo "▶ Installing Python dependencies…"
pip install -r requirements.txt --quiet

echo "▶ Setting environment variables (edit as needed)…"
export DATABASE_URL="${DATABASE_URL:-postgresql://payout_user:payout_secret@localhost:5432/payout_db}"
export REDIS_URL="${REDIS_URL:-redis://localhost:6379/0}"
export DJANGO_SECRET_KEY="${DJANGO_SECRET_KEY:-dev-secret-key-change-in-prod}"
export DEBUG=True
export ALLOWED_HOSTS="localhost,127.0.0.1"
export CORS_ALLOWED_ORIGINS="http://localhost:3000,http://127.0.0.1:3000"

echo "▶ Running migrations…"
python manage.py migrate --run-syncdb

echo "▶ Creating superuser (admin/admin) for Django admin…"
python manage.py shell -c "
from django.contrib.auth import get_user_model
U = get_user_model()
if not U.objects.filter(username='admin').exists():
    U.objects.create_superuser('admin','admin@example.com','admin')
    print('Superuser created: admin/admin')
else:
    print('Superuser already exists')
"

echo "▶ Seeding demo data…"
python manage.py seed_data

echo ""
echo "=== Starting services ==="
echo ""
echo "Start these in separate terminals:"
echo ""
echo "  1. Django server:"
echo "     cd backend && python manage.py runserver"
echo ""
echo "  2. Celery worker:"
echo "     cd backend && celery -A payout_engine worker --loglevel=info"
echo ""
echo "  3. Celery beat (periodic tasks):"
echo "     cd backend && celery -A payout_engine beat --loglevel=info"
echo ""
echo "  4. Frontend (open in browser):"
echo "     open frontend/public/index.html"
echo "     # OR serve it:"
echo "     cd frontend/public && python -m http.server 3000"
echo ""
echo "  5. Run tests:"
echo "     cd backend && python manage.py test payouts.tests --verbosity=2"
echo ""
echo "=== Endpoints ==="
echo "  Dashboard : http://localhost:3000 (or open index.html directly)"
echo "  API       : http://localhost:8000/api/v1/"
echo "  Admin     : http://localhost:8000/admin/  (admin/admin)"
echo ""
