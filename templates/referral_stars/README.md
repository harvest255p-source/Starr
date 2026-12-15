# Referral Stars bot template

Set these variables for this project instance: `BOT_TOKEN`, `ADMIN_IDS` (exactly two IDs), and either a unique `TEMPLATE_DB` path or a unique `PROJECT_INSTANCE_ID`. Each instance needs its own persistent database file.

Run: `python -m templates.referral_stars.bot`

The independent runtime is shared at `templates/runtime.py`; behavior is selected using the 'referral_stars' profile.
