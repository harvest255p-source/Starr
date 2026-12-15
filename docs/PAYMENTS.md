# Payment integration status

## Manual UZS receipt review

The central bot accepts a UZS amount, stores a pending payment request, records Telegram receipt file identifiers and sends the receipt to both configured administrators. The wallet is credited only inside the administrator approval transaction and uses a unique ledger key. A repeated approval is rejected. Screenshot review is manual and is not proof of provider settlement.

## UZS provider

The UZS provider adapter is intentionally disabled. To integrate Click/Payme/another provider, use that provider's official merchant contract and documentation, validate webhook HMAC/signature, merchant/order ID, currency, amount, payment state and event idempotency, persist provider transaction IDs, and test refund/reversal cases. Do not use screenshots as webhook substitutes.

## Telegram Stars

The independent Stars Shop profile uses `XTR`, one labeled price, a pending order payload, pre-checkout validation, `successful_payment` matching, and the Telegram charge ID for later refund calls. Delivery only follows a matching successful payment. Run a Stars test environment before real sales.

Digital goods/services in Telegram are expected to use Telegram Stars. Consult Telegram's current official payment documentation before launch: https://core.telegram.org/bots/payments-stars
