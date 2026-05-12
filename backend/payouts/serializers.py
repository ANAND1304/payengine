from rest_framework import serializers
from .models import Payout, BankAccount, Merchant, LedgerEntry


class BankAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = BankAccount
        fields = ["id", "account_number", "ifsc_code", "account_holder_name", "is_active"]


class PayoutSerializer(serializers.ModelSerializer):
    bank_account = BankAccountSerializer(read_only=True)

    class Meta:
        model = Payout
        fields = [
            "id",
            "merchant_id",
            "bank_account",
            "amount_paise",
            "status",
            "failure_reason",
            "attempt_count",
            "created_at",
            "updated_at",
        ]


class CreatePayoutSerializer(serializers.Serializer):
    amount_paise = serializers.IntegerField(min_value=1)
    bank_account_id = serializers.IntegerField()

    def validate_amount_paise(self, value):
        if value <= 0:
            raise serializers.ValidationError("Amount must be positive.")
        return value


class MerchantBalanceSerializer(serializers.Serializer):
    merchant_id = serializers.IntegerField()
    available_paise = serializers.IntegerField()
    held_paise = serializers.IntegerField()
    total_paise = serializers.IntegerField()
    available_inr = serializers.SerializerMethodField()
    held_inr = serializers.SerializerMethodField()

    def get_available_inr(self, obj):
        return obj["available_paise"] / 100

    def get_held_inr(self, obj):
        return obj["held_paise"] / 100


class LedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerEntry
        fields = ["id", "entry_type", "amount_paise", "description", "created_at"]
