# Architecture map

- `app/bot/`: central aiogram bot; CAPTCHA, mandatory membership, referrals, manual receipt review, plans and template purchase.
- `app/api/`: FastAPI endpoints. Browser calls are authenticated using Telegram Web App `initData` HMAC. Admin routes are checked on the server against the exact two IDs in `ADMIN_IDS`.
- `app/models.py`: relational schema, unique constraints, foreign keys and integer UZS accounting.
- `app/services/wallet.py`: conditional wallet credit/debit and unique ledger idempotency.
- `app/adapters/`: hosting/payment/SMM contracts. Disabled adapters fail closed.
- `templates/`: five independent profile entrypoints. Each template instance must have a unique persistent database path.
- `web/`: React + TypeScript Telegram Web App frontend.
- `app/worker.py`: persistent DB poller for five-day subscription notices and expiry status.

The bot, API and worker are separate processes. Run them only on a host that explicitly permits those processes and persistent storage.
