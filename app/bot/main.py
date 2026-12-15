import asyncio, logging, secrets, hashlib, zipfile, shutil
from pathlib import Path
from datetime import datetime, timezone, timedelta
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton, LabeledPrice
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from app.config import settings
from app.db import SessionLocal, engine
from app.models import Base, User, CaptchaSession, Channel, Payment, PaymentReceipt, Plan, Subscription, Template, TemplatePurchase, Project, Admin, AuditLog, WalletAccount, Referral
from app.services.platform import seed_defaults, register_user
from app.services.referrals import attach_referral, reward_verified_referral
from app.services.payments import create_manual_payment, attach_receipt, review_manual_payment
from app.services.wallet import debit, InsufficientFunds
from app.security import encrypt_secret, is_admin
from app.adapters.hosting.disabled import get_hosting_adapter
from app.adapters.hosting.base import HostingNotConfigured

logging.basicConfig(level=getattr(logging,settings.log_level.upper(),logging.INFO))
log=logging.getLogger("bekbuilder.bot")
router=Router()

main_menu=ReplyKeyboardMarkup(keyboard=[
 [KeyboardButton(text="🤖 Bot yaratish"),KeyboardButton(text="📦 Botlarim")],
 [KeyboardButton(text="🛍 Shablonlar"),KeyboardButton(text="💎 Tariflar")],
 [KeyboardButton(text="💰 Hisob to'ldirish"),KeyboardButton(text="👤 Shaxsiy kabinet")],
 [KeyboardButton(text="🎁 Referal"),KeyboardButton(text="🏷 Promo kod")],
 [KeyboardButton(text="📚 Qo'llanma"),KeyboardButton(text="✉️ Murojaat")]
],resize_keyboard=True)

async def new_captcha(session,user_id:int,telegram_id:int,bot:Bot):
    now=datetime.now(timezone.utc)
    previous=await session.scalar(select(CaptchaSession).where(CaptchaSession.user_id==user_id,CaptchaSession.completed==False).order_by(CaptchaSession.id.desc()))
    if previous:
        exp=previous.expires_at.replace(tzinfo=timezone.utc) if previous.expires_at.tzinfo is None else previous.expires_at
        if exp>now and previous.attempts<settings.captcha_max_attempts:
            return None  # An active challenge already exists; do not reset attempts by spamming /start.
        previous.completed=True
    code=str(secrets.randbelow(90000)+10000)
    row=CaptchaSession(user_id=user_id,code_hash=hashlib.sha256(f"{telegram_id}:{code}".encode()).hexdigest(),expires_at=now+timedelta(seconds=settings.captcha_ttl_seconds),attempts=0,completed=False)
    session.add(row); await session.flush()
    return code

async def active_channels(session):
    return (await session.scalars(select(Channel).where(Channel.is_active==True))).all()

async def check_memberships(bot:Bot,telegram_id:int,channels):
    missing=[]
    for ch in channels:
        try:
            member=await bot.get_chat_member(ch.chat_id,telegram_id)
            if member.status in ("left","kicked"): missing.append(ch)
        except Exception:
            missing.append(ch)
    return missing

