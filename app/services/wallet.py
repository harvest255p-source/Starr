import uuid
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from app.models import WalletAccount, WalletLedger

class InsufficientFunds(Exception): pass

async def ensure_wallet(session, user_id: int):
    wallet=await session.scalar(select(WalletAccount).where(WalletAccount.user_id==user_id))
    if wallet: return wallet
    # Isolate the create race in a SAVEPOINT; never roll back the caller's
    # surrounding payment/referral transaction.
    try:
        async with session.begin_nested():
            wallet=WalletAccount(user_id=user_id,balance_uzs=0)
            session.add(wallet)
            await session.flush()
        return wallet
    except IntegrityError:
        return await session.scalar(select(WalletAccount).where(WalletAccount.user_id==user_id))

async def credit(session, user_id: int, amount: int, reason: str, idempotency_key: str):
    if not isinstance(amount,int) or amount<=0: raise ValueError("amount must be positive integer UZS")
    existing=await session.scalar(select(WalletLedger).where(WalletLedger.idempotency_key==idempotency_key))
    if existing: return existing
    await ensure_wallet(session,user_id)
    result=await session.execute(update(WalletAccount).where(WalletAccount.user_id==user_id).values(balance_uzs=WalletAccount.balance_uzs+amount).returning(WalletAccount.balance_uzs))
    new_balance=result.scalar_one()
    row=WalletLedger(transaction_id=str(uuid.uuid4()),idempotency_key=idempotency_key,user_id=user_id,amount_uzs=amount,old_balance_uzs=new_balance-amount,new_balance_uzs=new_balance,direction="credit",reason=reason)
    session.add(row)
    await session.flush()
    return row

async def debit(session, user_id: int, amount: int, reason: str, idempotency_key: str):
    if not isinstance(amount,int) or amount<=0: raise ValueError("amount must be positive integer UZS")
    existing=await session.scalar(select(WalletLedger).where(WalletLedger.idempotency_key==idempotency_key))
    if existing: return existing
    await ensure_wallet(session,user_id)
    result=await session.execute(update(WalletAccount).where(WalletAccount.user_id==user_id,WalletAccount.balance_uzs>=amount).values(balance_uzs=WalletAccount.balance_uzs-amount).returning(WalletAccount.balance_uzs))
    new_balance=result.scalar_one_or_none()
    if new_balance is None: raise InsufficientFunds("Wallet balance is insufficient")
    row=WalletLedger(transaction_id=str(uuid.uuid4()),idempotency_key=idempotency_key,user_id=user_id,amount_uzs=amount,old_balance_uzs=new_balance+amount,new_balance_uzs=new_balance,direction="debit",reason=reason)
    session.add(row)
    await session.flush()
    return row
