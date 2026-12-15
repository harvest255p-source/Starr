# BEKBUILDER ULTIMATE v2

Provider-neutral Telegram bot builder / hosting SaaS foundation. Python 3.11+, aiogram 3, FastAPI, SQLAlchemy 2, Alembic, React + TypeScript.

> **Operational truth:** the source includes a working local application core, database schema, Telegram flows, wallet ledger, manual receipt review, Telegram Stars purchase flow, admin APIs, and five independently runnable template-bot packages. Hosting deployment and external UZS payment-provider charging are intentionally `NOT_CONFIGURED` until the actual provider/merchant API, account, and credentials are supplied. No fake deployment/payment success is generated.

## 1. Important hosting limitation

The current hosting provider has not been identified in the project configuration. Therefore this delivery cannot verify whether the provider allows multiple independent long-running processes, outbound Telegram API access, persistent disk, web ports, background workers, or API-driven deployment. The `DisabledHostingAdapter` refuses deployment rather than pretending it succeeded. Implement `HostingAdapter` for the provider's documented API after its name/docs/credentials are known. Do not try to bypass provider limits. Custom uploaded Python code is **disabled** unless a provider-supported isolation/runtime adapter is implemented and reviewed.

## 2. Requirements

- Python 3.11 or later.
- Persistent writable storage for SQLite, or PostgreSQL + connection URL.
- A Telegram bot token from BotFather.
- Two administrator Telegram IDs in `ADMIN_IDS`.
- Main channel(s): add the bot as an administrator with the required membership-check/post permissions.
- For browser dashboard, run the web app as a Telegram Web App and configure its domain in Telegram.
- For UZS provider payments: a real merchant account, official provider documentation, credentials and a verified HTTPS webhook are required. Manual receipt review is enabled separately.

## 3. Install

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` in the **BEKBUILDER_ULTIMATE root folder**, at the same level as `requirements.txt`. Add your real `BOT_TOKEN` and exactly two `ADMIN_IDS`. Keep `.env` private; it is excluded from Git and from the ZIP archive.

Generate secrets locally:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put the first value in `APP_SECRET`, the second in `ENCRYPTION_KEY`. Do not reuse example values.

## 4. Database and startup

```bash
alembic upgrade head
python -m app.bot.main
```

In a second process (where your host supports a web process):

```bash
uvicorn app.api.main:app --host 0.0.0.0 --port 8000
```

Optional scheduled worker (subscription expiry / five-day notices):

```bash
python -m app.worker
```

For a single-process local test, `AUTO_CREATE_TABLES=true` creates tables on startup. Production should use Alembic migrations and a managed PostgreSQL database when available. Do not use SQLite on ephemeral/non-persistent host storage.

## 5. Admins and access control

`ADMIN_IDS` is the source of truth; both configured IDs receive the same platform-wide admin rights. Bot admin handlers and API admin routes validate the Telegram ID on the server. Web API authentication validates Telegram Web App `initData` HMAC and rejects old or malformed auth data. Do not expose admin endpoints directly to unauthenticated clients.

## 6. Bot features

- `/start`: register, referral attribution, numeric CAPTCHA, then mandatory channel checks.
- Main menu: projects, templates, plans, wallet, profile, referral, promo, support/help. Unverified users are blocked from menu actions; CAPTCHA challenge creation does not reset on repeated `/start` spam.
- `/topup`: submit a manual UZS receipt (photo). Two administrators are notified; only an admin callback can approve/reject it. Approval uses a one-time ledger key.
- `/addchannel <chat_id> <https://t.me/...>`: admin adds a mandatory channel. Bot must be able to call `getChatMember` for reliable checking.
- `/channels`: admin channel list.
- `/admin`: basic admin dashboard.
- Template and plan prices/limits are stored in the database and are admin-editable through API endpoints; initial defaults are seeded on first run.

## 7. Five standalone template bots

Each template is a separately runnable package and uses its own SQLite database file (or its own `DATABASE_URL`) so users/data/configuration are isolated. Configure its own `.env` (or inject variables through the hosting provider):

- `BOT_TOKEN`
- `ADMIN_IDS`
- `DATABASE_URL` (recommended: unique file/DB per project)
- `TEMPLATE_KIND`
- Optional `TEMPLATE_TITLE`

Start examples:

```bash
TEMPLATE_KIND=contest python -m templates.runtime
TEMPLATE_KIND=subgate python -m templates.runtime
TEMPLATE_KIND=smm python -m templates.runtime
TEMPLATE_KIND=referral_stars python -m templates.runtime
TEMPLATE_KIND=stars_shop python -m templates.runtime
# Or use an individual entrypoint, for example:
python -m templates.contest.bot
```

Every instance must have its own unique `TEMPLATE_DB` or `PROJECT_INSTANCE_ID`; reusing a DB path would mix separate bot projects. The modules include contest creation/joining/committed winner selection, channel gate management, manual/API-ready SMM catalogue and order moderation, referral points tracking, and Telegram Stars XTR product purchase processing. Actual delivery/refund must be configured per product. Stars referral points are internal accounting points, **not a promise that Telegram Stars can be transferred to arbitrary users**.

### Template admin commands