async def show_channel_gate(message_or_callback,bot,channels):
    if not channels:
        return False
    buttons=[[InlineKeyboardButton(text=f"➕ {ch.title}",url=ch.url)] for ch in channels]
    buttons.append([InlineKeyboardButton(text="✅ Obunani tekshirish",callback_data="gate:check")])
    text="Davom etish uchun quyidagi kanallarga obuna bo'ling, so'ng tekshirish tugmasini bosing."
    if isinstance(message_or_callback,Message): await message_or_callback.answer(text,reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    else: await message_or_callback.message.answer(text,reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    return True

async def finish_registration(message:Message,bot:Bot,user:User):
    async with SessionLocal() as session:
        dbuser=await session.get(User,user.id)
        channels=await active_channels(session)
        missing=await check_memberships(bot,message.from_user.id,channels)
        if missing:
            await show_channel_gate(message,bot,missing); return
        dbuser.is_verified=True
        await reward_verified_referral(session,dbuser,settings.referral_bonus_uzs)
        await session.commit()
    await message.answer("✅ Tasdiqlash muvaffaqiyatli! BEKBUILDER'ga xush kelibsiz.",reply_markup=main_menu)

@router.message(CommandStart())
async def start_handler(message:Message,bot:Bot):
    args=(message.text or "").split(maxsplit=1)
    ref_arg=args[1] if len(args)>1 else ""
    async with SessionLocal() as session:
        user,isnew=await register_user(session,message.from_user.id,message.from_user.username,message.from_user.full_name)
        if isnew and ref_arg.startswith("ref_") and ref_arg[4:].isdigit():
            await attach_referral(session,user,int(ref_arg[4:]))
        if user.is_blocked:
            await message.answer("Hisobingiz bloklangan. Qo'llab-quvvatlash xizmatiga murojaat qiling."); return
        if user.is_verified:
            await message.answer("Asosiy menyu:",reply_markup=main_menu); return
        if user.captcha_verified:
            channels=await active_channels(session)
            missing=await check_memberships(bot,message.from_user.id,channels)
            if not missing:
                user.is_verified=True
                await reward_verified_referral(session,user,settings.referral_bonus_uzs)
                await session.commit()
                await message.answer("✅ Tasdiqlash yakunlandi.",reply_markup=main_menu)
                return
            await session.commit()
            await show_channel_gate(message,bot,missing)
            return
        code=await new_captcha(session,user.id,message.from_user.id,bot)
        await session.commit()
    if code is None:
        await message.answer("CAPTCHA kodi allaqachon yuborilgan. Oldingi xabardagi kodni kiriting yoki amal qilish muddati tugashini kuting.")
    else:
        await message.answer(f"🤖 BEKBUILDER ULTIMATE\n\nInson ekaningizni tasdiqlang. Quyidagi raqamni aynan kiriting:\n\n`{code}`\n\nKod {settings.captcha_ttl_seconds} soniya amal qiladi.",parse_mode="Markdown")

@router.callback_query(F.data=="gate:check")
async def gate_check(call:CallbackQuery,bot:Bot):
    async with SessionLocal() as session:
        user=await session.scalar(select(User).where(User.telegram_id==call.from_user.id))
        if not user: await call.answer("Avval /start bosing",show_alert=True); return
        channels=await active_channels(session)
        missing=await check_memberships(bot,call.from_user.id,channels)
        if missing:
            await call.answer("Hali barcha kanallarga obuna bo'lmadingiz",show_alert=True)
            await show_channel_gate(call,bot,missing); return
        if not user.captcha_verified:
            await call.answer("Avval CAPTCHA bajaring",show_alert=True); return
        user.is_verified=True
        await reward_verified_referral(session,user,settings.referral_bonus_uzs)
        await session.commit()
    await call.answer("Tasdiqlandi")
    await call.message.answer("✅ Barcha tekshiruvlar yakunlandi.",reply_markup=main_menu)

@router.message(Command("topup"))
async def topup_command(message:Message):
    async with SessionLocal() as session:
        user=await session.scalar(select(User).where(User.telegram_id==message.from_user.id))
        if not user or not user.is_verified: await message.answer("Avval /start orqali tasdiqlashdan o'ting."); return
        if not settings.payment_card: await message.answer("To'lov rekvizitlari hali sozlanmagan. Administratorga murojaat qiling."); return
        user.pending_action="topup_amount"; await session.commit()
    await message.answer("Hisobni to'ldirish summasini so'mda kiriting (1 000 – 10 000 000 UZS).\nChekni faqat to'lovni haqiqatan bajarganingizdan keyin yuboring.")

@router.message(Command("promo"))
async def promo_command(message:Message):
    parts=(message.text or "").split(maxsplit=1)
    if len(parts)>=2 and parts[1].lower() in {"create", "yarat"}:
        if not is_admin(message.from_user.id):
            await message.answer("Ruxsat yo'q."); return
        if len(parts)!=7:
            await message.answer("Format: /promo create KOD BONUS_UZS CHEGIRMA LIMIT USER_LIMIT")
            return
        try:
            code=parts[2].strip().upper(); bonus=int(parts[3]); discount=int(parts[4]); limit=int(parts[5]); per_user=int(parts[6])
            if not code or bonus<0 or not 0<=discount<=100 or limit<1 or per_user<1: raise ValueError()
            from app.models import PromoCode
            async with SessionLocal() as session:
                async with session.begin():
                    row=PromoCode(code=code,reward_uzs=bonus,discount_percent=discount,max_uses=limit,per_user_limit=per_user,is_active=True)
                    session.add(row); await session.flush()
                    session.add(AuditLog(actor_telegram_id=message.from_user.id,action="promo.create",target_type="promo",target_id=str(row.id),details={"code":code}))
            publish="NOT_CONFIGURED"
            if settings.bot_token and settings.main_channel_id:
                pubbot=Bot(settings.bot_token)
                try:
                    await pubbot.send_message(settings.main_channel_id, f"Promo: {code} | Bonus: {bonus} UZS | Chegirma: {discount}%")
                    publish="PUBLISHED"
                except Exception: publish="FAILED"
                finally: await pubbot.session.close()
            await message.answer(f"Promo yaratildi: {code}. Kanal: {publish}")
        except IntegrityError:
            await message.answer("Bu promo kod mavjud.")
        except Exception:
            await message.answer("Promo ma'lumotlari noto'g'ri.")
        return
    if len(parts)<2: await message.answer("Foydalanish: /promo KOD"); return
    from app.services.promos import redeem_promo
    async with SessionLocal() as session:
        user=await session.scalar(select(User).where(User.telegram_id==message.from_user.id))
        if not user or not user.is_verified: await message.answer("Avval verifikatsiyadan o'ting."); return
        try:
            result=await redeem_promo(session,user,parts[1].strip())
            await session.commit()
        except Exception as exc:
            await session.rollback()
            await message.answer(f"Promo qo'llanmadi: {exc}"); return
    await message.answer(f"✅ Promo qo'llandi. Bonus: {result['reward_uzs']:,} UZS" if result['reward_uzs'] else f"✅ Promo kod qabul qilindi. Chegirma: {result['discount_percent']}%")

@router.message(F.photo)
async def receipt_photo(message:Message,bot:Bot):
    async with SessionLocal() as session:
        user=await session.scalar(select(User).where(User.telegram_id==message.from_user.id))
        if not user or user.pending_action!="topup_receipt" or not user.pending_amount:
            return
        payment_id=user.pending_amount
        try: payment,_=await attach_receipt(session,payment_id,message.photo[-1].file_id,message.photo[-1].file_unique_id)
        except Exception as exc: await message.answer(str(exc)); return
        user.pending_action=None; user.pending_amount=None
        await session.commit()
        receipt=await session.scalar(select(PaymentReceipt).where(PaymentReceipt.payment_id==payment.id))
        uname=f"@{user.username}" if user.username else "(username yo'q)"
    kb=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Tasdiqlash",callback_data=f"payment:approve:{payment.id}"),InlineKeyboardButton(text="❌ Rad etish",callback_data=f"payment:reject:{payment.id}")]])
    for admin_id in settings.admin_id_list:
        try:
            await bot.send_photo(admin_id,receipt.telegram_file_id,caption=f"Yangi to'lov cheki\nID: {payment.id}\nUser: {uname}\nTelegram ID: {message.from_user.id}\nSumma: {payment.amount_uzs:,} UZS\nHolat: PENDING",reply_markup=kb)
        except Exception: log.exception("Could not notify admin %s",admin_id)
    await message.answer("✅ Chek yuborildi. Ikkala administrator ko'rib chiqishi uchun navbatga qo'yildi. Tasdiqlanmaguncha balansga mablag' qo'shilmaydi.")



@router.message(F.document)
async def handle_document_upload(message:Message,bot:Bot):
    doc=message.document
    if not doc or not doc.file_name or not (doc.file_name.endswith(".py") or doc.file_name.endswith(".zip")):
        return
    if doc.file_size and doc.file_size > 10*1024*1024:
        await message.answer("Fayl hajmi 10 MB dan oshmasligi kerak."); return
    async with SessionLocal() as session:
        user=await session.scalar(select(User).where(User.telegram_id==message.from_user.id))
        if not user or not user.is_verified or not (user.pending_action or "").startswith("upload_source:"):
            await message.answer("Avval /upload PROJECT_ID buyrug'ini yuboring."); return
        project_id=int(user.pending_action.split(":",1)[1])
        project=await session.scalar(select(Project).where(Project.id==project_id,Project.owner_id==user.id))
        if not project:
            await message.answer("Loyiha topilmadi."); return
        base=Path("data/uploads")/str(project.id); base.mkdir(parents=True,exist_ok=True)
        filename=Path(doc.file_name).name; target=base/filename
        try:
            tgfile=await bot.get_file(doc.file_id)
            await bot.download_file(tgfile.file_path,destination=target)
            if filename.endswith(".zip"):
                with zipfile.ZipFile(target) as archive:
                    members=archive.infolist()
                    if len(members)>500 or sum(x.file_size for x in members)>50*1024*1024:
                        raise ValueError("ZIP hajmi yoki fayllar soni limitdan oshdi")
                    for item in members:
                        part=Path(item.filename)
                        if part.is_absolute() or ".." in part.parts:
                            raise ValueError("ZIP ichida xavfli yo'l mavjud")
                    extract=base/"source"
                    if extract.exists(): shutil.rmtree(extract)
                    extract.mkdir()
                    archive.extractall(extract)
            project.source_path=str(target.resolve()); project.status="uploaded"
            user.pending_action=None; user.pending_amount=None
            await session.commit()
        except Exception as exc:
            await session.rollback()
            await message.answer(f"Yuklash xatosi: {str(exc)[:180]}"); return
    await message.answer("Kod fayli saqlandi. Hosting adapter NOT_CONFIGURED; kod serverda ishga tushirilmadi.")



@router.message(F.document)
async def receipt_pdf_document(message:Message,bot:Bot):
    doc=message.document
    if not doc or not (doc.mime_type=="application/pdf" or (doc.file_name or "").lower().endswith(".pdf")):
        return
    async with SessionLocal() as session:
        user=await session.scalar(select(User).where(User.telegram_id==message.from_user.id))
        if not user or user.pending_action!="topup_receipt" or not user.pending_amount:
            return
        try:
            payment,_=await attach_receipt(session,user.pending_amount,doc.file_id,doc.file_unique_id)
        except Exception as exc:
            await message.answer(str(exc)); return
        user.pending_action=None; user.pending_amount=None
        await session.commit()
        receipt=await session.scalar(select(PaymentReceipt).where(PaymentReceipt.payment_id==payment.id))
        uname=f"@{user.username}" if user.username else "(username yo'q)"
    kb=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Tasdiqlash",callback_data=f"payment:approve:{payment.id}"),InlineKeyboardButton(text="❌ Rad etish",callback_data=f"payment:reject:{payment.id}")]])
    for admin_id in settings.admin_id_list:
        try:
            await bot.send_document(admin_id,receipt.telegram_file_id,caption=f"Yangi to'lov cheki\\nID: {payment.id}\\nUser: {uname}\\nTelegram ID: {message.from_user.id}\\nSumma: {payment.amount_uzs:,} UZS\\nHolat: PENDING",reply_markup=kb)
        except Exception: log.exception("Could not notify admin %s",admin_id)
    await message.answer("Chek PDF ko'rinishida qabul qilindi. Admin tasdig'ini kuting.")

@router.callback_query(F.data.startswith("payment:"))
async def payment_review(call:CallbackQuery,bot:Bot):
    if not is_admin(call.from_user.id): await call.answer("Ruxsat yo'q",show_alert=True); return
    _,action,pid=call.data.split(":")
    try:
        async with SessionLocal() as session:
            async with session.begin():
                payment=await review_manual_payment(session,int(pid),call.from_user.id,action=="approve", "Admin rejected")
            user=await session.get(User,payment.user_id)
        await bot.send_message(user.telegram_id,"✅ To'lovingiz tasdiqlandi, balans to'ldirildi." if action=="approve" else "❌ To'lov chekingiz rad etildi. Qo'shimcha ma'lumot uchun murojaat qiling.")
        await call.message.edit_caption((call.message.caption or "")+f"\n\nNatija: {payment.status} | Admin: {call.from_user.id}",reply_markup=None)
        await call.answer("Bajarildi")
    except Exception as exc: await call.answer(str(exc)[:180],show_alert=True)

@router.message()
async def text_router(message:Message,bot:Bot):
    text=(message.text or "").strip()
    # Earlier catch-all handler must delegate these admin commands explicitly.
    if text.startswith("/addchannel"):
        await add_channel_cmd(message,bot); return
    if text.startswith("/channels"):
        await channels_cmd(message); return
    async with SessionLocal() as session:
        user=await session.scalar(select(User).where(User.telegram_id==message.from_user.id))
        if not user: return
        if user.is_blocked: await message.answer("Hisob bloklangan."); return
        if not user.is_verified:
            if user.captcha_verified:
                channels=await active_channels(session)
                missing=await check_memberships(bot,message.from_user.id,channels)
                if missing:
                    await session.commit(); await show_channel_gate(message,bot,missing); return
                user.is_verified=True
                await reward_verified_referral(session,user,settings.referral_bonus_uzs)
                await session.commit()
                await message.answer("✅ Tasdiqlash yakunlandi.",reply_markup=main_menu)
                return
            captcha=await session.scalar(select(CaptchaSession).where(CaptchaSession.user_id==user.id,CaptchaSession.completed==False).order_by(CaptchaSession.id.desc()))
            if not captcha:
                code=await new_captcha(session,user.id,message.from_user.id,bot); await session.commit()
                await message.answer(f"Yangi CAPTCHA kodi: `{code}`",parse_mode="Markdown"); return
            now=datetime.now(timezone.utc)
            expires=captcha.expires_at.replace(tzinfo=timezone.utc) if captcha.expires_at.tzinfo is None else captcha.expires_at
            if now>expires or captcha.attempts>=settings.captcha_max_attempts:
                captcha.completed=True
                code=await new_captcha(session,user.id,message.from_user.id,bot); await session.commit()
                await message.answer(f"CAPTCHA muddati tugadi yoki urinish limiti tugadi. Yangi kod: `{code}`",parse_mode="Markdown"); return
            digest=hashlib.sha256(f"{message.from_user.id}:{text}".encode()).hexdigest()
            captcha.attempts+=1
            if secrets.compare_digest(digest,captcha.code_hash):
                captcha.completed=True; user.captcha_verified=True
                channels=await active_channels(session)
                missing=await check_memberships(bot,message.from_user.id,channels)
                if not missing:
                    user.is_verified=True
                    await reward_verified_referral(session,user,settings.referral_bonus_uzs)
                await session.commit()
                if missing: await show_channel_gate(message,bot,missing)
                else: await message.answer("✅ Tasdiqlandi. Xush kelibsiz!",reply_markup=main_menu)
                return
            await session.commit(); await message.answer("❌ Kod noto'g'ri. Qayta kiriting."); return
        menu={b.text for r in main_menu.keyboard for b in r}
        if text in menu or text.startswith("/"):
            user.pending_action=None; user.pending_amount=None; await session.commit()
        if user.pending_action=="topup_amount":
            try: amount=int(text.replace(" ",""))
            except ValueError: await message.answer("Summani faqat raqamda kiriting."); return
            try: payment=await create_manual_payment(session,user.id,amount)
            except ValueError as exc: await message.answer(str(exc)); return
            user.pending_action="topup_receipt"; user.pending_amount=payment.id
            await session.commit()
            await message.answer(f"To'lov so'rovi #{payment.id} yaratildi. {amount:,} UZS ni quyidagi kartaga o'tkazing:\n{settings.payment_card} ({settings.payment_card_holder})\nSo'ng chek rasmini yuboring. Chek admin tekshiruvidan o'tadi.")
            return
        if (user.pending_action or "").startswith(("create_project_token","tpl:")):
            # Remove the incoming token message from chat history where Telegram allows it.
            try: await message.delete()
            except Exception: pass
            # Validate token against Telegram API; never log or echo it.
            try:
                temp=Bot(text); me=await temp.get_me(); await temp.session.close()
            except Exception:
                await message.answer("Bot tokeni tekshiruvdan o'tmadi. BotFather bergan tokenni qayta yuboring."); return
            tpl=await session.get(Template,int(user.pending_action[4:])) if user.pending_action.startswith("tpl:") else None
            project=Project(template_id=tpl.id if tpl else None,owner_id=user.id,name=me.first_name,bot_username=me.username,bot_token_enc=encrypt_secret(text),bot_type=tpl.slug if tpl else "custom",status="draft")
            session.add(project); user.pending_action=None; await session.commit()
            await message.answer(f"✅ @{me.username} loyihasi ro'yxatga olindi. Deploy holati: NOT_CONFIGURED — hosting adapter hali ulanmagan. Hech qanday mablag' yechilmadi.")
            return
    # Main menu actions
    if text=="🤖 Bot yaratish":
        async with SessionLocal() as s:
            u=await s.scalar(select(User).where(User.telegram_id==message.from_user.id)); u.pending_action="create_project_token"; await s.commit()
        await message.answer("Yaratmoqchi bo'lgan Telegram bot tokenini yuboring. Token maxfiy saqlanadi; uni hech kimga yubormang. Avval botni BotFather orqali yarating.")
    elif text=="📦 Botlarim":
        async with SessionLocal() as s:
            u=await s.scalar(select(User).where(User.telegram_id==message.from_user.id)); rows=(await s.scalars(select(Project).where(Project.owner_id==u.id))).all()
        await message.answer("\n".join([f"#{p.id} {p.name} (@{p.bot_username or '—'}) — {p.status}" for p in rows]) or "Hozircha loyihalar yo'q.")
    elif text=="🛍 Shablonlar":
        async with SessionLocal() as s: rows=(await s.scalars(select(Template).where(Template.is_active==True))).all()
        kb=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{t.title} — {t.price_uzs:,} UZS",callback_data=f"template:buy:{t.id}")] for t in rows])
        await message.answer("Pullik shablonlar. Xarid bir martalik; hosting uchun faol tarif ham kerak.",reply_markup=kb)
    elif text=="💎 Tariflar":
        async with SessionLocal() as s: rows=(await s.scalars(select(Plan).where(Plan.is_active==True))).all()
        kb=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"{p.title} — {p.price_uzs:,} UZS / oy",callback_data=f"plan:buy:{p.code}")] for p in rows])
        await message.answer("Tarif 30 kunlik. Xarid balansingizdan amalga oshiriladi.",reply_markup=kb)
    elif text=="💰 Hisob to'ldirish": await topup_command(message)
    elif text=="👤 Shaxsiy kabinet":
        async with SessionLocal() as s:
            u=await s.scalar(select(User).where(User.telegram_id==message.from_user.id)); w=await s.scalar(select(WalletAccount).where(WalletAccount.user_id==u.id)); projects=await s.scalar(select(func.count(Project.id)).where(Project.owner_id==u.id)); sub=await s.scalar(select(Subscription).where(Subscription.user_id==u.id,Subscription.status=="active").order_by(Subscription.expires_at.desc()))
        await message.answer(f"👤 {u.full_name}\nID: {u.telegram_id}\nBalans: {(w.balance_uzs if w else 0):,} UZS\nLoyihalar: {projects}\nTarif ID: {sub.plan_id if sub else 'Faol emas'}\nReferal: https://t.me/{(await bot.get_me()).username}?start=ref_{u.telegram_id}")
    elif text=="🎁 Referal":
        me=await bot.get_me()
        async with SessionLocal() as s:
            u=await s.scalar(select(User).where(User.telegram_id==message.from_user.id))
            total=await s.scalar(select(func.count(Referral.id)).where(Referral.inviter_id==u.id)) or 0
            rewarded=await s.scalar(select(func.count(Referral.id)).where(Referral.inviter_id==u.id,Referral.status=="rewarded")) or 0
            earned=rewarded*settings.referral_bonus_uzs
        await message.answer(f"Referal havolangiz:\nhttps://t.me/{me.username}?start=ref_{message.from_user.id}\nTaklif qilingan: {total}\nTasdiqlangan: {rewarded}\nIshlangan bonus: {earned:,} UZS\nBonus faqat CAPTCHA va majburiy obunani yakunlagan yangi foydalanuvchi uchun beriladi.")
    elif text=="🏷 Promo kod": await message.answer("Promo kodni /promo KOD ko'rinishida yuboring.")
    elif text=="📚 Qo'llanma": await message.answer("1) CAPTCHA bajaring. 2) Kanallarga obuna bo'ling. 3) Balansni chek yuborib to'ldiring. 4) Tarif va shablonni xarid qiling. 5) Bot loyihangizni yarating. Deploy hosting adapter ulangandan keyin yoqiladi.")
    elif text=="✉️ Murojaat": await message.answer("Yordam uchun administratorga yozing.")
    elif text.startswith("/admin") and is_admin(message.from_user.id):
        async with SessionLocal() as s:
            n=await s.scalar(select(func.count(User.id))) or 0; p=await s.scalar(select(func.count(Project.id))) or 0; pending=await s.scalar(select(func.count(Payment.id)).where(Payment.status=="pending")) or 0
        await message.answer(f"ADMIN PANEL\nUsers: {n}\nProjects: {p}\nPending payments: {pending}\nHosting: NOT_CONFIGURED\nProvider payments: NOT_CONFIGURED\n\n/addchannel <chat_id> <url>\n/channels")

