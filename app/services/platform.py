from sqlalchemy import select, func
from app.models import User, Plan, Template, WalletAccount, Subscription, Project
from app.config import settings

DEFAULT_TEMPLATES=[
 ("contest","Konkurs bot","Konkurslar, qatnashish, kanal tekshiruvi va audit qilinadigan g'olib tanlash",15000),
 ("subgate","Majburiy obuna bot","Ko'p kanalli obuna nazorati va statistika",12000),
 ("smm","SMM bot","Moslashuvchan xizmat katalogi va manual buyurtma boshqaruvi",25000),
 ("referral_stars","Referral Stars bot","Referral hisoboti va ichki mukofot ballari",18000),
 ("stars_shop","Telegram Stars Shop","XTR invoice va raqamli mahsulot savdosi",20000),
]

async def seed_defaults(session):
    for code,title,desc,price in [("ORDINARY","Ordinary", "1 faol bot",10000),("PRO","Pro","5 faol bot",20000)]:
        row=await session.scalar(select(Plan).where(Plan.code==code))
        if not row:
            ispro=code=="PRO"
            session.add(Plan(code=code,title=title,price_uzs=price,max_bots=settings.hosting_max_bots_pro if ispro else settings.hosting_max_bots_ordinary,storage_mb=settings.hosting_storage_mb_pro if ispro else settings.hosting_storage_mb_ordinary,log_retention_days=settings.hosting_log_retention_days_pro if ispro else settings.hosting_log_retention_days_ordinary,parallel_deploys=2 if ispro else 1))
    for slug,title,description,price in DEFAULT_TEMPLATES:
        row=await session.scalar(select(Template).where(Template.slug==slug))
        if not row: session.add(Template(slug=slug,title=title,description=description,price_uzs=price,current_version="1.0.0",is_active=True))
    await session.flush()

async def register_user(session,telegram_id:int,username:str|None,full_name:str):
    user=await session.scalar(select(User).where(User.telegram_id==telegram_id))
    if user:
        user.username=username; user.full_name=full_name
        return user,False
    user=User(telegram_id=telegram_id,username=username,full_name=full_name)
    session.add(user); await session.flush()
    session.add(WalletAccount(user_id=user.id,balance_uzs=0))
    await session.flush()
    return user,True