- `/admin`, `/addchannel <chat_id> <url>`, `/channels`
- Contest: `/newcontest name | description | YYYY-MM-DD HH:MM UTC | winner_count`, `/pausecontest <id>`, `/resumecontest <id>`, `/draw <contest_id>`; due contests are also auto-drawn by the persistent bot runtime. Set `CONTEST_ANNOUNCEMENT_CHAT_ID` for channel announcements; otherwise the bot attempts private notices to participants. Entry is free; no paid tickets, wagers or stakes are implemented.
- SMM: `/addservice name | description | price_uzs | min | max`, `/orders`, `/complete <order_id>`, `/reject <order_id>`
- Stars shop: `/addproduct stars_amount | title | description`, `/shop`, `/refund <purchase_id>` (refund works only where Telegram's Stars refund method is available and the charge ID is stored)
- Referral Stars: `/refstats` (tracks referrals/reward-points; actual external Stars payout is not simulated).

## 8. Financial invariants

- UZS uses integer so'm; no floating point balance math.
- Wallet changes write an append-only ledger row with unique idempotency key, before/after balances, reason, and transaction ID.
- Conditional SQL updates enforce sufficient funds; unique constraints reject duplicate provider/payment/referral redemption events.
- Receipt screenshots remain `PENDING` until manual review. A screenshot is not provider verification.
- Provider webhook adapter returns `NOT_CONFIGURED` until a provider-specific verifier is implemented with official docs, signature verification, amount/currency checks, and idempotency.
- Stars goods are delivered only after a matching `successful_payment`; pre-checkout validates the pending payload, price and `XTR` currency.

## 9. Hosting adapter contract

Implement `app/adapters/hosting/base.py` for your actual provider. `deploy()`, `stop()`, `restart()`, `status()`, `logs()` must map to documented provider actions and return provider deployment IDs/status. Do not execute user-uploaded Python in the API/bot process. Enable custom deployment only when the provider offers a supported isolated runtime. Docker is not assumed.

## 10. Web panel

`web/` is a React + TypeScript Telegram Web App dashboard. Install/build:

```bash
cd web
npm install
npm run build
```

Set `WEBAPP_URL` to the public HTTPS web app URL. The panel calls `/api/*` and sends `Telegram.WebApp.initData` in `X-Telegram-Init-Data`. The current panel is a functional starter for profile, wallet, plans, templates, projects and admin statistics; remaining administrative workflows can be added through the already-defined API/service layer.

## 11. Backup / restore

`python scripts/db_backup.py` creates a timestamped SQLite backup or a PostgreSQL custom-format dump (`pg_dump` must be installed). Restore is destructive and requires explicit `CONFIRM_RESTORE=YES`; make another backup first. For PostgreSQL, install `pg_restore` from the matching PostgreSQL client tools.

## 12. Tests

```bash
pytest -q
```

The included tests cover wallet idempotency/insufficient funds, referral attribution/reward uniqueness, admin allow-list checks, and Stars payment validation. Tests use an isolated temporary SQLite database. Run `python -m compileall app templates` for syntax/import compilation.

## 13. Security checklist before public launch

1. Replace all secrets and keep `.env` outside version control.
2. Use HTTPS, secure host settings, PostgreSQL, database backups, and disk quotas.
3. Set a real provider adapter and test deployments in a staging account.
4. Set merchant credentials only after the official provider contract is active.
5. Configure webhook allow-list/signature validation and replay prevention.
6. Set Telegram bot admin permissions minimally.
7. Set per-user/per-IP rate limits at the reverse proxy and app level.
8. Add log rotation and do not log bot tokens, API keys, or receipt contents.
9. Test migration, backup restore and provider failure/retry paths before production.

## Known NOT CONFIGURED items

- Provider-specific multi-process deployment/monitoring/log streaming: waiting for hosting provider name, official API docs, and credentials.
- Custom Python uploads: disabled until isolated execution support exists.
- Real UZS payment provider: waiting for real merchant credentials and provider adapter.
- Public HTTPS Web App: requires your domain/hosting configuration.
- Real automatic channel announcements: requires bot admin/post permission and configured channel IDs.

This is a source-code delivery, not a claim that an unprovided hosting account, bot token, merchant account, or domain has been connected or production-tested.

## Yangilanish (tuzatishlar)
- `.env` ichida `PAYMENT_CARD` va `PAYMENT_CARD_HOLDER` to'ldirilishi shart, aks holda hisob to'ldirish yopiq.
- Shablon xarididan keyin bot tokeni yuborilsa, loyiha yaratiladi (deploy hali ulanmagan).
- Stars Shop: `/setdelivery ID matn`, `/delproduct ID`.
- Hali yo'q: hosting deploy, to'lov provayderi, custom yuklash, real-time, to'liq web admin, avto-yangilash, yangiliklar, murojaat tizimi.


## Repair patch notes (v3 audit)

- `/promo create CODE BONUS_UZS DISCOUNT LIMIT USER_LIMIT` is available to either configured admin. Users redeem with `/promo CODE`.
- `.py` and `.zip` project sources can be uploaded with `/upload PROJECT_ID`; source archives are stored under `data/uploads/` and are **not executed** by the platform process.
- The Web API accepts `POST /api/projects/{project_id}/source` as multipart `file` upload using Telegram WebApp authentication.
- Promo API creation now accepts `expires_at` and optional `services`.
- Manual payment review now uses a conditional status transition and credits the wallet in the same database transaction.
- Existing installations must run `alembic upgrade head` to add `projects.source_path`.

Important limitations remain: the included hosting adapter is deliberately disabled until a real provider and documented API credentials are configured. Uploaded arbitrary code cannot safely be launched without an isolated runtime (for example a provider-managed container/sandbox). The template bots share a runtime engine; their full advertised feature parity is not yet independently verified. A created promo discount is recorded as a discount offer; it is not automatically applied to every unrelated purchase flow.
