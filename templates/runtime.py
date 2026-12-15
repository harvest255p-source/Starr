"""Independent single-tenant template bot runtime. Each deployment must get its own env and DB."""
import asyncio, os, sqlite3, logging, secrets, hashlib, random, csv, io, json
from datetime import datetime, timezone
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, BufferedInputFile
from aiogram.exceptions import TelegramBadRequest

logging.basicConfig(level=os.getenv("LOG_LEVEL","INFO"))
log=logging.getLogger("bekbuilder.template")
KIND=os.getenv("TEMPLATE_KIND","").strip().lower()
VALID={"contest","subgate","smm","referral_stars","stars_shop"}
TOKEN=os.getenv("BOT_TOKEN","")
ADMIN_IDS={int(x.strip()) for x in os.getenv("ADMIN_IDS","").split(",") if x.strip().isdigit()}
DB_URL=os.getenv("DATABASE_URL", "")
if DB_URL.startswith("sqlite+aiosqlite:///") or DB_URL.startswith("sqlite:///"): DB_PATH=DB_URL.split("///",1)[1]
elif DB_URL:
    raise RuntimeError("Standalone template runtime currently supports SQLite only. Use unique TEMPLATE_DB/PROJECT_INSTANCE_ID, or implement a tested PostgreSQL runtime adapter.")
else: DB_PATH=os.getenv("TEMPLATE_DB",f"data/{KIND or 'template'}_{os.getenv('PROJECT_INSTANCE_ID','UNCONFIGURED')}.db")
os.makedirs(os.path.dirname(DB_PATH) or ".",exist_ok=True)

def db():
    con=sqlite3.connect(DB_PATH,timeout=10,isolation_level=None)
    con.row_factory=sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON"); con.execute("PRAGMA journal_mode=WAL"); con.execute("PRAGMA busy_timeout=10000")
    return con

