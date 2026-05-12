"""
API Views for the payout engine.
"""

import logging
import uuid

from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response

from .models import Merchant, Payout, LedgerEntry
from .serializers import (
    CreatePayoutSerializer,
    PayoutSerializer,
    MerchantBalanceSerializer,
    LedgerEntrySerializer,
    BankAccountSerializer,
)
from .services import (
    PayoutService,
    InsufficientFundsError,
    InvalidBankAccountError,
    IdempotencyConflictError,
)

logger = logging.getLogger(__name__)


def get_idempotency_key(request):
    """
    Read Idempotency-Key from request headers.
    Django converts headers to META with HTTP_ prefix and uppercased.
    'Idempotency-Key' → 'HTTP_IDEMPOTENCY_KEY'
    """
    return (
        request.META.get("HTTP_IDEMPOTENCY_KEY") or
        request.META.get("HTTP_IDEMPOTENCY-KEY") or
        request.headers.get("Idempotency-Key") or
        request.headers.get("idempotency-key") or
        ""
    )


def get_merchant_or_404(merchant_id):
    try:
        return Merchant.objects.get(pk=merchant_id)
    except Merchant.DoesNotExist:
        return None


class PayoutCreateView(APIView):
    """POST /api/v1/merchants/{merchant_id}/payouts"""

    def post(self, request, merchant_id):
        merchant = get_merchant_or_404(merchant_id)
        if not merchant:
            return Response({"error": "Merchant not found."}, status=404)

        # Read idempotency key
        idempotency_key = get_idempotency_key(request)
        logger.debug("Idempotency-Key received: '%s'", idempotency_key)

        if not idempotency_key:
            return Response(
                {"error": "Idempotency-Key header is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validate it is a UUID
        try:
            uuid.UUID(str(idempotency_key))
        except ValueError:
            return Response(
                {"error": "Idempotency-Key must be a valid UUID."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validate request body
        serializer = CreatePayoutSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            response_body = PayoutService.create_payout(
                merchant=merchant,
                amount_paise=serializer.validated_data["amount_paise"],
                bank_account_id=serializer.validated_data["bank_account_id"],
                idempotency_key=idempotency_key,
            )
            return Response(response_body, status=status.HTTP_201_CREATED)

        except IdempotencyConflictError as e:
            return Response({"error": str(e)}, status=status.HTTP_409_CONFLICT)
        except InsufficientFundsError as e:
            return Response({"error": str(e)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except InvalidBankAccountError as e:
            return Response({"error": str(e)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except Exception as e:
            logger.exception("Unexpected error in PayoutCreateView: %s", e)
            return Response({"error": "Internal server error."}, status=500)


class PayoutListView(APIView):
    """GET /api/v1/merchants/{merchant_id}/payouts/list"""

    def get(self, request, merchant_id):
        merchant = get_merchant_or_404(merchant_id)
        if not merchant:
            return Response({"error": "Merchant not found."}, status=404)
        payouts = Payout.objects.filter(merchant=merchant).order_by("-created_at")[:50]
        return Response({"payouts": PayoutSerializer(payouts, many=True).data})


class PayoutDetailView(APIView):
    """GET /api/v1/merchants/{merchant_id}/payouts/{payout_id}"""

    def get(self, request, merchant_id, payout_id):
        merchant = get_merchant_or_404(merchant_id)
        if not merchant:
            return Response({"error": "Merchant not found."}, status=404)
        try:
            payout = Payout.objects.get(pk=payout_id, merchant=merchant)
        except Payout.DoesNotExist:
            return Response({"error": "Payout not found."}, status=404)
        return Response(PayoutSerializer(payout).data)


class MerchantBalanceView(APIView):
    """GET /api/v1/merchants/{merchant_id}/balance"""

    def get(self, request, merchant_id):
        merchant = get_merchant_or_404(merchant_id)
        if not merchant:
            return Response({"error": "Merchant not found."}, status=404)
        balance = merchant.get_balance()
        balance["merchant_id"] = merchant.id
        return Response(MerchantBalanceSerializer(balance).data)


class MerchantLedgerView(APIView):
    """GET /api/v1/merchants/{merchant_id}/ledger"""

    def get(self, request, merchant_id):
        merchant = get_merchant_or_404(merchant_id)
        if not merchant:
            return Response({"error": "Merchant not found."}, status=404)
        entries = LedgerEntry.objects.filter(merchant=merchant).order_by("-created_at")[:100]
        return Response({"entries": LedgerEntrySerializer(entries, many=True).data})


class MerchantBankAccountsView(APIView):
    """GET /api/v1/merchants/{merchant_id}/bank-accounts"""

    def get(self, request, merchant_id):
        merchant = get_merchant_or_404(merchant_id)
        if not merchant:
            return Response({"error": "Merchant not found."}, status=404)
        accounts = merchant.bank_accounts.filter(is_active=True)
        return Response({"bank_accounts": BankAccountSerializer(accounts, many=True).data})


class CreditMerchantView(APIView):
    """POST /api/v1/merchants/{merchant_id}/credit"""

    def post(self, request, merchant_id):
        merchant = get_merchant_or_404(merchant_id)
        if not merchant:
            return Response({"error": "Merchant not found."}, status=404)
        amount = request.data.get("amount_paise")
        if not amount or not isinstance(amount, int) or amount <= 0:
            return Response({"error": "amount_paise must be a positive integer."}, status=400)
        description = request.data.get("description", "Manual credit")
        PayoutService.credit_merchant(merchant, amount, description)
        return Response({"message": "Credit successful.", "balance": merchant.get_balance()})