@router.callback_query(F.data.startswith("template:buy:"))
async def template_buy(call:CallbackQuery):
    if not await require_verified(call): return
    tid=int(call.data.rsplit(":",1)[1])
    try:
        async with SessionLocal() as s:
            async with s.begin():
                user=await s.scalar(select(User).where(User.telegram_id==call.from_user.id))
                t=await s.get(Template,tid)
                if not t or not t.is_active: raise ValueError("Template unavailable")
                existing=await s.scalar(select(TemplatePurchase).where(TemplatePurchase.user_id==user.id,TemplatePurchase.template_id==t.id,TemplatePurchase.version==t.current_version))
                user.pending_action=f"tpl:{t.id}"; user.pending_amount=None
                if not existing:
                    await debit(s,user.id,t.price_uzs,"Template purchase",f"template:{user.id}:{t.id}:{t.current_version}")
                    s.add(TemplatePurchase(user_id=user.id,template_id=t.id,version=t.current_version,amount_uzs=t.price_uzs))
                    s.add(AuditLog(actor_telegram_id=call.from_user.id,action="template.purchase",target_type="template",target_id=str(t.id),details={"version":t.current_version,"amount":t.price_uzs}))
        await call.answer("Shablon sizniki",show_alert=True)
        await call.message.answer("Loyiha yaratish uchun BotFather bergan bot tokenini yuboring.")
    except (ValueError,InsufficientFunds) as exc: await call.answer(str(exc),show_alert=True)

