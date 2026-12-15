from fastapi import Header, HTTPException, Depends
from app.security import verify_telegram_init_data, is_admin
from app.config import settings
from app.db import get_session
from sqlalchemy.ext.asyncio import AsyncSession

async def telegram_user(x_telegram_init_data:str=Header(default="")):
    try: return verify_telegram_init_data(x_telegram_init_data,settings.bot_token)
    except Exception as exc: raise HTTPException(status_code=401,detail="Telegram Web App authentication failed") from exc

async def admin_user(user=Depends(telegram_user)):
    if not is_admin(int(user["id"])): raise HTTPException(status_code=403,detail="Admin access required")
    return user

SessionDep=Depends(get_session)
