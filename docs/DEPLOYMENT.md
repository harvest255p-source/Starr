# Deployment guide

1. Ask the current host's support/docs whether it explicitly permits more than one persistent long-running process and a public HTTP service.
2. Create a persistent data volume. If the host deletes local files after restart, do not use SQLite on that host.
3. Configure `.env`, install `requirements.txt`, run `alembic upgrade head`.
4. Start `python -m app.bot.main` as the bot process.
5. If allowed, start `uvicorn app.api.main:app --host 0.0.0.0 --port $PORT`.
6. If allowed, start `python -m app.worker`.
7. Deploy `web/` build output and configure Telegram Web App URL. Same-origin `/api` proxying is recommended.
8. Do not switch `HOSTING_PROVIDER` or `PAYMENT_PROVIDER` to an arbitrary text value and assume this enables integrations; the adapter must exist and be tested in source.

Without the hosting provider name/API, multi-process support and persistent storage remain unverified.
