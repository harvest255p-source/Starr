from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field
from app.db import get_session
from app.api.deps import telegram_user, admin_user
from app.models import User, WalletAccount, WalletLedger, Plan, Template, Project, Deployment, Payment, Subscription, PromoCode, Channel, AuditLog, SMMCategory, SMMService
from app.services.wallet import credit
from app.security import encrypt_secret
from app.config import settings
from app.adapters.payments.disabled import DisabledPaymentProvider
from app.services.deploy import deploy_project, DeployBlocked
from app.adapters.hosting.base import HostingNotConfigured
from datetime import datetime, timezone
from pathlib import Path
import zipfile, shutil
from aiogram import Bot
from app.services.payments import review_manual_payment

router=APIRouter()
class PromoIn(BaseModel):
    code:str
    reward_uzs:int=0
    discount_percent:int=0
    max_uses:int=1
    per_user_limit:int=1
    expires_at:datetime|None=None
    services:list[str]|None=None
class PriceIn(BaseModel): price_uzs:int=Field(gt=0)
class ChannelIn(BaseModel): chat_id:str; url:str; title:str="Kanal"
class PlanUpdateIn(BaseModel): price_uzs:int=Field(gt=0); max_bots:int=Field(ge=1); storage_mb:int=Field(ge=1); log_retention_days:int=Field(ge=1); parallel_deploys:int=Field(ge=1)
class PaymentReviewIn(BaseModel): approve:bool; reason:str=""

@router.get("/me")
async def me(user=Depends(telegram_user),session:AsyncSession=Depends(get_session)):
    row=await session.scalar(select(User).where(User.telegram_id==int(user["id"])))
    if not row: raise HTTPException(404,"User not registered yet; open the bot first")
    wallet=await session.scalar(select(WalletAccount).where(WalletAccount.user_id==row.id))
    projects=(await session.scalars(select(Project).where(Project.owner_id==row.id))).all()
    subs=(await session.scalars(select(Subscription).where(Subscription.user_id==row.id).order_by(Subscription.expires_at.desc()))).all()
    active=next((s for s in subs if s.status=="active" and s.expires_at.replace(tzinfo=timezone.utc)>datetime.now(timezone.utc)),None)
    plan=await session.get(Plan,active.plan_id) if active else None
    return {"telegram_id":row.telegram_id,"username":row.username,"name":row.full_name,"verified":row.is_verified,"balance_uzs":wallet.balance_uzs if wallet else 0,"projects_count":len(projects),"projects":[{"id":p.id,"name":p.name,"username":p.bot_username,"type":p.bot_type,"status":p.status} for p in projects],"plan":plan.code if plan else None,"plan_expires_at":active.expires_at.isoformat() if active else None}

@router.get("/plans")
async def plans(session:AsyncSession=Depends(get_session)):
    rows=(await session.scalars(select(Plan).where(Plan.is_active==True))).all()
    return [{"code":p.code,"title":p.title,"price_uzs":p.price_uzs,"max_bots":p.max_bots,"storage_mb":p.storage_mb,"log_retention_days":p.log_retention_days} for p in rows]

@router.get("/templates")
async def templates(session:AsyncSession=Depends(get_session)):
    rows=(await session.scalars(select(Template).where(Template.is_active==True))).all()
    return [{"id":t.id,"slug":t.slug,"title":t.title,"description":t.description,"price_uzs":t.price_uzs,"version":t.current_version} for t in rows]

@router.get("/wallet/ledger")
async def ledger(user=Depends(telegram_user),session:AsyncSession=Depends(get_session)):
    u=await session.scalar(select(User).where(User.telegram_id==int(user["id"])))
    if not u: raise HTTPException(404,"Open the bot first")
    rows=(await session.scalars(select(WalletLedger).where(WalletLedger.user_id==u.id).order_by(WalletLedger.created_at.desc()).limit(100))).all()
    return [{"id":r.transaction_id,"amount_uzs":r.amount_uzs,"direction":r.direction,"reason":r.reason,"old_balance_uzs":r.old_balance_uzs,"new_balance_uzs":r.new_balance_uzs,"created_at":r.created_at.isoformat()} for r in rows]



