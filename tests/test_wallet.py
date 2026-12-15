import importlib.util
import pytest
pytestmark = pytest.mark.skipif(importlib.util.find_spec("aiosqlite") is None, reason="Install requirements.txt to run async SQLite tests")
import pytest
from sqlalchemy import select
from app.models import User,WalletAccount,WalletLedger
from app.services.wallet import credit,debit,InsufficientFunds

@pytest.mark.asyncio
async def test_wallet_credit_debit_and_idempotency(session):
    u=User(telegram_id=101,full_name="test",is_verified=True);session.add(u);await session.flush();session.add(WalletAccount(user_id=u.id,balance_uzs=0));await session.flush()
    a=await credit(session,u.id,5000,"test topup","test:credit:1")
    b=await credit(session,u.id,5000,"test topup","test:credit:1")
    assert a.id==b.id
    await debit(session,u.id,1200,"test debit","test:debit:1")
    w=await session.scalar(select(WalletAccount).where(WalletAccount.user_id==u.id))
    assert w.balance_uzs==3800
    with pytest.raises(InsufficientFunds): await debit(session,u.id,99999,"bad","test:debit:2")

@pytest.mark.asyncio
async def test_wallet_ledger_has_before_after(session):
    u=User(telegram_id=102,full_name="test");session.add(u);await session.flush();session.add(WalletAccount(user_id=u.id,balance_uzs=0));await session.flush()
    row=await credit(session,u.id,700,"bonus","bonus:1")
    assert (row.old_balance_uzs,row.new_balance_uzs,row.amount_uzs)==(0,700,700)
