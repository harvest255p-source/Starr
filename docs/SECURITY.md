# Security model and production checklist

- Keep `.env` out of the ZIP, Git, logs and screenshots.
- Keep exactly two administrator Telegram IDs in `ADMIN_IDS`; all admin routes re-check the ID server-side.
- Web App requests must include valid unexpired Telegram `initData`; never trust a client-supplied role.
- Bot tokens and SMM API keys are encrypted at rest. Set a stable `ENCRYPTION_KEY`; losing it means encrypted tokens cannot be decrypted.
- UZS amounts are integers. No float is used for wallet arithmetic.
- Wallet ledger rows have unique transaction and idempotency identifiers.
- Provider payment and deployment adapters are fail-closed by default.
- Custom Python upload/execute is not implemented and must remain disabled absent supported isolation.
- Contest template is free-entry promotional drawing only; no paid tickets, wagers or stakes.
- SMM services must be lawful and consent-based. Do not offer spam, fake engagement, credential collection, account compromise or evasion. API mode is visibly `NOT_CONFIGURED` until a real adapter is added.
- Configure rate limits at proxy/app layer, HTTPS, backups, retention, least-privilege BotFather rights and monitored logs before production.
- Live payment collection and merchant accounts require appropriate adult/guardian involvement and compliance with local rules where applicable.