@router.post("/projects/{project_id}/source")
async def upload_project_source(project_id:int, file:UploadFile=File(...), user=Depends(telegram_user), session:AsyncSession=Depends(get_session)):
    row=await session.scalar(select(Project).where(Project.id==project_id,Project.owner_id==int(user["id"])))
    if not row: raise HTTPException(404,"Project not found")
    filename=Path(file.filename or "").name
    if not (filename.endswith(".py") or filename.endswith(".zip")):
        raise HTTPException(415,"Only .py and .zip files are accepted")
    content=await file.read(10*1024*1024+1)
    if len(content)>10*1024*1024: raise HTTPException(413,"Maximum upload size is 10 MB")
    base=Path("data/uploads")/str(row.id)
    base.mkdir(parents=True,exist_ok=True)
    target=base/filename
    target.write_bytes(content)
    if filename.endswith(".zip"):
        try:
            with zipfile.ZipFile(target) as archive:
                members=archive.infolist()
                if len(members)>500 or sum(x.file_size for x in members)>50*1024*1024:
                    raise ValueError("Archive limits exceeded")
                for item in members:
                    part=Path(item.filename)
                    if part.is_absolute() or ".." in part.parts:
                        raise ValueError("Unsafe archive path")
                extracted=base/"source"
                if extracted.exists(): shutil.rmtree(extracted)
                extracted.mkdir()
                archive.extractall(extracted)
        except Exception as exc:
            target.unlink(missing_ok=True)
            raise HTTPException(422,detail=f"Invalid ZIP: {exc}")
    row.source_path=str(target.resolve())
    row.status="uploaded"
    await session.commit()
    return {"status":"uploaded","filename":filename,"deploy":"NOT_CONFIGURED_UNTIL_ISOLATED_HOSTING_ADAPTER"}

@router.post("/projects/{project_id}/deploy")
async def deploy(project_id:int,request:Request,user=Depends(telegram_user),session:AsyncSession=Depends(get_session)):
    key=request.headers.get("Idempotency-Key") or f"api-deploy:{int(user['id'])}:{project_id}:{int(datetime.now(timezone.utc).timestamp())}"
    try:
        async with session.begin():
            u=await session.scalar(select(User).where(User.telegram_id==int(user["id"])))
            if not u: raise HTTPException(404,"User not registered")
            item=await deploy_project(session,u.id,project_id,key)
        return {"status":item.status,"deployment_id":item.id}
    except HostingNotConfigured as exc: raise HTTPException(503,detail=str(exc))
    except (DeployBlocked,ValueError) as exc: raise HTTPException(409,detail=str(exc))

