from django.urls import path
from .views import (
    PayoutCreateView,
    PayoutListView,
    PayoutDetailView,
    MerchantBalanceView,
    MerchantLedgerView,
    MerchantBankAccountsView,
    CreditMerchantView,
)

urlpatterns = [
    # Payout endpoints
    path(
        "merchants/<int:merchant_id>/payouts",
        PayoutCreateView.as_view(),
        name="payout-create",
    ),
    path(
        "merchants/<int:merchant_id>/payouts/list",
        PayoutListView.as_view(),
        name="payout-list",
    ),
    path(
        "merchants/<int:merchant_id>/payouts/<uuid:payout_id>",
        PayoutDetailView.as_view(),
        name="payout-detail",
    ),
    # Balance & ledger
    path(
        "merchants/<int:merchant_id>/balance",
        MerchantBalanceView.as_view(),
        name="merchant-balance",
    ),
    path(
        "merchants/<int:merchant_id>/ledger",
        MerchantLedgerView.as_view(),
        name="merchant-ledger",
    ),
    # Bank accounts
    path(
        "merchants/<int:merchant_id>/bank-accounts",
        MerchantBankAccountsView.as_view(),
        name="merchant-bank-accounts",
    ),
    # Demo: add funds
    path(
        "merchants/<int:merchant_id>/credit",
        CreditMerchantView.as_view(),
        name="merchant-credit",
    ),
]
