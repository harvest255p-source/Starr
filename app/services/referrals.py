from sqlalchemy import select
from app.models import User, Referral, ReferralReward
from app.services.wallet import credit

async def attach_referral(session, invitee: User, inviter_telegram_id: int):
    if invitee.telegram_id==inviter_telegram_id or invitee.referred_by_id is not None: return None
    inviter=await session.scalar(select(User).where(User.telegram_id==inviter_telegram_id))
    if not inviter: return None
    invitee.referred_by_id=inviter.id
    ref=Referral(inviter_id=inviter.id,invitee_id=invitee.id,status="pending")
    session.add(ref); await session.flush()
    return ref

async def reward_verified_referral(session, invitee: User, amount_uzs: int=500):
    if not invitee.is_verified or not invitee.referred_by_id: return None
    ref=await session.scalar(select(Referral).where(Referral.invitee_id==invitee.id))
    if not ref or ref.status=="rewarded": return None
    ledger=await credit(session,ref.inviter_id,amount_uzs,"Referral registration bonus",f"referral:{ref.id}:reward")
    ref.status="rewarded"
    reward=ReferralReward(referral_id=ref.id,inviter_id=ref.inviter_id,amount_uzs=amount_uzs,ledger_id=ledger.id)
    session.add(reward); await session.flush()
    return reward
