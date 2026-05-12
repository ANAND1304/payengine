"""
Management command to seed demo data.
Usage: python manage.py seed_data
"""

from django.core.management.base import BaseCommand
from payouts.models import Merchant, BankAccount
from payouts.services import PayoutService


class Command(BaseCommand):
    help = "Seed demo merchant, bank account, and initial balance"

    def handle(self, *args, **options):
        merchant, created = Merchant.objects.get_or_create(
            email="demo@merchant.com",
            defaults={"name": "Demo Merchant Co."},
        )
        if created:
            self.stdout.write(f"Created merchant: {merchant.id}")
        else:
            self.stdout.write(f"Merchant already exists: {merchant.id}")

        bank_account, _ = BankAccount.objects.get_or_create(
            merchant=merchant,
            account_number="1234567890",
            defaults={
                "ifsc_code": "HDFC0001234",
                "account_holder_name": "Demo Merchant Co.",
                "is_active": True,
            },
        )
        self.stdout.write(f"Bank account: {bank_account.id}")

        # Credit initial funds: ₹10,000 = 1,000,000 paise
        PayoutService.credit_merchant(
            merchant,
            amount_paise=1_000_000,
            description="Initial demo credit",
        )
        self.stdout.write(f"Credited ₹10,000 to merchant {merchant.id}")

        balance = merchant.get_balance()
        self.stdout.write(
            self.style.SUCCESS(
                f"\nSeed complete!\n"
                f"  Merchant ID : {merchant.id}\n"
                f"  Bank Acct ID: {bank_account.id}\n"
                f"  Balance     : ₹{balance['available_paise']/100:.2f} available\n"
            )
        )
