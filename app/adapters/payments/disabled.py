from app.adapters.payments.base import PaymentProvider, PaymentNotConfigured
class DisabledPaymentProvider(PaymentProvider):
    async def create_invoice(self,user_id,amount_uzs,order_id):
        raise PaymentNotConfigured("UZS payment provider is NOT_CONFIGURED. Merchant credentials and official adapter are required.")
    def verify_webhook(self,body,headers):
        raise PaymentNotConfigured("Webhook signature verifier is NOT_CONFIGURED")
