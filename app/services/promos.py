from datetime import datetime, timezone
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from app.models import PromoCode, PromoRedemption
from app.services.wallet import credit

async def redeem_promo(session, user, code: str, service: str | None = None):
    normalized = (code or "").strip().upper()
    if not normalized or len(normalized) > 48:
        raise ValueError("Promo kod formati noto'g'ri")
    promo = await session.scalar(select(PromoCode).where(PromoCode.code == normalized, PromoCode.is_active.is_(True)))
    if not promo:
        raise ValueError("Promo kod topilmadi yoki faol emas")
    now = datetime.now(timezone.utc)
    if promo.expires_at:
        expiry = promo.expires_at.replace(tzinfo=timezone.utc) if promo.expires_at.tzinfo is None else promo.expires_at
        if expiry <= now:
            raise ValueError("Promo kod muddati tugagan")
    if promo.services and service and service not in promo.services:
        raise ValueError("Bu promo ushbu xizmatga tegishli emas")
    uses = await session.scalar(select(func.count(PromoRedemption.id)).where(PromoRedemption.promo_id == promo.id)) or 0
    user_uses = await session.scalar(select(func.count(PromoRedemption.id)).where(PromoRedemption.promo_id == promo.id, PromoRedemption.user_id == user.id)) or 0
    if uses >= promo.max_uses or user_uses >= promo.per_user_limit:
        raise ValueError("Promo koddan foydalanish limiti tugagan")
    session.add(PromoRedemption(promo_id=promo.id, user_id=user.id, use_number=user_uses + 1))
    try:
        await session.flush()
    except IntegrityError as exc:
        raise ValueError("Promo kod allaqachon ishlatilgan yoki limit tugagan") from exc
    if promo.reward_uzs:
        await credit(session, user.id, promo.reward_uzs, "Promo bonus", f"promo:{promo.id}:user:{user.id}:{user_uses + 1}")
    return {"reward_uzs": promo.reward_uzs, "discount_percent": promo.discount_percent, "promo_id": promo.id, "code": promo.code}
