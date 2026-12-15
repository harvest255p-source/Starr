from datetime import datetime, timezone
from sqlalchemy import select, update
from app.models import Payment, PaymentReceipt, User
from app.services.wallet import credit

async def create_manual_payment(session,user_id:int,amount_uzs:int):
    if amount_uzs<1000 or amount_uzs>10_000_000: raise ValueError("Amount must be from 1,000 to 10,000,000 UZS")
    row=Payment(user_id=user_id,amount_uzs=amount_uzs,provider="manual",idempotency_key=f"manual:{user_id}:{datetime.now(timezone.utc).timestamp()}",status="awaiting_receipt")
    session.add(row); await session.flush(); return row

async def attach_receipt(session,payment_id:int,file_id:str,file_unique_id:str):
    exists=await session.scalar(select(PaymentReceipt).where(PaymentReceipt.file_unique_id==file_unique_id))
    if exists: raise ValueError("This receipt image was already submitted")
    payment=await session.get(Payment,payment_id)
    if not payment or payment.status not in ("awaiting_receipt","pending"): raise ValueError("Payment is not awaiting a receipt")
    receipt=PaymentReceipt(payment_id=payment.id,telegram_file_id=file_id,file_unique_id=file_unique_id)
    payment.status="pending"; session.add(receipt); await session.flush(); return payment,receipt

async def review_manual_payment(session,payment_id:int,admin_id:int,approve:bool,reason:str=""):
    payment=await session.scalar(select(Payment).where(Payment.id==payment_id).with_for_update())
    if not payment: raise ValueError("Payment not found")
    if payment.status!="pending": raise ValueError("Payment already reviewed or receipt missing")
    # Conditional state transition prevents two admins from approving the same
    # receipt in parallel. The wallet credit is in the same DB transaction.
    now=datetime.now(timezone.utc)
    result=await session.execute(update(Payment).where(Payment.id==payment_id,Payment.status=="pending").values(
        reviewed_by=admin_id,reviewed_at=now,status="succeeded" if approve else "rejected",
        reject_reason=None if approve else reason[:500]
    ).returning(Payment.id))
    if result.scalar_one_or_none() is None:
        raise ValueError("Payment already reviewed")
    if approve:
        await credit(session,payment.user_id,payment.amount_uzs,"Manual receipt approved",f"payment:{payment.id}:credit")
    await session.flush()
    await session.refresh(payment)
    return payment