async def require_verified(call:CallbackQuery):
    async with SessionLocal() as s:
        u=await s.scalar(select(User).where(User.telegram_id==call.from_user.id))
        if not u or not u.is_verified: await call.answer("Avval /start va tekshiruvdan o'ting",show_alert=True); return False
    return True

@router.callback_query(F.data.startswith("plan:buy:"))
async def plan_buy(call:CallbackQuery):
    if not await require_verified(call): return
    code=call.data.rsplit(":",1)[1]
    try:
        async with SessionLocal() as s:
            async with s.begin():
                u=await s.scalar(select(User).where(User.telegram_id==call.from_user.id)); p=await s.scalar(select(Plan).where(Plan.code==code,Plan.is_active==True))
                if not p: raise ValueError("Plan unavailable")
                purchase_key=f"subscription:{u.id}:{p.id}:{call.message.message_id}"
                exists=await s.scalar(select(Subscription).where(Subscription.idempotency_key==purchase_key))
                if exists: raise ValueError("Ushbu tarif xaridi avval qayd etilgan")
                await debit(s,u.id,p.price_uzs,f"{p.code} 30-day subscription",purchase_key+":debit")
                sub=Subscription(user_id=u.id,plan_id=p.id,status="active",started_at=datetime.now(timezone.utc),expires_at=datetime.now(timezone.utc)+timedelta(days=30),amount_paid_uzs=p.price_uzs,idempotency_key=purchase_key,renewal_opt_in=False)
                s.add(sub)
                s.add(AuditLog(actor_telegram_id=call.from_user.id,action="subscription.purchase",target_type="plan",target_id=code,details={"price":p.price_uzs}))
        await call.answer("Tarif 30 kunga faollashtirildi",show_alert=True)
    except IntegrityError: await call.answer("Bu xarid allaqachon bajarilgan",show_alert=True)
    except (ValueError,InsufficientFunds) as exc: await call.answer(str(exc),show_alert=True)