@router.get("/admin/overview")
async def admin_overview(admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    users=await session.scalar(select(func.count(User.id))) or 0
    projects=await session.scalar(select(func.count(Project.id))) or 0
    deployments=await session.scalar(select(func.count(Deployment.id))) or 0
    pending=await session.scalar(select(func.count(Payment.id)).where(Payment.status=="pending")) or 0
    return {"users":users,"projects":projects,"deployments":deployments,"pending_payments":pending,"hosting":"NOT_CONFIGURED","payment_provider":"NOT_CONFIGURED"}

@router.get("/admin/users")
async def admin_users(admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    rows=(await session.scalars(select(User).order_by(User.created_at.desc()).limit(200))).all()
    return [{"id":u.id,"telegram_id":u.telegram_id,"username":u.username,"name":u.full_name,"verified":u.is_verified,"blocked":u.is_blocked} for u in rows]

@router.post("/admin/users/{user_id}/block")
async def block_user(user_id:int,admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    async with session.begin():
        u=await session.get(User,user_id)
        if not u: raise HTTPException(404,"User not found")
        u.is_blocked=True
        session.add(AuditLog(actor_telegram_id=int(admin["id"]),action="user.block",target_type="user",target_id=str(user_id),details={}))
    return {"ok":True}

@router.post("/admin/templates/{template_id}/price")
async def set_template_price(template_id:int,body:PriceIn,admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    async with session.begin():
        t=await session.get(Template,template_id)
        if not t: raise HTTPException(404,"Template not found")
        t.price_uzs=body.price_uzs
        session.add(AuditLog(actor_telegram_id=int(admin["id"]),action="template.price",target_type="template",target_id=str(template_id),details={"price_uzs":body.price_uzs}))
    return {"ok":True,"price_uzs":body.price_uzs}

@router.post("/admin/promos")
async def create_promo(body:PromoIn,admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    if body.reward_uzs<0 or not 0<=body.discount_percent<=100 or body.max_uses<1 or body.per_user_limit<1: raise HTTPException(422,"Invalid promo values")
    async with session.begin():
        p=PromoCode(code=body.code.strip().upper(),reward_uzs=body.reward_uzs,discount_percent=body.discount_percent,max_uses=body.max_uses,per_user_limit=body.per_user_limit,expires_at=body.expires_at,services=body.services)
        session.add(p); await session.flush(); promo_id=p.id; promo_code=p.code
        session.add(AuditLog(actor_telegram_id=int(admin["id"]),action="promo.create",target_type="promo",target_id=str(p.id),details={"code":p.code}))
    publish_status="NOT_CONFIGURED"
    if settings.bot_token and settings.main_channel_id:
        bot=Bot(settings.bot_token)
        try:
            await bot.send_message(settings.main_channel_id,f"🏷 Yangi promo kod: {promo_code}\nBonus: {body.reward_uzs:,} UZS\nChegirma: {body.discount_percent}%\nFoydalanish muddati/limiti platformada tekshiriladi.")
            publish_status="PUBLISHED"
        except Exception:
            publish_status="FAILED"
        finally: await bot.session.close()
    return {"id":promo_id,"code":promo_code,"channel_publish":publish_status}

@router.post("/admin/channels")
async def add_channel(body:ChannelIn,admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    if not body.url.startswith("https://t.me/"): raise HTTPException(422,"Channel URL must use https://t.me/")
    if not settings.bot_token: raise HTTPException(503,"BOT_TOKEN is not configured; channel permissions cannot be checked")
    bot=Bot(settings.bot_token)
    try:
        me=await bot.get_me(); member=await bot.get_chat_member(body.chat_id,me.id)
        if member.status not in ("administrator","creator"): raise HTTPException(409,"Bot must be a channel administrator")
        chat=await bot.get_chat(body.chat_id)
        title=chat.title or body.title; chat_id=str(chat.id)
    except HTTPException: raise
    except Exception as exc: raise HTTPException(422,detail=f"Telegram channel verification failed: {exc}")
    finally: await bot.session.close()
    async with session.begin():
        c=await session.scalar(select(Channel).where(Channel.chat_id==chat_id))
        if c: c.url=body.url; c.title=title; c.is_active=True
        else: c=Channel(chat_id=chat_id,url=body.url,title=title,is_active=True); session.add(c)
        await session.flush()
        session.add(AuditLog(actor_telegram_id=int(admin["id"]),action="channel.add",target_type="channel",target_id=str(c.id),details={"chat_id":chat_id}))
    return {"id":c.id,"status":"verified_and_saved"}

@router.post("/admin/smm/categories")
async def add_smm_category(body:dict,admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    name=str(body.get("name","")).strip()
    if not name: raise HTTPException(422,"name required")
    async with session.begin():
        row=SMMCategory(name=name); session.add(row); await session.flush()
        session.add(AuditLog(actor_telegram_id=int(admin["id"]),action="smm.category.add",target_type="category",target_id=str(row.id),details={}))
    return {"id":row.id,"name":name}

@router.post("/admin/smm/services")
async def add_smm_service(body:dict,admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    try:
        category_id=int(body["category_id"]); price=int(body["price_uzs"]); minimum=int(body.get("min_qty",1)); maximum=int(body.get("max_qty",1000)); name=str(body["name"]).strip()
    except Exception: raise HTTPException(422,"Invalid service fields")
    if price<0 or minimum<1 or maximum<minimum: raise HTTPException(422,"Invalid price/quantity range")
    async with session.begin():
        if not await session.get(SMMCategory,category_id): raise HTTPException(404,"Category not found")
        mode=body.get("mode","manual")
        if mode not in ("manual","api"): raise HTTPException(422,"mode must be manual or api")
        enc=encrypt_secret(str(body["api_key"])) if mode=="api" and body.get("api_key") else None
        stored_mode="api_not_configured" if mode=="api" else "manual"
        row=SMMService(category_id=category_id,name=name,description=str(body.get("description","")),price_uzs=price,min_qty=minimum,max_qty=maximum,mode=stored_mode,api_service_id=body.get("api_service_id"),api_config_enc=enc)
        session.add(row); await session.flush()
        session.add(AuditLog(actor_telegram_id=int(admin["id"]),action="smm.service.add",target_type="service",target_id=str(row.id),details={"mode":mode}))
    return {"id":row.id,"status":"created","execution":"NOT_CONFIGURED" if stored_mode=="api_not_configured" else "MANUAL"}

@router.post("/payments/provider/invoice")
async def provider_invoice(user=Depends(telegram_user)):
    try: return await DisabledPaymentProvider().create_invoice(int(user["id"]),0,"unconfigured")
    except Exception as exc: raise HTTPException(503,detail=str(exc))


@router.post("/admin/plans/{code}")
async def update_plan(code:str,body:PlanUpdateIn,admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    async with session.begin():
        p=await session.scalar(select(Plan).where(Plan.code==code.upper()))
        if not p: raise HTTPException(404,"Plan not found")
        p.price_uzs=body.price_uzs; p.max_bots=body.max_bots; p.storage_mb=body.storage_mb; p.log_retention_days=body.log_retention_days; p.parallel_deploys=body.parallel_deploys
        session.add(AuditLog(actor_telegram_id=int(admin["id"]),action="plan.update",target_type="plan",target_id=p.code,details=body.model_dump()))
    return {"ok":True,"code":code.upper()}

@router.get("/admin/payments/pending")
async def pending_payments(admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    rows=(await session.scalars(select(Payment).where(Payment.status=="pending").order_by(Payment.created_at.asc()).limit(200))).all()
    return [{"id":p.id,"user_id":p.user_id,"amount_uzs":p.amount_uzs,"currency":p.currency,"provider":p.provider,"created_at":p.created_at.isoformat()} for p in rows]

@router.post("/admin/payments/{payment_id}/review")
async def review_payment(payment_id:int,body:PaymentReviewIn,admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    try:
        async with session.begin():
            p=await review_manual_payment(session,payment_id,int(admin["id"]),body.approve,body.reason)
            session.add(AuditLog(actor_telegram_id=int(admin["id"]),action="payment.review",target_type="payment",target_id=str(payment_id),details={"approve":body.approve,"status":p.status}))
        return {"id":payment_id,"status":p.status}
    except ValueError as exc: raise HTTPException(409,detail=str(exc))

@router.get("/admin/audit")
async def audit_logs(admin=Depends(admin_user),session:AsyncSession=Depends(get_session)):
    rows=(await session.scalars(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(250))).all()
    return [{"id":r.id,"actor":r.actor_telegram_id,"action":r.action,"target_type":r.target_type,"target_id":r.target_id,"details":r.details,"created_at":r.created_at.isoformat()} for r in rows]
