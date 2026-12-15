"""Persistent-database polling worker: subscription reminders and expiry state."""
import asyncio, logging
from datetime import datetime, timezone, timedelta
from sqlalchemy import select
from app.db import SessionLocal
from app.config import settings
from app.models import Subscription, Plan, User, Project, Notification
from aiogram import Bot

log=logging.getLogger("bekbuilder.worker")
async def run_once(bot):
    now=datetime.now(timezone.utc)
    async with SessionLocal() as session:
        subs=(await session.scalars(select(Subscription).where(Subscription.status=="active"))).all()
        for sub in subs:
            exp=sub.expires_at.replace(tzinfo=timezone.utc) if sub.expires_at.tzinfo is None else sub.expires_at
            user=await session.get(User,sub.user_id); plan=await session.get(Plan,sub.plan_id)
            if not user: continue
            if timedelta(0)<exp-now<=timedelta(days=5):
                key=f"expiry5:{sub.id}:{exp.date().isoformat()}"
                exists=await session.scalar(select(Notification).where(Notification.dedupe_key==key))
                if not exists:
                    projects=(await session.scalars(select(Project).where(Project.owner_id==user.id))).all()
                    usernames=", ".join("@"+(p.bot_username or p.name) for p in projects) or "loyiha yo'q"
                    msg=f"⚠️ BOT HOSTING OGOHLANTIRISH\nEgasi: {'@'+user.username if user.username else user.full_name}\nTarif: {plan.title if plan else '—'}\nTugashiga 5 kundan kam vaqt qoldi.\nBotlar: {usernames}\nDavom ettirish uchun hisobni to'ldiring."
                    session.add(Notification(user_id=user.id,kind="subscription_expiry_5d",dedupe_key=key,payload={"message":msg},status="pending"))
                    try: await bot.send_message(user.telegram_id,msg)
                    except Exception: log.exception("Could not send expiry reminder to %s",user.telegram_id)
                    if settings.main_channel_id:
                        try: await bot.send_message(settings.main_channel_id,msg)
                        except Exception: log.exception("Could not publish expiry reminder")
            elif exp<=now:
                # Mark expired in DB. Running bots are NOT stopped until a configured provider adapter exists.
                sub.status="expired"
        await session.commit()

async def main():
    if not settings.bot_token: raise RuntimeError("BOT_TOKEN required for worker")
    bot=Bot(settings.bot_token)
    while True:
        try: await run_once(bot)
        except Exception: log.exception("Worker loop failed")
        await asyncio.sleep(60)

if __name__=="__main__": asyncio.run(main())