@router.message(Command("upload"))
async def upload_project_command(message:Message):
    parts=(message.text or "").split()
    if len(parts)!=2 or not parts[1].isdigit():
        await message.answer("Foydalanish: /upload PROJECT_ID"); return
    async with SessionLocal() as session:
        user=await session.scalar(select(User).where(User.telegram_id==message.from_user.id))
        if not user or not user.is_verified:
            await message.answer("Avval verifikatsiyadan o'ting."); return
        project=await session.scalar(select(Project).where(Project.id==int(parts[1]),Project.owner_id==user.id))
        if not project:
            await message.answer("Loyiha topilmadi."); return
        user.pending_action=f"upload_source:{project.id}"; await session.commit()
    await message.answer("Loyiha uchun .py yoki .zip fayl yuboring. Maksimal hajm 10 MB.")

@router.message(Command("addchannel"))
async def add_channel_cmd(message:Message,bot:Bot):
    if not is_admin(message.from_user.id): return
    parts=(message.text or "").split(maxsplit=2)
    if len(parts)<3: await message.answer("/addchannel <chat_id yoki @username> <https://t.me/...>"); return
    chat_id,url=parts[1],parts[2]
    try:
        me=await bot.get_me(); botmember=await bot.get_chat_member(chat_id,me.id)
        if botmember.status not in ("administrator","creator"): raise ValueError("Bot kanalda admin emas")
        chat=await bot.get_chat(chat_id)
        async with SessionLocal() as s:
            old=await s.scalar(select(Channel).where(Channel.chat_id==str(chat.id)))
            if old: old.url=url; old.title=chat.title or "Kanal"; old.is_active=True
            else: s.add(Channel(chat_id=str(chat.id),url=url,title=chat.title or "Kanal",is_active=True))
            await s.commit()
        await message.answer("✅ Kanal qo'shildi va bot admin huquqi tekshirildi.")
    except Exception as exc: await message.answer(f"Kanal ulanmagan: {exc}")

@router.message(Command("channels"))
async def channels_cmd(message:Message):
    if not is_admin(message.from_user.id): return
    async with SessionLocal() as s: rows=await active_channels(s)
    await message.answer("\n".join([f"{c.chat_id} — {c.title} — {c.url}" for c in rows]) or "Kanallar yo'q.")

async def main():
    if not settings.bot_token: raise RuntimeError("BOT_TOKEN is empty; set it in .env")
    if len(settings.admin_id_list)!=2: raise RuntimeError("Exactly two ADMIN_IDS are required")
    if settings.auto_create_tables:
        async with engine.begin() as conn: await conn.run_sync(Base.metadata.create_all)
    async with SessionLocal() as s:
        async with s.begin():
            await seed_defaults(s)
            for admin_id in settings.admin_id_list:
                if not await s.scalar(select(Admin).where(Admin.telegram_id==admin_id)):
                    s.add(Admin(telegram_id=admin_id,role="owner"))
    bot=Bot(settings.bot_token); dp=Dispatcher(); dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=False)
    log.info("BEKBUILDER bot polling started")
    await dp.start_polling(bot,allowed_updates=dp.resolve_used_update_types())

if __name__=="__main__": asyncio.run(main())