def init_db():
    c=db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT, full_name TEXT, verified INTEGER DEFAULT 0, captcha_verified INTEGER DEFAULT 0, referred_by INTEGER, points INTEGER DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS channels(chat_id TEXT PRIMARY KEY, url TEXT NOT NULL, title TEXT, active INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS captcha(user_id INTEGER PRIMARY KEY, code_hash TEXT NOT NULL, expires INTEGER NOT NULL, attempts INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, kind TEXT, payload TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    if KIND=="contest":
        c.executescript("""
        CREATE TABLE IF NOT EXISTS contests(id INTEGER PRIMARY KEY, title TEXT, description TEXT, ends_at TEXT, winner_count INTEGER, status TEXT DEFAULT 'active', seed TEXT, seed_commitment TEXT, revealed_seed TEXT, winners_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS participants(contest_id INTEGER, user_id INTEGER, joined_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(contest_id,user_id), FOREIGN KEY(contest_id) REFERENCES contests(id));
        """)
    elif KIND=="smm":
        c.executescript("""
        CREATE TABLE IF NOT EXISTS services(id INTEGER PRIMARY KEY, name TEXT, description TEXT, price_uzs INTEGER, min_qty INTEGER, max_qty INTEGER, mode TEXT DEFAULT 'manual', active INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, user_id INTEGER, service_id INTEGER, quantity INTEGER, target TEXT, total_uzs INTEGER, status TEXT DEFAULT 'pending', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
    elif KIND=="stars_shop":
        c.executescript("""
        CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, title TEXT, description TEXT, price_stars INTEGER, stock INTEGER DEFAULT -1, delivery_text TEXT, active INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY, user_id INTEGER, product_id INTEGER, payload TEXT UNIQUE, charge_id TEXT UNIQUE, amount INTEGER, currency TEXT, status TEXT DEFAULT 'pending', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
    # Backward-compatible one-time schema extension for existing template DBs.
    user_cols={r["name"] for r in c.execute("PRAGMA table_info(users)").fetchall()}
    if "captcha_verified" not in user_cols:
        c.execute("ALTER TABLE users ADD COLUMN captcha_verified INTEGER DEFAULT 0")
    c.execute("CREATE TABLE IF NOT EXISTS referral_rewards(invitee_id INTEGER PRIMARY KEY, inviter_id INTEGER NOT NULL, points INTEGER NOT NULL DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    c.close()

def is_admin(uid): return uid in ADMIN_IDS and len(ADMIN_IDS)==2

def log_event(kind,payload):
    with db() as c: c.execute("INSERT INTO events(kind,payload) VALUES(?,?)",(kind,json.dumps(payload,ensure_ascii=False)))

router=Router()

def user_upsert(u,start_arg=""):
    with db() as c:
        old=c.execute("SELECT * FROM users WHERE id=?",(u.id,)).fetchone()
        if old:
            c.execute("UPDATE users SET username=?,full_name=? WHERE id=?",(u.username,u.full_name,u.id)); return False
        inviter=None
        if start_arg.startswith("ref_") and start_arg[4:].isdigit() and int(start_arg[4:])!=u.id:
            candidate=int(start_arg[4:])
            if c.execute("SELECT 1 FROM users WHERE id=?",(candidate,)).fetchone(): inviter=candidate
        c.execute("INSERT INTO users(id,username,full_name,referred_by) VALUES(?,?,?,?)",(u.id,u.username,u.full_name,inviter))
        return True

def new_captcha(u_id):
    code=str(secrets.randbelow(90000)+10000); digest=hashlib.sha256(f"{u_id}:{code}".encode()).hexdigest()
    with db() as c: c.execute("INSERT OR REPLACE INTO captcha(user_id,code_hash,expires,attempts) VALUES(?,?,?,0)",(u_id,digest,int(datetime.now(timezone.utc).timestamp())+300))
    return code

async def membership_missing(bot,u_id):
    missing=[]
    with db() as c: channels=c.execute("SELECT * FROM channels WHERE active=1").fetchall()
    for ch in channels:
        try:
            m=await bot.get_chat_member(ch["chat_id"],u_id)
            if m.status in ("left","kicked"): missing.append(ch)
        except Exception: missing.append(ch)
    return missing

def gate_keyboard(channels):
    rows=[[InlineKeyboardButton(text="➕ "+(ch["title"] or "Kanal"),url=ch["url"])] for ch in channels]
    rows.append([InlineKeyboardButton(text="🔄 Tekshirish",callback_data="gate:check")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

async def issue_gate(target,bot,u_id):
    miss=await membership_missing(bot,u_id)
    if miss:
        if isinstance(target,Message): await target.answer("Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling:",reply_markup=gate_keyboard(miss))
        else: await target.message.answer("Quyidagi kanallarga obuna bo'ling:",reply_markup=gate_keyboard(miss))
        return False
    return True

async def authorize_message(message:Message,bot:Bot):
    with db() as c: row=c.execute("SELECT * FROM users WHERE id=?",(message.from_user.id,)).fetchone()
    if not row: return False
    if row["verified"]: return await issue_gate(message,bot,message.from_user.id)
    if row["captcha_verified"]:
        if not await issue_gate(message,bot,message.from_user.id): return False
        with db() as c:
            c.execute("UPDATE users SET verified=1 WHERE id=?",(message.from_user.id,))
            fresh=c.execute("SELECT referred_by FROM users WHERE id=?",(message.from_user.id,)).fetchone()
            if KIND=="referral_stars" and fresh and fresh["referred_by"]:
                added=c.execute("INSERT OR IGNORE INTO referral_rewards(invitee_id,inviter_id,points) VALUES(?,?,1)",(message.from_user.id,fresh["referred_by"]))
                if added.rowcount: c.execute("UPDATE users SET points=points+1 WHERE id=?",(fresh["referred_by"],))
        return True
    with db() as c: cap=c.execute("SELECT * FROM captcha WHERE user_id=?",(message.from_user.id,)).fetchone()
    text=(message.text or "").strip()
    if not cap or cap["expires"]<int(datetime.now(timezone.utc).timestamp()) or cap["attempts"]>=5:
        code=new_captcha(message.from_user.id); await message.answer(f"Inson ekaningizni tasdiqlash uchun: {code}"); return False
    digest=hashlib.sha256(f"{message.from_user.id}:{text}".encode()).hexdigest()
    if not secrets.compare_digest(digest,cap["code_hash"]):
        with db() as c: c.execute("UPDATE captcha SET attempts=attempts+1 WHERE user_id=?",(message.from_user.id,))
        await message.answer("Kod noto'g'ri. Qayta kiriting."); return False
    with db() as c: c.execute("UPDATE users SET captcha_verified=1 WHERE id=?",(message.from_user.id,))
    if not await issue_gate(message,bot,message.from_user.id): return False
    with db() as c:
        c.execute("UPDATE users SET verified=1 WHERE id=?",(message.from_user.id,))
        fresh=c.execute("SELECT referred_by FROM users WHERE id=?",(message.from_user.id,)).fetchone()
        if KIND=="referral_stars" and fresh and fresh["referred_by"]:
            added=c.execute("INSERT OR IGNORE INTO referral_rewards(invitee_id,inviter_id,points) VALUES(?,?,1)",(message.from_user.id,fresh["referred_by"]))
            if added.rowcount: c.execute("UPDATE users SET points=points+1 WHERE id=?",(fresh["referred_by"],))
    await message.answer("✅ Tasdiqlandi. Menyudan foydalanishingiz mumkin.")
    return True

@router.message(CommandStart())
async def start(m:Message,bot:Bot):
    args=(m.text or "").split(maxsplit=1); arg=args[1] if len(args)>1 else ""
    user_upsert(m.from_user,arg)
    with db() as c: row=c.execute("SELECT verified,captcha_verified FROM users WHERE id=?",(m.from_user.id,)).fetchone()
    if row["verified"]:
        if await issue_gate(m,bot,m.from_user.id): await show_home(m)
    elif row["captcha_verified"]:
        if await issue_gate(m,bot,m.from_user.id):
            with db() as c: c.execute("UPDATE users SET verified=1 WHERE id=?",(m.from_user.id,))
            await show_home(m)
    else:
        code=new_captcha(m.from_user.id)
        await m.answer(f"{os.getenv('TEMPLATE_TITLE',KIND.upper())}\n\nCAPTCHA: `{code}`\nRaqamni qayta kiriting.",parse_mode="Markdown")

async def show_home(m):
    if KIND=="contest": text="Konkurs bot\n/contests — faol konkurslar"
    elif KIND=="subgate": text="Majburiy obuna bot. Kanal gate faol."
    elif KIND=="smm": text="SMM bot\n/services — xizmatlar\n/order ID MIQDOR TARGET — buyurtma so'rovi"
    elif KIND=="referral_stars": text="Referral Stars bot\n/referral — havolangiz\n/refstats — bonus statistikasi"
    else: text="Stars Shop\n/shop — mahsulotlar"
    await m.answer(text)

@router.callback_query(F.data=="gate:check")
async def check_gate(call:CallbackQuery,bot:Bot):
    miss=await membership_missing(bot,call.from_user.id)
    if miss: await call.answer("Hali obuna tugallanmagan",show_alert=True); await call.message.answer("Kanallarga obuna bo'ling:",reply_markup=gate_keyboard(miss)); return
    with db() as c:
        row=c.execute("SELECT verified,captcha_verified,referred_by FROM users WHERE id=?",(call.from_user.id,)).fetchone()
        if not row or not row["captcha_verified"]: await call.answer("Avval CAPTCHA bajaring",show_alert=True); return
        c.execute("UPDATE users SET verified=1 WHERE id=?",(call.from_user.id,))
        if KIND=="referral_stars" and row["referred_by"]:
            added=c.execute("INSERT OR IGNORE INTO referral_rewards(invitee_id,inviter_id,points) VALUES(?,?,1)",(call.from_user.id,row["referred_by"]))
            if added.rowcount: c.execute("UPDATE users SET points=points+1 WHERE id=?",(row["referred_by"],))
    await call.answer("Obuna tasdiqlandi"); await show_home(call.message)

@router.message(Command("admin"))
async def admin(m:Message):
    if not is_admin(m.from_user.id): return
    await m.answer(f"{KIND.upper()} ADMIN\n/addchannel <chat_id> <url>\n/channels")

@router.message(Command("addchannel"))
async def add_channel(m:Message,bot:Bot):
    if not is_admin(m.from_user.id): return
    parts=(m.text or "").split(maxsplit=2)
    if len(parts)<3: await m.answer("/addchannel <chat_id> <url>"); return
    try:
        me=await bot.get_me(); member=await bot.get_chat_member(parts[1],me.id)
        if member.status not in ("administrator","creator"): raise ValueError("Bot kanal admini bo'lishi kerak")
        chat=await bot.get_chat(parts[1])
        with db() as c: c.execute("INSERT INTO channels(chat_id,url,title,active) VALUES(?,?,?,1) ON CONFLICT(chat_id) DO UPDATE SET url=excluded.url,title=excluded.title,active=1",(str(chat.id),parts[2],chat.title or "Kanal"))
        await m.answer("Kanal qo'shildi; Telegram admin huquqi tekshirildi.")
    except Exception as e: await m.answer(f"Kanal ulanmagan: {e}")

@router.message(Command("channels"))
async def list_channels(m:Message):
    if not is_admin(m.from_user.id): return
    with db() as c: rows=c.execute("SELECT * FROM channels WHERE active=1").fetchall()
    await m.answer("\n".join([f"{x['chat_id']} — {x['url']}" for x in rows]) or "Kanallar yo'q")

@router.message(Command("contests"))
async def contests(m:Message):
    if KIND!="contest": return
    if not await authorize_message(m,m.bot): return
    with db() as c: rows=c.execute("SELECT * FROM contests WHERE status='active' ORDER BY id DESC").fetchall()
    if not rows: await m.answer("Faol konkurs yo'q"); return
    for x in rows:
        await m.answer(f"#{x['id']} — {x['title']}\n{x['description']}\nTugash: {x['ends_at']} UTC",reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎉 Qatnashish",callback_data=f"contest:join:{x['id']}")]]))

@router.message(Command("newcontest"))
async def new_contest(m:Message):
    # This module is a free-entry promotional giveaway tool: do not add paid tickets, wagers or stakes.
    if KIND!="contest" or not is_admin(m.from_user.id): return
    raw=(m.text or "").partition(" ")[2]
    parts=[x.strip() for x in raw.split("|")]
    if len(parts)!=4: await m.answer("/newcontest nom | tavsif | YYYY-MM-DD HH:MM UTC | g'oliblar_soni"); return
    try:
        end=datetime.strptime(parts[2],"%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        winners=int(parts[3]);
        if end<=datetime.now(timezone.utc) or not 1<=winners<=50: raise ValueError()
    except Exception: await m.answer("Sana yoki g'oliblar soni noto'g'ri"); return
    seed=secrets.token_hex(32); commitment=hashlib.sha256(seed.encode()).hexdigest()
    with db() as c:
        cur=c.execute("INSERT INTO contests(title,description,ends_at,winner_count,seed,seed_commitment) VALUES(?,?,?,?,?,?)",(parts[0],parts[1],end.isoformat(),winners,seed,commitment))
        cid=cur.lastrowid
    await m.answer(f"Konkurs #{cid} yaratildi.\nSeed commitment: {commitment}\nG'oliblar soni: {winners}. Yakunlangach /draw {cid} ishlating.")

@router.callback_query(F.data.startswith("contest:join:"))
async def contest_join(call:CallbackQuery,bot:Bot):
    if KIND!="contest": return
    miss=await membership_missing(bot,call.from_user.id)
    if miss: await call.answer("Avval kanallarga obuna bo'ling",show_alert=True); await call.message.answer("Kanallar:",reply_markup=gate_keyboard(miss)); return
    with db() as c:
        u=c.execute("SELECT verified FROM users WHERE id=?",(call.from_user.id,)).fetchone()
        if not u or not u["verified"]: await call.answer("Avval CAPTCHA bajaring",show_alert=True); return
        cid=int(call.data.rsplit(":",1)[1]); co=c.execute("SELECT * FROM contests WHERE id=?",(cid,)).fetchone()
        if not co or co["status"]!="active": await call.answer("Konkurs faol emas",show_alert=True); return
        if datetime.fromisoformat(co["ends_at"])<=datetime.now(timezone.utc): await call.answer("Konkurs yakunlangan",show_alert=True); return
        try: c.execute("INSERT INTO participants(contest_id,user_id) VALUES(?,?)",(cid,call.from_user.id))
        except sqlite3.IntegrityError: await call.answer("Siz avval qatnashgansiz",show_alert=True); return
        count=c.execute("SELECT COUNT(*) n FROM participants WHERE contest_id=?",(cid,)).fetchone()["n"]
    await call.answer("Muvaffaqiyatli qatnashdingiz!"); await call.message.answer(f"Qatnashchilar soni: {count}")

@router.message(Command("draw"))
async def draw(m:Message):
    if KIND!="contest" or not is_admin(m.from_user.id): return
    try: cid=int((m.text or "").split()[1])
    except Exception: await m.answer("/draw ID"); return
    with db() as c:
        co=c.execute("SELECT * FROM contests WHERE id=?",(cid,)).fetchone()
        if not co: await m.answer("Konkurs topilmadi"); return
        if datetime.fromisoformat(co["ends_at"])>datetime.now(timezone.utc): await m.answer("Konkurs vaqti tugamagan"); return
        if co["status"]=="drawn": await m.answer("G'oliblar oldin tanlangan"); return
        ids=[x["user_id"] for x in c.execute("SELECT user_id FROM participants WHERE contest_id=? ORDER BY user_id",(cid,)).fetchall()]
        seed=co["seed"]; rng=random.Random(int(seed,16)); count=min(co["winner_count"],len(ids)); winners=rng.sample(ids,count) if count else []
        c.execute("UPDATE contests SET status='drawn',revealed_seed=?,winners_json=? WHERE id=?",(seed,json.dumps(winners),cid))
    await m.answer(f"🏆 Konkurs #{cid} yakunlandi.\nQatnashchilar: {len(ids)}\nG'oliblar: {', '.join('@'+str(x) for x in winners) if winners else 'qatnashchi yo\'q'}\nSeed: {seed}\nCommitment avval e'lon qilingan: {co['seed_commitment']}\nG'oliblar sortlangan qatnashchilar ID ro'yxatiga shu seed bilan deterministic sample qo'llash orqali tanlandi.")

@router.message(Command("pausecontest"))
async def pause_contest(m:Message):
    if KIND!="contest" or not is_admin(m.from_user.id): return
    try: cid=int((m.text or "").split()[1])
    except Exception: await m.answer("/pausecontest ID"); return
    with db() as c: cur=c.execute("UPDATE contests SET status='paused' WHERE id=? AND status='active'",(cid,))
    await m.answer("Konkurs pauza qilindi" if cur.rowcount else "Faol konkurs topilmadi")

@router.message(Command("resumecontest"))
async def resume_contest(m:Message):
    if KIND!="contest" or not is_admin(m.from_user.id): return
    try: cid=int((m.text or "").split()[1])
    except Exception: await m.answer("/resumecontest ID"); return
    with db() as c: cur=c.execute("UPDATE contests SET status='active' WHERE id=? AND status='paused'",(cid,))
    await m.answer("Konkurs davom ettirildi" if cur.rowcount else "Pauzadagi konkurs topilmadi")

async def finish_due_contests(bot:Bot):
    if KIND!="contest": return
    now=datetime.now(timezone.utc)
    with db() as c:
        due=c.execute("SELECT * FROM contests WHERE status='active'").fetchall()
    for co in due:
        if datetime.fromisoformat(co["ends_at"])>now: continue
        with db() as c:
            # Conditional update prevents a second scheduler pass from drawing twice.
            ids=[x["user_id"] for x in c.execute("SELECT user_id FROM participants WHERE contest_id=? ORDER BY user_id",(co["id"],)).fetchall()]
            rng=random.Random(int(co["seed"],16)); count=min(co["winner_count"],len(ids)); winners=rng.sample(ids,count) if count else []
            cur=c.execute("UPDATE contests SET status='drawn',revealed_seed=?,winners_json=? WHERE id=? AND status='active'",(co["seed"],json.dumps(winners),co["id"]))
            if not cur.rowcount: continue
            users={r["id"]:r["username"] for r in c.execute("SELECT id,username FROM users WHERE id IN (%s)" % (','.join('?' for _ in winners) if winners else 'NULL'),tuple(winners)).fetchall()} if winners else {}
        winner_names=', '.join('@'+(users.get(w) or str(w)) for w in winners) if winners else "qatnashchi yo'q"
        notice=f"🏆 {co['title']} konkursi yakunlandi!\nG'oliblar: {winner_names}\nQatnashchilar: {len(ids)}\nSeed commitment: {co['seed_commitment']}\nOchilgan seed: {co['seed']}"
        target=os.getenv("CONTEST_ANNOUNCEMENT_CHAT_ID","").strip()
        delivered=False
        if target:
            try: await bot.send_message(target,notice); delivered=True
            except Exception: log.exception("Contest announcement channel failed: %s",target)
        if not delivered:
            for uid in ids:
                try: await bot.send_message(uid,notice)
                except Exception: pass
        log_event("contest_auto_draw",{"contest_id":co["id"],"winners":winners,"announcement_sent":delivered})

async def contest_scheduler(bot:Bot):
    while True:
        try: await finish_due_contests(bot)
        except Exception: log.exception("Contest scheduler failed")
        await asyncio.sleep(30)

@router.message(Command("contestants"))
async def contestants(m:Message):
    if KIND!="contest" or not is_admin(m.from_user.id): return
    try: cid=int((m.text or "").split()[1])
    except Exception: await m.answer("/contestants ID"); return
    with db() as c: rows=c.execute("SELECT user_id,joined_at FROM participants WHERE contest_id=? ORDER BY joined_at",(cid,)).fetchall()
    await m.answer("\n".join([f"{r['user_id']} — {r['joined_at']}" for r in rows]) or "Qatnashchilar yo'q")

@router.message(Command("exportcontest"))
async def export_contest(m:Message):
    if KIND!="contest" or not is_admin(m.from_user.id): return
    try: cid=int((m.text or "").split()[1])
    except Exception: await m.answer("/exportcontest ID"); return
    with db() as c: rows=c.execute("SELECT user_id,joined_at FROM participants WHERE contest_id=? ORDER BY joined_at",(cid,)).fetchall()
    out=io.StringIO(); w=csv.writer(out); w.writerow(["telegram_user_id","joined_at"]); w.writerows([[r["user_id"],r["joined_at"]] for r in rows])
    await m.answer_document(BufferedInputFile(out.getvalue().encode(),filename=f"contest_{cid}_participants.csv"))

@router.message(Command("addservice"))
async def add_service(m:Message):
    if KIND!="smm" or not is_admin(m.from_user.id): return
    parts=[x.strip() for x in (m.text or "").partition(" ")[2].split("|")]
    if len(parts)!=5: await m.answer("/addservice nom | tavsif | narx_uzs | min | max"); return
    try: price,mi,ma=map(int,parts[2:])
    except: await m.answer("Narx/min/max integer bo'lishi kerak"); return
    if price<0 or mi<1 or ma<mi: await m.answer("Qiymatlar noto'g'ri"); return
    with db() as c: cur=c.execute("INSERT INTO services(name,description,price_uzs,min_qty,max_qty) VALUES(?,?,?,?,?)",(parts[0],parts[1],price,mi,ma)); sid=cur.lastrowid
    await m.answer(f"Manual service #{sid} qo'shildi. API execution ulangan deb hisoblanmaydi.")

@router.message(Command("services"))
async def services(m:Message):
    if KIND!="smm": return
    if not await authorize_message(m,m.bot): return
    with db() as c: rows=c.execute("SELECT * FROM services WHERE active=1").fetchall()
    await m.answer("\n".join([f"#{r['id']} {r['name']} — {r['price_uzs']} UZS / birlik; min {r['min_qty']}, max {r['max_qty']}\n{r['description']}" for r in rows]) or "Xizmat yo'q")

@router.message(Command("order"))
async def smm_order(m:Message):
    if KIND!="smm": return
    if not await authorize_message(m,m.bot): return
    p=(m.text or "").split(maxsplit=3)
    if len(p)<4: await m.answer("/order SERVICE_ID QUANTITY TARGET"); return
    try: sid,qty=int(p[1]),int(p[2])
    except: await m.answer("ID/quantity noto'g'ri"); return
    with db() as c:
        svc=c.execute("SELECT * FROM services WHERE id=? AND active=1",(sid,)).fetchone()
        if not svc: await m.answer("Xizmat topilmadi"); return
        if qty<svc["min_qty"] or qty>svc["max_qty"]: await m.answer("Miqdor limitdan tashqarida"); return
        total=qty*svc["price_uzs"]
        cur=c.execute("INSERT INTO orders(user_id,service_id,quantity,target,total_uzs) VALUES(?,?,?,?,?)",(m.from_user.id,sid,qty,p[3],total)); oid=cur.lastrowid
    await m.answer(f"Buyurtma #{oid} manual ko'rib chiqishga yuborildi. Narx: {total:,} UZS. To'lov yoki bajarilish amalga oshdi deb hisoblanmaydi; admin ko'rib chiqadi.")

@router.message(Command("orders"))
async def smm_orders(m:Message):
    if KIND!="smm" or not is_admin(m.from_user.id): return
    with db() as c: rows=c.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 50").fetchall()
    await m.answer("\n".join([f"#{r['id']} user={r['user_id']} service={r['service_id']} qty={r['quantity']} price={r['total_uzs']} status={r['status']}" for r in rows]) or "Buyurtmalar yo'q")

async def smm_set_status(m,status):
    if not is_admin(m.from_user.id): return
    try: oid=int((m.text or "").split()[1])
    except: await m.answer("Buyurtma ID kerak"); return
    with db() as c: cur=c.execute("UPDATE orders SET status=? WHERE id=? AND status='pending'",(status,oid))
    await m.answer("Holat yangilandi" if cur.rowcount else "Buyurtma topilmadi yoki allaqachon ko'rib chiqilgan")

@router.message(Command("complete"))
async def smm_complete(m:Message):
    if KIND=="smm": await smm_set_status(m,"completed")
@router.message(Command("reject"))
async def smm_reject(m:Message):
    if KIND=="smm": await smm_set_status(m,"rejected")

@router.message(Command("referral"))
async def referral(m:Message,bot:Bot):
    if KIND!="referral_stars": return
    if not await authorize_message(m,bot): return
    me=await bot.get_me()
    with db() as c:
        n=c.execute("SELECT COUNT(*) n FROM users WHERE referred_by=?",(m.from_user.id,)).fetchone()["n"]
        u=c.execute("SELECT points FROM users WHERE id=?",(m.from_user.id,)).fetchone()
    await m.answer(f"Referal havola: https://t.me/{me.username}?start=ref_{m.from_user.id}\nTakliflar: {n}\nIchki bonus ballari: {u['points']}\nBu ballar Telegram Stars sifatida o'tkazildi degani emas.")

@router.message(Command("refstats"))
async def refstats(m:Message):
    if KIND!="referral_stars" or not is_admin(m.from_user.id): return
    with db() as c: rows=c.execute("SELECT id,username,points FROM users WHERE referred_by=?",(m.from_user.id,)).fetchall()
    await m.answer("\n".join([f"{r['id']} @{r['username'] or '-'} points={r['points']}" for r in rows]) or "Referral yo'q")

@router.message(Command("addproduct"))
async def add_product(m:Message):
    if KIND!="stars_shop" or not is_admin(m.from_user.id): return
    parts=[x.strip() for x in (m.text or "").partition(" ")[2].split("|")]
    if len(parts)!=3: await m.answer("/addproduct stars_amount | title | description"); return
    try: price=int(parts[0])
    except: await m.answer("Stars miqdori integer bo'lishi kerak"); return
    if price<=0: await m.answer("Stars narxi musbat bo'lishi kerak"); return
    with db() as c: cur=c.execute("INSERT INTO products(title,description,price_stars) VALUES(?,?,?)",(parts[1],parts[2],price)); pid=cur.lastrowid
    await m.answer(f"Mahsulot #{pid} qo'shildi.")

@router.message(Command("stock"))
async def stock(m:Message):
    if KIND!="stars_shop" or not is_admin(m.from_user.id): return
    parts=(m.text or "").split()
    if len(parts)!=3: await m.answer("/stock PRODUCT_ID STOCK (-1 = unlimited)"); return
    try: pid,qty=int(parts[1]),int(parts[2])
    except: await m.answer("ID va stock integer bo'lishi kerak"); return
    if qty < -1: await m.answer("Stock -1 yoki undan katta bo'lishi kerak"); return
    with db() as c: cur=c.execute("UPDATE products SET stock=? WHERE id=?",(qty,pid))
    await m.answer("Stock yangilandi" if cur.rowcount else "Mahsulot topilmadi")

@router.message(Command("setdelivery"))
async def set_delivery(m:Message):
    if KIND!="stars_shop" or not is_admin(m.from_user.id): return
    p=(m.text or "").split(maxsplit=2)
    if len(p)<3 or not p[1].isdigit(): await m.answer("/setdelivery MAHSULOT_ID yetkaziladigan matn"); return
    with db() as c: cur=c.execute("UPDATE products SET delivery_text=? WHERE id=?",(p[2],int(p[1])))
    await m.answer("Saqlandi" if cur.rowcount else "Mahsulot topilmadi")

@router.message(Command("delproduct"))
async def del_product(m:Message):
    if KIND!="stars_shop" or not is_admin(m.from_user.id): return
    p=(m.text or "").split()
    if len(p)!=2 or not p[1].isdigit(): await m.answer("/delproduct ID"); return
    with db() as c: cur=c.execute("UPDATE products SET active=0 WHERE id=?",(int(p[1]),))
    await m.answer("O'chirildi" if cur.rowcount else "Mahsulot topilmadi")

@router.message(Command("shop"))
async def shop(m:Message):
    if KIND!="stars_shop": return
    if not await authorize_message(m,m.bot): return
    with db() as c: rows=c.execute("SELECT * FROM products WHERE active=1").fetchall()
    if not rows: await m.answer("Mahsulot yo'q"); return
    for r in rows:
        await m.answer(f"{r['title']}\n{r['description']}\nNarx: {r['price_stars']} ⭐",reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Xarid qilish",callback_data=f"shop:buy:{r['id']}")]]))

@router.callback_query(F.data.startswith("shop:buy:"))
async def buy_star(call:CallbackQuery,bot:Bot):
    if KIND!="stars_shop": return
    miss=await membership_missing(bot,call.from_user.id)
    if miss: await call.answer("Majburiy obunadan o'ting",show_alert=True); await call.message.answer("Kanallar:",reply_markup=gate_keyboard(miss)); return
    with db() as c:
        user=c.execute("SELECT verified FROM users WHERE id=?",(call.from_user.id,)).fetchone()
        if not user or not user["verified"]: await call.answer("Avval CAPTCHA bajaring",show_alert=True); return
        pid=int(call.data.rsplit(":",1)[1]); product=c.execute("SELECT * FROM products WHERE id=? AND active=1",(pid,)).fetchone()
        if not product or (product["stock"]==0): await call.answer("Mahsulot mavjud emas",show_alert=True); return
        payload=f"stars:{pid}:{call.from_user.id}:{secrets.token_hex(8)}"
        c.execute("INSERT INTO purchases(user_id,product_id,payload,amount,currency) VALUES(?,?,?,?,?)",(call.from_user.id,pid,payload,product["price_stars"],"XTR"))
    await bot.send_invoice(chat_id=call.from_user.id,title=product["title"][:32],description=product["description"][:255] or product["title"],payload=payload,currency="XTR",prices=[LabeledPrice(label=product["title"][:32],amount=product["price_stars"])],provider_token="")
    await call.answer("Invoice yuborildi")

@router.pre_checkout_query()
async def pre_checkout(query,bot:Bot):
    if KIND!="stars_shop": return
    with db() as c:
        row=c.execute("SELECT p.*,pr.stock FROM purchases p JOIN products pr ON pr.id=p.product_id WHERE p.payload=? AND p.user_id=?",(query.invoice_payload,query.from_user.id)).fetchone()
    ok=bool(row and row["status"]=="pending" and row["amount"]==query.total_amount and query.currency=="XTR" and (row["stock"]==-1 or row["stock"]>0))
    await query.answer(ok=ok,error_message=None if ok else "Invoice invalid, expired or product unavailable")

@router.message(F.successful_payment)
async def successful_payment(m:Message):
    if KIND!="stars_shop": return
    sp=m.successful_payment
    with db() as c:
        row=c.execute("SELECT * FROM purchases WHERE payload=? AND user_id=?",(sp.invoice_payload,m.from_user.id)).fetchone()
        if not row or row["status"]!="pending" or sp.currency!="XTR" or sp.total_amount!=row["amount"]:
            log.error("Unmatched or duplicate Stars successful_payment from user=%s",m.from_user.id); await m.answer("To'lovni avtomatik moslashtirib bo'lmadi. Admin bilan bog'laning."); return
        duplicate=c.execute("SELECT 1 FROM purchases WHERE charge_id=?",(sp.telegram_payment_charge_id,)).fetchone()
        if duplicate: await m.answer("Ushbu tranzaksiya oldin qayd qilingan."); return
        c.execute("UPDATE purchases SET status='paid',charge_id=? WHERE id=?",(sp.telegram_payment_charge_id,row["id"]))
        product=c.execute("SELECT * FROM products WHERE id=?",(row["product_id"],)).fetchone()
        if product["stock"]>0: c.execute("UPDATE products SET stock=stock-1 WHERE id=? AND stock>0",(product["id"],))
        delivery=product["delivery_text"]
    if delivery: await m.answer(f"✅ To'lov tasdiqlandi. Mahsulot:\n{delivery}")
    else: await m.answer("✅ To'lov Telegram tomonidan tasdiqlandi. Buyurtma admin tomonidan yetkaziladi.")

@router.message(Command("refund"))
async def refund(m:Message,bot:Bot):
    if KIND!="stars_shop" or not is_admin(m.from_user.id): return
    try: pid=int((m.text or "").split()[1])
    except: await m.answer("/refund PURCHASE_ID"); return
    with db() as c: row=c.execute("SELECT * FROM purchases WHERE id=? AND status='paid'",(pid,)).fetchone()
    if not row or not row["charge_id"]: await m.answer("Paid purchase with charge ID not found"); return
    try:
        await bot.refund_star_payment(user_id=row["user_id"],telegram_payment_charge_id=row["charge_id"])
        with db() as c: c.execute("UPDATE purchases SET status='refunded' WHERE id=?",(pid,))
        await m.answer("Telegram Stars refund API muvaffaqiyatli chaqirildi.")
    except Exception as e: await m.answer(f"Refund amalga oshmadi: {e}")

@router.message()
async def fallback(m:Message,bot:Bot):
    if not m.text or m.text.startswith("/"): return
    if not await authorize_message(m,bot): return
    await m.answer("Buyruqlar: /start /admin" + (" /contests" if KIND=="contest" else " /services /order" if KIND=="smm" else " /referral" if KIND=="referral_stars" else " /shop" if KIND=="stars_shop" else ""))

async def main():
    if KIND not in VALID: raise RuntimeError(f"Set TEMPLATE_KIND to one of: {', '.join(sorted(VALID))}")
    if not TOKEN: raise RuntimeError("BOT_TOKEN is required")
    if len(ADMIN_IDS)!=2: raise RuntimeError("Exactly two ADMIN_IDS are required for standalone templates")
    init_db(); bot=Bot(TOKEN); dp=Dispatcher(); dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=False)
    if not os.getenv("TEMPLATE_DB") and not os.getenv("PROJECT_INSTANCE_ID"):
        raise RuntimeError("Set a unique TEMPLATE_DB or PROJECT_INSTANCE_ID for every bot instance to keep tenant data isolated")
    log.info("Starting independent template bot kind=%s db=%s",KIND,DB_PATH)
    if KIND=="contest": asyncio.create_task(contest_scheduler(bot))
    await dp.start_polling(bot,allowed_updates=dp.resolve_used_update_types())

if __name__=="__main__": asyncio.run(main())
