import importlib.util
import pytest
pytestmark = pytest.mark.skipif(importlib.util.find_spec("aiosqlite") is None, reason="Install requirements.txt to run async SQLite tests")
import pytest
from sqlalchemy import select
from app.models import User,WalletAccount,Referral
from app.services.referrals import attach_referral,reward_verified_referral

@pytest.mark.asyncio
async def test_referral_reward_only_once(session):
    inviter=User(telegram_id=201,full_name="inviter",is_verified=True);invitee=User(telegram_id=202,full_name="invitee",is_verified=False)
    session.add_all([inviter,invitee]);await session.flush();session.add(WalletAccount(user_id=inviter.id,balance_uzs=0));await session.flush()
    await attach_referral(session,invitee,inviter.telegram_id)
    assert await reward_verified_referral(session,invitee,500) is None
    invitee.is_verified=True
    r=await reward_verified_referral(session,invitee,500)
    assert r.amount_uzs==500
    assert await reward_verified_referral(session,invitee,500) is None
    ref=await session.scalar(select(Referral).where(Referral.invitee_id==invitee.id))
    assert ref.status=="rewarded"
