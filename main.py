"""
💞 LOVE TIME v2 — romantik o'yinlar boti
Aiogram 3 + SQLite | Shaxsiy chatda ham, guruhda ham ishlaydi
Yangi: ball hamyoni, sovg'alar + kolleksiya darajasi, xat yozishish, juftlik (guruh va bot)
"""
import asyncio
import hashlib
import json
import logging
import os
import random
import time
from collections import defaultdict
from datetime import date, datetime
from html import escape

import aiosqlite
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters import (JOIN_TRANSITION, LEAVE_TRANSITION,
                             ChatMemberUpdatedFilter, Command, CommandObject,
                             CommandStart)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (BotCommand, CallbackQuery, ChatMemberUpdated,
                           ErrorEvent, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message, PollAnswer, User)

import data as D

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

TOKEN = os.getenv("BOT_TOKEN", "")
DB_PATH = os.getenv("DB_PATH", "lovetime.db")
BOT_USERNAME = ""

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("lovetime")
r = Router()
LOCKS: dict = defaultdict(asyncio.Lock)
DB: aiosqlite.Connection = None  # type: ignore
LINE = "━━━━━━━━━━━━━━━━━━"

# ════════════════════════════ DATABASE ════════════════════════════
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    user_id INTEGER PRIMARY KEY, tg_name TEXT, username TEXT, name TEXT, partner TEXT,
    anniversary TEXT, started INTEGER DEFAULT 0, balance INTEGER DEFAULT 0,
    last_bonus TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS scores(
    chat_id INTEGER, user_id INTEGER, name TEXT,
    points INTEGER DEFAULT 0, wins INTEGER DEFAULT 0, PRIMARY KEY(chat_id, user_id));
CREATE TABLE IF NOT EXISTS games(
    chat_id INTEGER, message_id INTEGER, kind TEXT, state TEXT, updated INTEGER,
    PRIMARY KEY(chat_id, message_id));
CREATE TABLE IF NOT EXISTS polls(poll_id TEXT PRIMARY KEY, chat_id INTEGER, correct INTEGER);
CREATE TABLE IF NOT EXISTS notes(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, text TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS pairs(user_id INTEGER PRIMARY KEY, partner_id INTEGER, since INTEGER);
CREATE TABLE IF NOT EXISTS gifts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, from_id INTEGER, to_id INTEGER, gift TEXT,
    price INTEGER, created INTEGER, collected INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS blocks(user_id INTEGER, blocked_id INTEGER, PRIMARY KEY(user_id, blocked_id));
"""


async def db_init():
    global DB
    DB = await aiosqlite.connect(DB_PATH)
    DB.row_factory = aiosqlite.Row
    await DB.executescript(SCHEMA)
    cur = await DB.execute("PRAGMA table_info(users)")
    cols = {x["name"] for x in await cur.fetchall()}
    for col, ddl in (("username", "TEXT"), ("started", "INTEGER DEFAULT 0"),
                     ("balance", "INTEGER DEFAULT 0"), ("last_bonus", "TEXT")):
        if col not in cols:
            await DB.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
    await DB.execute("DELETE FROM games WHERE updated < ?", (int(time.time()) - 14 * 86400,))
    await DB.commit()


async def _put(chat_id, mid, kind, state):
    await DB.execute(
        "INSERT OR REPLACE INTO games(chat_id,message_id,kind,state,updated) VALUES(?,?,?,?,?)",
        (chat_id, mid, kind, json.dumps(state, ensure_ascii=False), int(time.time())))


async def save_game(chat_id, mid, kind, state):
    await _put(chat_id, mid, kind, state)
    if state.get("mirror"):  # juftlik rejimi: ikkinchi xabarga ham nusxa
        c2, m2 = state["mirror"]
        s2 = dict(state)
        s2["mirror"] = [chat_id, mid]
        await _put(c2, m2, kind, s2)
    await DB.commit()


async def load_game(chat_id, mid):
    cur = await DB.execute("SELECT kind,state FROM games WHERE chat_id=? AND message_id=?", (chat_id, mid))
    row = await cur.fetchone()
    return (row["kind"], json.loads(row["state"])) if row else (None, None)


async def inherit(chat_id, mid, new_state):
    """Yangi o'yin holatiga eski holatdagi 'mirror' ni ko'chiradi."""
    _, old = await load_game(chat_id, mid)
    if old and old.get("mirror"):
        new_state["mirror"] = old["mirror"]
    return new_state


async def game_lock(chat_id, mid):
    _, st = await load_game(chat_id, mid)
    if st and st.get("mirror"):
        return LOCKS[tuple(sorted([(chat_id, mid), tuple(st["mirror"])]))]
    return LOCKS[(chat_id, mid)]


async def add_score(chat_id, uid, name, pts, win=False):
    """Chat reytingiga ham, umumiy hamyonga ham ball qo'shadi."""
    await DB.execute("INSERT OR IGNORE INTO users(user_id,created) VALUES(?,?)", (uid, int(time.time())))
    await DB.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (pts, uid))
    await DB.execute(
        """INSERT INTO scores(chat_id,user_id,name,points,wins) VALUES(?,?,?,?,?)
           ON CONFLICT(chat_id,user_id) DO UPDATE SET
           points=points+excluded.points, wins=wins+excluded.wins, name=excluded.name""",
        (chat_id, uid, name, pts, 1 if win else 0))
    await DB.commit()


async def get_user(uid):
    cur = await DB.execute("SELECT * FROM users WHERE user_id=?", (uid,))
    return await cur.fetchone()


async def find_user(arg):
    uname = (arg or "").strip().lstrip("@").lower()
    if not uname:
        return None
    cur = await DB.execute("SELECT * FROM users WHERE username=?", (uname,))
    return await cur.fetchone()


async def touch_user(u: User, private: bool):
    await DB.execute(
        """INSERT INTO users(user_id,tg_name,username,started,created) VALUES(?,?,?,?,?)
           ON CONFLICT(user_id) DO UPDATE SET tg_name=excluded.tg_name, username=excluded.username,
           started=CASE WHEN excluded.started=1 THEN 1 ELSE users.started END""",
        (u.id, u.full_name, (u.username or "").lower() or None, 1 if private else 0, int(time.time())))
    await DB.commit()


async def set_field(uid, field, value):
    assert field in ("name", "partner", "anniversary")
    await DB.execute("INSERT OR IGNORE INTO users(user_id,created) VALUES(?,?)", (uid, int(time.time())))
    await DB.execute(f"UPDATE users SET {field}=? WHERE user_id=?", (value, uid))
    await DB.commit()


def pdisplay(row):
    return (row["name"] or row["tg_name"] or "Sevgilim") if row else "Sevgilim"


async def names(u: User):
    row = await get_user(u.id)
    me = (row["name"] if row and row["name"] else None) or u.first_name
    pt = row["partner"] if row else None
    return me, pt


async def balance(uid):
    row = await get_user(uid)
    return (row["balance"] or 0) if row else 0


async def spend(uid, amount):
    cur = await DB.execute("UPDATE users SET balance=balance-? WHERE user_id=? AND balance>=?", (amount, uid, amount))
    await DB.commit()
    return cur.rowcount > 0


async def add_balance(uid, amount):
    await DB.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amount, uid))
    await DB.commit()


async def is_blocked(sender_id, to_id):
    cur = await DB.execute("SELECT 1 FROM blocks WHERE user_id=? AND blocked_id=?", (to_id, sender_id))
    return await cur.fetchone() is not None


async def get_partner(uid):
    cur = await DB.execute(
        """SELECT u.user_id,u.name,u.tg_name,u.username,u.started FROM pairs p
           JOIN users u ON u.user_id=p.partner_id WHERE p.user_id=?""", (uid,))
    return await cur.fetchone()


# ════════════════════════════ HELPERS ════════════════════════════
def esc(s):
    return escape(str(s or ""))


def K(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


def box(title, body=""):
    return f"<b>{title}</b>\n{LINE}\n\n{body}".rstrip()


def is_private(m):
    return m.chat.type == ChatType.PRIVATE


def invite_link():
    return f"https://t.me/{BOT_USERNAME}?start=love"


async def edit(cb: CallbackQuery, text, markup=None):
    try:
        await cb.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            log.warning("edit xato: %s", e)


async def sync(cb: CallbackQuery, text, markup=None, unlink=False):
    """Xabarni yangilaydi; juftlik rejimida ikkinchi xabarni ham."""
    await edit(cb, text, markup)
    chat, mid = cb.message.chat.id, cb.message.message_id
    _, st = await load_game(chat, mid)
    if st and st.get("mirror"):
        c2, m2 = st["mirror"]
        try:
            await cb.bot.edit_message_text(text, chat_id=c2, message_id=m2, reply_markup=markup)
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
        if unlink:
            await DB.execute("DELETE FROM games WHERE (chat_id=? AND message_id=?) OR (chat_id=? AND message_id=?)",
                             (chat, mid, c2, m2))
            await DB.commit()


async def upd(cb: CallbackQuery, text, markup=None, toast=None, alert=False, unlink=False):
    await sync(cb, text, markup, unlink)
    await cb.answer(toast, show_alert=alert)


def parse_date(s):
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            d = datetime.strptime(s.strip(), fmt).date()
            return d if d <= date.today() else None
        except ValueError:
            continue
    return None


class Track(BaseMiddleware):
    """Har bir foydalanuvchini (username, /start bosganmi) eslab qoladi."""
    async def __call__(self, handler, event, data):
        u = data.get("event_from_user")
        if u and not u.is_bot:
            chat = data.get("event_chat")
            await touch_user(u, bool(chat and chat.type == ChatType.PRIVATE))
        return await handler(event, data)


r.message.outer_middleware(Track())
r.callback_query.outer_middleware(Track())


class Form(StatesGroup):
    me = State()
    partner = State()
    date = State()
    note = State()
    gift_user = State()
    letter_user = State()
    letter = State()
    pair_user = State()


# ════════════════════════════ MENYULAR ════════════════════════════
def main_kb():
    return K([
        [("🎮 O'yinlar", "m:games"), ("💌 Romantika", "m:romance")],
        [("💑 Bizning juftlik", "c:me"), ("🏆 Reyting", "m:top")],
        [("🎁 Kunlik bonus", "b:daily"), ("🗂 Kolleksiya", "c:col")],
        [("ℹ️ Yordam", "m:help")],
    ])


def games_kb(pname=None):
    rows = []
    if pname:
        rows.append([(f"💞 {pname[:18]} bilan birga o'ynash", "duo:menu")])
    rows += [
        [("❌⭕ Tic-Tac-Toe", "g:ttt"), ("✊✋ Tosh-Qaychi", "g:rps")],
        [("🎭 Haqiqat / Jasorat", "g:td"), ("💬 Savollar", "g:q")],
        [("🤔 Nimani tanlaysan?", "g:wyr"), ("🧠 Viktorina", "g:quiz")],
        [("🎲 Kubik duyeli", "g:dice"), ("🔢 Raqamni top", "g:guess")],
        [("🔙 Bosh menyu", "m:main")],
    ]
    return K(rows)


def romance_kb():
    return K([
        [("💘 Sevgi foizi", "l:pct"), ("💌 Sevgi xati", "l:letter")],
        [("🌹 Kompliment", "l:comp"), ("🔮 Sevgi folbini", "l:fortune")],
        [("🎁 Sovg'a yuborish", "l:gift"), ("🗂 Kolleksiya", "c:col")],
        [("📖 Sevgi daftari", "l:diary")],
        [("🔙 Bosh menyu", "m:main")],
    ])


BACK_G = [("🎮 O'yinlar", "m:games")]
BACK_R = [("🔙 Romantika", "m:romance")]


def welcome(name, bal):
    return box("💞 L O V E   T I M E 💞",
               f"Salom, <b>{esc(name)}</b>! 🌹\n\n"
               "O'yinlar o'ynab ⭐ ball yig'ing, sovg'alar yuboring, "
               "xat yozishing va kolleksiyangizni to'ldiring.\n\n"
               f"⭐ Balans: <b>{bal}</b>\n\n<i>Tanlang</i> 👇")


async def send_main(m: Message):
    me, _ = await names(m.from_user)
    await m.answer(welcome(me, await balance(m.from_user.id)), reply_markup=main_kb())


async def games_menu_parts(uid, private):
    p = await get_partner(uid) if private else None
    return box("🎮 O'YINLAR", "Qaysi o'yinni o'ynaymiz? 💕"), games_kb(pdisplay(p) if p else None)


@r.message(CommandStart())
async def cmd_start(m: Message, state: FSMContext):
    await state.clear()
    await send_main(m)


@r.message(Command("menu"))
async def cmd_menu(m: Message, state: FSMContext):
    await state.clear()
    await send_main(m)


@r.message(Command("games"))
async def cmd_games(m: Message):
    text, mk = await games_menu_parts(m.from_user.id, is_private(m))
    await m.answer(text, reply_markup=mk)


@r.message(Command("help"))
async def cmd_help(m: Message):
    await m.answer(help_text(), reply_markup=K([[("🔙 Bosh menyu", "m:main")]]))


@r.message(Command("cancel"))
async def cmd_cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("✅ Bekor qilindi.", reply_markup=main_kb())


@r.message(Command("top"))
async def cmd_top(m: Message):
    await m.answer(await top_text(m.chat.id), reply_markup=K([BACK_G]))


@r.message(Command("balance"))
async def cmd_balance(m: Message):
    await m.answer(f"⭐ Balansingiz: <b>{await balance(m.from_user.id)}</b>\nO'yin o'ynab ball yig'ing 🎮",
                   reply_markup=K([BACK_G]))


@r.message(Command("bonus"))
async def cmd_bonus(m: Message):
    amt = await claim_bonus(m.from_user.id)
    await m.answer(f"🎁 Kunlik bonus: <b>+{amt}⭐</b>" if amt else "⏳ Bugungi bonusni olgansiz. Ertaga qaytib keling 💕")


@r.message(Command("love"))
async def cmd_love(m: Message, command: CommandObject):
    parts = (command.args or "").split()
    if len(parts) >= 2:
        a, b = parts[0], parts[1]
    else:
        a, b = await names(m.from_user)
        if not b:
            return await m.answer("Foydalanish: <code>/love Ali Vali</code>")
    await m.answer(love_card(a, b), reply_markup=K([BACK_R]))


@r.message(Command("setname"))
async def cmd_setname(m: Message, command: CommandObject):
    if not command.args:
        return await m.answer("Foydalanish: <code>/setname Ismingiz</code>")
    await set_field(m.from_user.id, "name", command.args.strip()[:30])
    await m.answer("✅ Ismingiz saqlandi 💞")


@r.message(Command("setpartner"))
async def cmd_setpartner(m: Message, command: CommandObject):
    if not command.args:
        return await m.answer("Foydalanish: <code>/setpartner Sevgilingiz ismi</code>")
    await set_field(m.from_user.id, "partner", command.args.strip()[:30])
    await m.answer("✅ Saqlandi 💖")


@r.message(Command("setdate"))
async def cmd_setdate(m: Message, command: CommandObject):
    d = parse_date(command.args or "")
    if not d:
        return await m.answer("Foydalanish: <code>/setdate 2024-02-14</code> (YYYY-MM-DD yoki KK.OO.YYYY)")
    await set_field(m.from_user.id, "anniversary", d.isoformat())
    await m.answer("✅ Sana saqlandi 📅")


@r.message(Command("note"))
async def cmd_note(m: Message, command: CommandObject):
    if not command.args:
        return await m.answer("Foydalanish: <code>/note Bugun juda go'zal kun edi...</code>")
    await DB.execute("INSERT INTO notes(user_id,text,created) VALUES(?,?,?)",
                     (m.from_user.id, command.args.strip()[:500], int(time.time())))
    await DB.commit()
    await m.answer("📖 Daftarga yozildi 💕")


@r.message(Command("diary"))
async def cmd_diary(m: Message):
    await m.answer(await diary_text(m.from_user.id), reply_markup=K([[("🔙 Bosh menyu", "m:main")]]))


@r.my_chat_member(ChatMemberUpdatedFilter(member_status_changed=JOIN_TRANSITION))
async def on_join(ev: ChatMemberUpdated):
    if ev.chat.type != ChatType.PRIVATE:
        await ev.answer(box("💞 LOVE TIME 💞",
                            "Guruhga qo'shilganim uchun rahmat! 🌹\n"
                            "Sevishganlar: sevgan insoningiz xabariga <code>/pair</code> deb javob bering "
                            "yoki <code>/pair @username</code> yozing — va ajralmasdan o'ynang 💞"),
                        reply_markup=main_kb())


@r.my_chat_member(ChatMemberUpdatedFilter(member_status_changed=LEAVE_TRANSITION))
async def on_leave(ev: ChatMemberUpdated):
    if ev.chat.type == ChatType.PRIVATE:
        await DB.execute("UPDATE users SET started=0 WHERE user_id=?", (ev.chat.id,))
        await DB.commit()


def help_text():
    return box("ℹ️ YORDAM",
               "⭐ <b>Ball</b> o'yinlarda yutib yig'iladi. Ball bilan sovg'a yuborasiz.\n"
               "🎁 Sovg'a oluvchi uni 🗂 kolleksiyasiga qo'shadi va daraja oshadi.\n"
               "💌 <b>Sevgi xati</b> — bot orqali istagancha yozishish.\n"
               "💞 <b>Juftlik</b> — /pair orqali tanlanadi; guruhda va botda birga o'ynaysiz.\n\n"
               "<b>Buyruqlar</b>\n"
               "/menu /games /top /balance /bonus\n"
               "/pair — juftlik tanlash (xabarga reply yoki @username)\n"
               "/unpair — ajralish\n"
               "/gift @username — sovg'a (yoki xabarga reply)\n"
               "/collection — kolleksiya\n"
               "/love Ali Vali — sevgi foizi\n"
               "/setname /setpartner /setdate — profil\n"
               "/note matn, /diary — daftar")


@r.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery):
    await cb.answer()


@r.callback_query(F.data == "m:main")
async def cb_main(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    me, _ = await names(cb.from_user)
    await upd(cb, welcome(me, await balance(cb.from_user.id)), main_kb(), unlink=True)


@r.callback_query(F.data == "m:games")
async def cb_games(cb: CallbackQuery):
    text, mk = await games_menu_parts(cb.from_user.id, is_private(cb.message))
    await upd(cb, text, mk, unlink=True)


@r.callback_query(F.data == "m:romance")
async def cb_romance(cb: CallbackQuery):
    await upd(cb, box("💌 ROMANTIKA", "Yurakka yaqin narsalar shu yerda 🌹"), romance_kb(), unlink=True)


@r.callback_query(F.data == "m:help")
async def cb_help(cb: CallbackQuery):
    await upd(cb, help_text(), K([[("🔙 Bosh menyu", "m:main")]]), unlink=True)


# ════════════════════════════ BALL / BONUS ════════════════════════════
async def claim_bonus(uid):
    today = date.today().isoformat()
    row = await get_user(uid)
    if row and row["last_bonus"] == today:
        return 0
    amt = random.randint(5, 10)
    await DB.execute("UPDATE users SET balance=balance+?, last_bonus=? WHERE user_id=?", (amt, today, uid))
    await DB.commit()
    return amt


@r.callback_query(F.data == "b:daily")
async def cb_bonus(cb: CallbackQuery):
    amt = await claim_bonus(cb.from_user.id)
    me, _ = await names(cb.from_user)
    await upd(cb, welcome(me, await balance(cb.from_user.id)), main_kb(),
              f"🎁 +{amt}⭐ bonus!" if amt else "⏳ Bugungi bonusni olgansiz. Ertaga qaytib keling 💕", not amt)


# ════════════════════════════ REYTING ════════════════════════════
async def top_text(chat_id):
    cur = await DB.execute(
        "SELECT name,points,wins FROM scores WHERE chat_id=? ORDER BY points DESC LIMIT 10", (chat_id,))
    rows = await cur.fetchall()
    if not rows:
        return box("🏆 REYTING", "Hali ball yo'q. O'yin o'ynang va birinchi bo'ling! 🎮")
    medals = ["🥇", "🥈", "🥉"] + ["🔸"] * 7
    body = "\n".join(f"{medals[i]} <b>{esc(x['name'])}</b> — {x['points']} ball · {x['wins']} g'alaba"
                     for i, x in enumerate(rows))
    return box("🏆 REYTING", body)


@r.callback_query(F.data == "m:top")
async def cb_top(cb: CallbackQuery):
    await upd(cb, await top_text(cb.message.chat.id), K([BACK_G, [("🔙 Bosh menyu", "m:main")]]), unlink=True)


# ════════════════════════════ JUFTLIK (PAIR) ════════════════════════════
async def set_pair(a, b):
    now = int(time.time())
    await DB.execute("INSERT OR REPLACE INTO pairs(user_id,partner_id,since) VALUES(?,?,?)", (a, b, now))
    await DB.execute("INSERT OR REPLACE INTO pairs(user_id,partner_id,since) VALUES(?,?,?)", (b, a, now))
    for x, y in ((a, b), (b, a)):
        yr = await get_user(y)
        xr = await get_user(x)
        if xr and not xr["partner"]:
            await set_field(x, "partner", (yr["name"] or yr["tg_name"] or "Sevgilim")[:30])
    await DB.commit()


async def send_pair_request(m: Message, target):
    a = m.from_user
    if not target:
        return await m.answer("❗ Bunday foydalanuvchi topilmadi. U botga biror marta yozgan yoki guruhda yozgan bo'lishi kerak.")
    b = target["user_id"]
    tname = pdisplay(target)
    if b == a.id:
        return await m.answer("😄 O'zingizni tanlay olmaysiz!")
    if await get_partner(a.id):
        return await m.answer("💞 Sizda allaqachon juftlik bor. Avval /unpair qiling.")
    if await get_partner(b):
        return await m.answer(f"💔 <b>{esc(tname)}</b> allaqachon band.")
    text = (f"💞 <b>{esc(a.full_name)}</b>, <b>{esc(tname)}</b> ni sevgan insoni sifatida tanlamoqda!\n\n"
            f"<b>{esc(tname)}</b>, tasdiqlaysizmi?")
    kb = K([[("💖 Ha", f"pr:y:{a.id}:{b}"), ("💔 Yo'q", f"pr:n:{a.id}:{b}")]])
    if is_private(m):
        if not target["started"]:
            return await m.answer(f"❗ <b>{esc(tname)}</b> hali botga /start bosmagan. Unga havolani yuboring:\n{invite_link()}")
        try:
            await m.bot.send_message(b, text, reply_markup=kb)
        except (TelegramForbiddenError, TelegramBadRequest):
            return await m.answer("❗ So'rov yetib bormadi.")
        return await m.answer("✅ So'rov yuborildi. Tasdiqlashini kuting 💞")
    await m.answer(text, reply_markup=kb)


@r.message(Command("pair"))
async def cmd_pair(m: Message, command: CommandObject):
    target = None
    rp = m.reply_to_message
    if rp and rp.from_user and not rp.from_user.is_bot:
        await touch_user(rp.from_user, False)
        target = await get_user(rp.from_user.id)
    elif command.args:
        target = await find_user(command.args.split()[0])
    else:
        return await m.answer("💞 Sevgan insoningiz xabariga <code>/pair</code> deb javob bering "
                              "yoki <code>/pair @username</code> yozing.")
    await send_pair_request(m, target)


@r.message(Command("unpair"))
async def cmd_unpair(m: Message):
    p = await get_partner(m.from_user.id)
    if not p:
        return await m.answer("Sizda juftlik yo'q.")
    await m.answer(f"💔 <b>{esc(pdisplay(p))}</b> bilan juftlikni bekor qilasizmi?",
                   reply_markup=K([[("💔 Ha, ajralish", "c:unpair_y"), ("❌ Yo'q", "m:main")]]))


@r.callback_query(F.data == "c:unpair_y")
async def cb_unpair(cb: CallbackQuery):
    p = await get_partner(cb.from_user.id)
    if p:
        await DB.execute("DELETE FROM pairs WHERE user_id IN (?,?)", (cb.from_user.id, p["user_id"]))
        await DB.commit()
    await upd(cb, "💔 Juftlik bekor qilindi.", K([[("🔙 Bosh menyu", "m:main")]]))


@r.callback_query(F.data.startswith("pr:"))
async def cb_pair_answer(cb: CallbackQuery):
    _, ans, a, b = cb.data.split(":")
    a, b = int(a), int(b)
    if cb.from_user.id != b:
        return await cb.answer("Bu so'rov siz uchun emas 😉", show_alert=True)
    if ans == "n":
        return await upd(cb, "💔 So'rov rad etildi.", None)
    if await get_partner(a) or await get_partner(b):
        return await upd(cb, "❗ Kimdir allaqachon band.", None)
    await set_pair(a, b)
    ra, rb = await get_user(a), await get_user(b)
    await upd(cb, box("💞 YANGI JUFTLIK!", f"<b>{esc(pdisplay(ra))}</b> 💖 <b>{esc(pdisplay(rb))}</b>\n\n"
                      "Endi guruhda va botda ajralmasdan o'ynashingiz mumkin! 🎮"),
              K([BACK_G]), "💞 Tabriklaymiz!")
    try:
        await cb.bot.send_message(a, f"💞 <b>{esc(pdisplay(rb))}</b> so'rovingizni qabul qildi! "
                                     "Endi /games → «birga o'ynash» orqali o'ynang.")
    except (TelegramForbiddenError, TelegramBadRequest):
        pass


@r.callback_query(F.data == "c:pair")
async def cb_pair(cb: CallbackQuery, state: FSMContext):
    if not is_private(cb.message):
        return await cb.answer("Guruhda: sevgan insoningiz xabariga /pair deb javob bering yoki /pair @username yozing.",
                               show_alert=True)
    await state.set_state(Form.pair_user)
    await cb.message.answer("💞 Sevgan insoningizning <b>@username</b> ini yozing.\n"
                            "<i>U botga /start bosgan bo'lishi kerak. Bekor qilish: /cancel</i>")
    await cb.answer()


@r.message(Form.pair_user, F.text)
async def f_pair_user(m: Message, state: FSMContext):
    await state.clear()
    await send_pair_request(m, await find_user(m.text.split()[0]))


# ════════════════════════════ JUFTLIK PROFILI ════════════════════════════
async def couple_parts(u: User):
    row = await get_user(u.id)
    me = (row["name"] if row and row["name"] else None) or u.first_name
    pt = row["partner"] if row and row["partner"] else "— (sozlanmagan)"
    p = await get_partner(u.id)
    lines = [f"👤 Sen: <b>{esc(me)}</b>", f"💖 Sevgan insoning: <b>{esc(pt)}</b>"]
    if p:
        lines.append(f"💞 Juftlik: <b>{esc(pdisplay(p))}</b> ✅")
    if row and row["anniversary"]:
        d = date.fromisoformat(row["anniversary"])
        today = date.today()
        days = (today - d).days
        years, rem = divmod(days, 365)
        lines.append(f"📅 Boshlangan sana: <b>{d.strftime('%d.%m.%Y')}</b>")
        lines.append(f"⏳ Birgamiz: <b>{days} kun</b> ({years} yil {rem // 30} oy)")
        try:
            nxt = d.replace(year=today.year)
        except ValueError:
            nxt = d.replace(year=today.year, day=28)
        if nxt < today:
            nxt = nxt.replace(year=today.year + 1)
        left = (nxt - today).days
        lines.append("🎉 <b>Bugun yubileyingiz! Tabriklaymiz!</b>" if left == 0
                     else f"🎈 Keyingi yubileygacha: <b>{left} kun</b>")
    else:
        lines.append("📅 Sana: <i>belgilanmagan</i>")
    rows = [[("✏️ Sozlash", "c:setup")],
            [("💔 Ajralish", "c:unpair")] if p else [("💑 Juftlik tanlash", "c:pair")],
            [("🔙 Bosh menyu", "m:main")]]
    return box("💑 BIZNING JUFTLIK", "\n".join(lines)), K(rows)


@r.callback_query(F.data == "c:me")
async def cb_couple(cb: CallbackQuery):
    text, mk = await couple_parts(cb.from_user)
    await upd(cb, text, mk)


@r.callback_query(F.data == "c:unpair")
async def cb_unpair_ask(cb: CallbackQuery):
    await upd(cb, "💔 Juftlikni bekor qilasizmi?", K([[("💔 Ha", "c:unpair_y"), ("❌ Yo'q", "c:me")]]))


@r.callback_query(F.data == "c:setup")
async def cb_setup(cb: CallbackQuery, state: FSMContext):
    if not is_private(cb.message):
        return await cb.answer("Shaxsiy chatda sozlang yoki /setname, /setpartner, /setdate dan foydalaning.",
                               show_alert=True)
    await state.set_state(Form.me)
    await cb.message.answer("✏️ <b>Ismingiz nima?</b>\n<i>(bekor qilish: /cancel)</i>")
    await cb.answer()


@r.message(Form.me, F.text)
async def f_me(m: Message, state: FSMContext):
    await set_field(m.from_user.id, "name", m.text.strip()[:30])
    await state.set_state(Form.partner)
    await m.answer("💖 <b>Sevgan insoningizning ismi?</b>")


@r.message(Form.partner, F.text)
async def f_partner(m: Message, state: FSMContext):
    await set_field(m.from_user.id, "partner", m.text.strip()[:30])
    await state.set_state(Form.date)
    await m.answer("📅 <b>Qachondan beri birgasiz?</b>\nMasalan: <code>14.02.2024</code>\n"
                   "O'tkazib yuborish uchun <code>-</code> yozing.")


@r.message(Form.date, F.text)
async def f_date(m: Message, state: FSMContext):
    if m.text.strip() != "-":
        d = parse_date(m.text)
        if not d:
            return await m.answer("❗ Sana noto'g'ri. Masalan: <code>14.02.2024</code>")
        await set_field(m.from_user.id, "anniversary", d.isoformat())
    await state.clear()
    text, mk = await couple_parts(m.from_user)
    await m.answer(text, reply_markup=mk)


# ════════════════════════════ JUFTLIK REJIMI (BOTDA BIRGA O'YNASH) ════════════════════════════
@r.callback_query(F.data == "duo:menu")
async def duo_menu(cb: CallbackQuery):
    p = await get_partner(cb.from_user.id)
    if not p or not is_private(cb.message):
        return await cb.answer("Bu rejim shaxsiy chatda va juftlik tanlangandan keyin ishlaydi (/pair).", show_alert=True)
    rows = [[("❌⭕ Tic-Tac-Toe", "dg:ttt"), ("✊✋ Tosh-Qaychi", "dg:rps")],
            [("🎭 Haqiqat / Jasorat", "dg:td"), ("💬 Savollar", "dg:q")],
            [("🤔 Nimani tanlaysan?", "dg:wyr"), ("🎲 Kubik duyeli", "dg:dice")],
            [("🔢 Raqamni top", "dg:guess")], BACK_G]
    await upd(cb, box("💞 BIRGA O'YNASH",
                      f"O'yin <b>{esc(pdisplay(p))}</b> ning botida ham bir vaqtda ochiladi.\n"
                      "Har ikkingiz o'z telefoningizdan o'ynaysiz 💕"), K(rows))


async def duo_open(cb: CallbackQuery, p, kind, st, text, mk):
    if not p["started"]:
        await cb.answer("❗ Sevgilingiz botga /start bosmagan.", show_alert=True)
        return
    me, _ = await names(cb.from_user)
    try:
        m2 = await cb.bot.send_message(
            p["user_id"], f"💞 <b>{esc(me)}</b> sizni o'yinga taklif qildi!\n\n{text}", reply_markup=mk)
    except (TelegramForbiddenError, TelegramBadRequest):
        await cb.answer("❗ Sevgilingizga xabar yuborib bo'lmadi.", show_alert=True)
        return
    st["mirror"] = [p["user_id"], m2.message_id]
    await save_game(cb.message.chat.id, cb.message.message_id, kind, st)
    await edit(cb, text, mk)
    await cb.answer("💞 Taklif yuborildi!")


@r.callback_query(F.data.startswith("dg:"))
async def duo_start(cb: CallbackQuery):
    game = cb.data.split(":")[1]
    u = cb.from_user
    p = await get_partner(u.id)
    if not p:
        return await cb.answer("Avval juftlik tanlang: /pair", show_alert=True)
    me, _ = await names(u)
    pid, pname = p["user_id"], pdisplay(p)
    if game == "ttt":
        kind, st = "ttt", ttt_new("pvp", [u.id, me], [pid, pname])
        text, mk = ttt_view(st)
    elif game == "rps":
        kind, st = "rps", {"mode": "pvp", "p": {}, "only": [u.id, pid]}
        text, mk = box("✊✋✌️ TOSH-QAYCHI-QOG'OZ", "Ikkalangiz tanlaysiz — tanlov yashirin 🤫"), K([RPS_ROW, BACK_G])
    elif game == "td":
        kind, st = "td", {}
        text, mk = box("🎭 HAQIQAT YOKI JASORAT", "Tanlang: 🌹 haqiqat yoki 🔥 jasorat?"), TD_KB
    elif game == "q":
        kind, st = "q", {}
        text, mk = q_menu()
    elif game == "wyr":
        kind, st = "wyr", {"i": random.randrange(len(D.WYR)), "votes": {}}
        text, mk = wyr_view(st)
    elif game == "dice":
        kind, st = "dice", {"rolls": {}, "only": [u.id, pid]}
        text, mk = box("🎲 KUBIK DUYELI", "Kim katta son tashlasa — o'sha g'olib!"), K([[("🎲 Tashlash", "d:roll")], BACK_G])
    else:
        kind, st = "guess", {"n": random.randint(1, 12), "tries": 3, "wrong": [], "over": False}
        text, mk = guess_view(st)
    await duo_open(cb, p, kind, st, text, mk)


# ════════════════════════════ TIC-TAC-TOE ════════════════════════════
WINS = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]
SYM = {"X": "❌", "O": "⭕", "_": "⬜"}


def ttt_winner(bd):
    for a, b, c in WINS:
        if bd[a] != "_" and bd[a] == bd[b] == bd[c]:
            return bd[a]
    return "D" if "_" not in bd else None


def ttt_best(board, me, opp):
    def mm(bd, turn):
        w = ttt_winner(bd)
        if w == me:
            return 1
        if w == opp:
            return -1
        if w == "D":
            return 0
        nxt = opp if turn == me else me
        vals = [mm(bd[:i] + turn + bd[i + 1:], nxt) for i in range(9) if bd[i] == "_"]
        return max(vals) if turn == me else min(vals)

    best, moves = -2, []
    for i in range(9):
        if board[i] == "_":
            v = mm(board[:i] + me + board[i + 1:], opp)
            if v > best:
                best, moves = v, [i]
            elif v == best:
                moves.append(i)
    return random.choice(moves)


def ttt_bot_move(board):
    empty = [i for i, c in enumerate(board) if c == "_"]
    if random.random() < 0.3:  # ba'zan xato qiladi — sevgilingiz ham yutsin 😉
        return random.choice(empty)
    if len(empty) == 9:
        return 4
    return ttt_best(board, "O", "X")


def ttt_new(mode, x, o=None):
    return {"mode": mode, "board": "_" * 9, "turn": "X", "X": x, "O": o, "over": False, "win": None}


def ttt_view(st):
    X, O = st["X"], st["O"]
    pX = f"❌ <b>{esc(X[1])}</b>"
    pO = f"⭕ <b>{esc(O[1])}</b>" if O else "⭕ <i>kutilmoqda…</i>"
    if st["over"]:
        w = st["win"]
        status = ("🤝 <b>Durang!</b> Ikkalangiz ham zo'rsiz 💞" if w == "D"
                  else f"🏆 <b>G'olib: {esc(st[w][1])}</b> {SYM[w]} 🎉")
    elif st["mode"] == "pvp" and not O:
        status = "⏳ Ikkinchi o'yinchi <b>Qo'shilish</b> tugmasini bossin"
    else:
        t = st["turn"]
        status = f"👉 Navbat: {SYM[t]} <b>{esc(st[t][1])}</b>"
    active = not st["over"] and not (st["mode"] == "pvp" and not O)
    rows = []
    for rr in range(3):
        row = []
        for c in range(3):
            i = rr * 3 + c
            v = st["board"][i]
            row.append((SYM[v], f"t:c:{i}" if (active and v == "_") else "noop"))
        rows.append(row)
    if st["mode"] == "pvp" and not O:
        rows.append([("🤝 Qo'shilish", "t:join")])
    rows.append([("🔄 Yana o'ynash", "t:again"), ("🎮 O'yinlar", "m:games")] if st["over"] else BACK_G)
    return box("❌⭕ TIC-TAC-TOE", f"{pX}\n{pO}\n\n{status}"), K(rows)


async def ttt_award(chat_id, st):
    if st["mode"] == "hot":
        return
    w = st["win"]
    if w == "D":
        for s in ("X", "O"):
            p = st[s]
            if p and p[0]:
                await add_score(chat_id, p[0], p[1], 1)
    else:
        p = st[w]
        if p[0]:
            await add_score(chat_id, p[0], p[1], 3, True)


async def ttt_after(chat_id, st):
    w = ttt_winner(st["board"])
    if w:
        st["over"], st["win"] = True, w
        await ttt_award(chat_id, st)
    else:
        st["turn"] = "O" if st["turn"] == "X" else "X"


@r.callback_query(F.data == "g:ttt")
async def g_ttt(cb: CallbackQuery):
    if is_private(cb.message):
        rows = [[("🤖 Bot bilan", "t:m:bot")], [("👫 Ikkimiz bitta telefonda", "t:m:hot")]]
        info = "Botga qarshi yoki sevgilingiz bilan navbatma-navbat bitta telefonda o'ynang."
    else:
        rows = [[("👫 Ikki o'yinchi", "t:m:pvp")]]
        if await get_partner(cb.from_user.id):
            rows.append([("💞 Sevgilim bilan", "t:m:love")])
        rows.append([("🤖 Botga qarshi", "t:m:bot")])
        info = "Ikki o'yinchi o'z telefonidan o'ynaydi."
    rows.append(BACK_G)
    await upd(cb, box("❌⭕ TIC-TAC-TOE", info), K(rows))


@r.callback_query(F.data.startswith("t:m:"))
async def ttt_mode(cb: CallbackQuery):
    mode = cb.data.split(":")[2]
    u = cb.from_user
    me, pt = await names(u)
    if mode == "bot":
        st = ttt_new("bot", [u.id, me], [0, "🤖 Bot"])
    elif mode == "hot":
        st = ttt_new("hot", [u.id, me], [0, pt or "Sevgilim 💖"])
    elif mode == "love":
        p = await get_partner(u.id)
        if not p:
            return await cb.answer("Avval juftlik tanlang: /pair", show_alert=True)
        st = ttt_new("pvp", [u.id, u.full_name], [p["user_id"], pdisplay(p)])
    else:
        st = ttt_new("pvp", [u.id, u.full_name])
    await save_game(cb.message.chat.id, cb.message.message_id, "ttt", st)
    text, mk = ttt_view(st)
    await upd(cb, text, mk)


@r.callback_query(F.data == "t:join")
async def ttt_join(cb: CallbackQuery):
    key = (cb.message.chat.id, cb.message.message_id)
    async with await game_lock(*key):
        kind, st = await load_game(*key)
        if kind != "ttt" or st["mode"] != "pvp" or st["O"]:
            return await cb.answer("O'yin to'la yoki tugagan", show_alert=True)
        if cb.from_user.id == st["X"][0]:
            return await cb.answer("Sherik kerak! Do'stingiz bossin 😉", show_alert=True)
        st["O"] = [cb.from_user.id, cb.from_user.full_name]
        await save_game(*key, "ttt", st)
        text, mk = ttt_view(st)
        await upd(cb, text, mk, "Qo'shildingiz! 🎉")


@r.callback_query(F.data.startswith("t:c:"))
async def ttt_move(cb: CallbackQuery):
    i = int(cb.data.split(":")[2])
    key = (cb.message.chat.id, cb.message.message_id)
    async with await game_lock(*key):
        kind, st = await load_game(*key)
        if kind != "ttt" or st["over"]:
            return await cb.answer("O'yin tugagan")
        if st["mode"] == "pvp" and not st["O"]:
            return await cb.answer("Avval ikkinchi o'yinchi qo'shilsin 🤝", show_alert=True)
        t = st["turn"]
        if st["mode"] != "hot" and cb.from_user.id != st[t][0]:
            return await cb.answer("Hozir sizning navbatingiz emas ⏳")
        if st["board"][i] != "_":
            return await cb.answer()
        b = st["board"]
        st["board"] = b[:i] + t + b[i + 1:]
        await ttt_after(key[0], st)
        if st["mode"] == "bot" and not st["over"]:
            j = ttt_bot_move(st["board"])
            b = st["board"]
            st["board"] = b[:j] + "O" + b[j + 1:]
            await ttt_after(key[0], st)
        await save_game(*key, "ttt", st)
        text, mk = ttt_view(st)
        await upd(cb, text, mk)


@r.callback_query(F.data == "t:again")
async def ttt_again(cb: CallbackQuery):
    key = (cb.message.chat.id, cb.message.message_id)
    async with await game_lock(*key):
        kind, st = await load_game(*key)
        if kind != "ttt" or not st["over"]:
            return await cb.answer("Yangi o'yin boshlang", show_alert=True)
        new = (ttt_new("pvp", st["O"], st["X"]) if st["mode"] == "pvp" and st["O"]
               else ttt_new(st["mode"], st["X"], st["O"]))
        if st.get("mirror"):
            new["mirror"] = st["mirror"]
        await save_game(*key, "ttt", new)
        text, mk = ttt_view(new)
        await upd(cb, text, mk)


# ════════════════════════════ TOSH-QAYCHI-QOG'OZ ════════════════════════════
RPS = {"rock": "✊ Tosh", "paper": "✋ Qog'oz", "scissors": "✌️ Qaychi"}
BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}
RPS_ROW = [("✊", "r:c:rock"), ("✋", "r:c:paper"), ("✌️", "r:c:scissors")]


@r.callback_query(F.data == "g:rps")
async def g_rps(cb: CallbackQuery):
    rows = [[("🤖 Bot bilan", "r:m:bot")]]
    if not is_private(cb.message):
        rows.append([("👫 Ikki o'yinchi", "r:m:pvp")])
        if await get_partner(cb.from_user.id):
            rows.append([("💞 Sevgilim bilan", "r:m:love")])
    rows.append(BACK_G)
    await upd(cb, box("✊✋✌️ TOSH-QAYCHI-QOG'OZ", "Rejimni tanlang:"), K(rows))


@r.callback_query(F.data.startswith("r:m:"))
async def rps_mode(cb: CallbackQuery):
    mode = cb.data.split(":")[2]
    u = cb.from_user
    st = {"mode": "bot" if mode == "bot" else "pvp", "p": {}}
    info = "Tanlang! 👇"
    if mode == "love":
        p = await get_partner(u.id)
        if not p:
            return await cb.answer("Avval juftlik tanlang: /pair", show_alert=True)
        st["only"] = [u.id, p["user_id"]]
        info = "💞 Faqat siz va sevgilingiz o'ynaydi. Tanlov yashirin 🤫"
    elif mode == "pvp":
        info = "Ikkala o'yinchi tanlaydi — tanlov yashirin qoladi 🤫"
    await save_game(cb.message.chat.id, cb.message.message_id, "rps", st)
    await upd(cb, box("✊✋✌️ TOSH-QAYCHI-QOG'OZ", info), K([RPS_ROW, BACK_G]))


@r.callback_query(F.data == "r:again")
async def rps_again(cb: CallbackQuery):
    key = (cb.message.chat.id, cb.message.message_id)
    kind, st = await load_game(*key)
    if kind != "rps":
        return await cb.answer("Yangi o'yin boshlang", show_alert=True)
    st["p"] = {}
    await save_game(*key, "rps", st)
    await upd(cb, box("✊✋✌️ TOSH-QAYCHI-QOG'OZ", "Yana tanlang! Tanlov yashirin 🤫"), K([RPS_ROW, BACK_G]))


def rps_result(a, b):
    if a == b:
        return 0
    return 1 if BEATS[a] == b else 2


@r.callback_query(F.data.startswith("r:c:"))
async def rps_choice(cb: CallbackQuery):
    ch = cb.data.split(":")[2]
    chat, mid = cb.message.chat.id, cb.message.message_id
    u = cb.from_user
    async with await game_lock(chat, mid):
        kind, st = await load_game(chat, mid)
        if kind != "rps":
            return await cb.answer("Yangi o'yin boshlang", show_alert=True)
        if st["mode"] == "bot":
            bc = random.choice(list(RPS))
            res = rps_result(ch, bc)
            verdict = ("🤝 <b>Durang!</b>", f"🏆 <b>{esc(u.full_name)} yutdi!</b> 🎉", "🤖 <b>Bot yutdi!</b> 😄")[res]
            if res == 1:
                await add_score(chat, u.id, u.full_name, 2, True)
            body = f"{esc(u.full_name)}: {RPS[ch]}\n🤖 Bot: {RPS[bc]}\n\n{verdict}"
            return await upd(cb, box("✊✋✌️ NATIJA", body), K([RPS_ROW, BACK_G]))
        if st.get("only") and u.id not in st["only"]:
            return await cb.answer("Bu o'yin faqat juftlik uchun 💞", show_alert=True)
        p = st["p"]
        uid = str(u.id)
        if uid not in p:
            if len(p) >= 2:
                return await cb.answer("O'yin to'la", show_alert=True)
            p[uid] = [u.full_name, None]
        if p[uid][1]:
            return await cb.answer("Siz allaqachon tanladingiz ✅")
        p[uid][1] = ch
        await save_game(chat, mid, "rps", st)
        pl = list(p.values())
        if len(pl) < 2 or not all(x[1] for x in pl):
            who = ", ".join(f"✅ {esc(x[0])}" for x in pl)
            await sync(cb, box("✊✋✌️ TOSH-QAYCHI-QOG'OZ", f"{who}\n\n⏳ Ikkinchi o'yinchi tanlashi kerak…"),
                       K([RPS_ROW, BACK_G]))
            return await cb.answer("Tanlov qabul qilindi ✅ (yashirin)")
        (n1, c1), (n2, c2) = pl
        res = rps_result(c1, c2)
        if res == 0:
            verdict = "🤝 <b>Durang!</b>"
        else:
            wn = n1 if res == 1 else n2
            wid = int(list(p.keys())[0 if res == 1 else 1])
            verdict = f"🏆 <b>{esc(wn)} yutdi!</b> 🎉"
            await add_score(chat, wid, wn, 2, True)
        body = f"{esc(n1)}: {RPS[c1]}\n{esc(n2)}: {RPS[c2]}\n\n{verdict}"
        await upd(cb, box("✊✋✌️ NATIJA", body), K([[("🔄 Yana", "r:again")], BACK_G]))


# ════════════════════════════ HAQIQAT / JASORAT ════════════════════════════
TD_KB = K([[("🌹 Haqiqat", "td:t"), ("🔥 Jasorat", "td:d")], [("🎲 Tasodifiy", "td:r")], BACK_G])


@r.callback_query(F.data == "g:td")
async def g_td(cb: CallbackQuery):
    await upd(cb, box("🎭 HAQIQAT YOKI JASORAT", "Tanlang: 🌹 haqiqatni aytasizmi yoki 🔥 jasorat qilasizmi?"), TD_KB)


@r.callback_query(F.data.startswith("td:"))
async def td_pick(cb: CallbackQuery):
    k = cb.data.split(":")[1]
    if k == "r":
        k = random.choice("td")
    who = esc(cb.from_user.full_name)
    if k == "t":
        text = box("🌹 HAQIQAT", f"<b>{who}</b> uchun savol:\n\n💬 <i>{random.choice(D.TRUTHS)}</i>")
    else:
        text = box("🔥 JASORAT", f"<b>{who}</b> uchun topshiriq:\n\n🎯 <i>{random.choice(D.DARES)}</i>")
    await upd(cb, text, TD_KB)


# ════════════════════════════ SAVOLLAR ════════════════════════════
def q_menu():
    rows = [[(v[0], f"q:{k}")] for k, v in D.QUESTIONS.items()]
    rows.append(BACK_G)
    return box("💬 SAVOLLAR", "Qaysi mavzuda suhbatlashamiz?"), K(rows)


@r.callback_query(F.data == "g:q")
async def g_q(cb: CallbackQuery):
    text, mk = q_menu()
    await upd(cb, text, mk)


@r.callback_query(F.data.startswith("q:"))
async def q_pick(cb: CallbackQuery):
    key = cb.data.split(":")[1]
    title, qs = D.QUESTIONS[key]
    text = box(title.upper(), f"💭 <i>{random.choice(qs)}</i>")
    await upd(cb, text, K([[("➡️ Keyingi savol", f"q:{key}")], [("📚 Mavzular", "g:q")], BACK_G]))


# ════════════════════════════ NIMANI TANLAYSAN ════════════════════════════
def wyr_view(st):
    a, b = D.WYR[st["i"]]
    votes = st["votes"]
    body = f"🅰️ {a}\n🅱️ {b}"
    if votes:
        la = [esc(v[0]) for v in votes.values() if v[1] == "a"]
        lb = [esc(v[0]) for v in votes.values() if v[1] == "b"]
        body += f"\n\n🅰️ {', '.join(la) or '—'}\n🅱️ {', '.join(lb) or '—'}"
        if len(votes) >= 2:
            same = len({v[1] for v in votes.values()}) == 1
            body += "\n\n💞 <b>Fikrlaringiz bir xil!</b>" if same else "\n\n😄 <b>Har kimning o'z didi bor!</b>"
    return box("🤔 NIMANI TANLAYSAN?", body), K([[("🅰️", "w:a"), ("🅱️", "w:b")], [("➡️ Keyingisi", "w:new")], BACK_G])


@r.callback_query(F.data.in_({"g:wyr", "w:new"}))
async def wyr_new(cb: CallbackQuery):
    chat, mid = cb.message.chat.id, cb.message.message_id
    st = await inherit(chat, mid, {"i": random.randrange(len(D.WYR)), "votes": {}})
    await save_game(chat, mid, "wyr", st)
    text, mk = wyr_view(st)
    await upd(cb, text, mk)


@r.callback_query(F.data.in_({"w:a", "w:b"}))
async def wyr_vote(cb: CallbackQuery):
    key = (cb.message.chat.id, cb.message.message_id)
    async with await game_lock(*key):
        kind, st = await load_game(*key)
        if kind != "wyr":
            return await cb.answer("Yangi savol oling", show_alert=True)
        st["votes"][str(cb.from_user.id)] = [cb.from_user.full_name, cb.data[-1]]
        await save_game(*key, "wyr", st)
        text, mk = wyr_view(st)
        await upd(cb, text, mk, "Tanlov qabul qilindi ✅")


# ════════════════════════════ VIKTORINA ════════════════════════════
@r.callback_query(F.data == "g:quiz")
async def g_quiz(cb: CallbackQuery):
    q, ok, wrong, expl = random.choice(D.QUIZ)
    opts = [ok] + list(wrong)
    random.shuffle(opts)
    msg = await cb.bot.send_poll(
        chat_id=cb.message.chat.id, question=q, options=opts, type="quiz",
        correct_option_id=opts.index(ok), explanation=expl, is_anonymous=False,
        reply_markup=K([[("➡️ Keyingi savol", "g:quiz")], BACK_G]))
    await DB.execute("INSERT OR REPLACE INTO polls(poll_id,chat_id,correct) VALUES(?,?,?)",
                     (msg.poll.id, cb.message.chat.id, opts.index(ok)))
    await DB.commit()
    await cb.answer("🧠 To'g'ri javob +2⭐")


@r.poll_answer()
async def on_poll_answer(pa: PollAnswer):
    if pa.user is None or not pa.option_ids:
        return
    cur = await DB.execute("SELECT chat_id,correct FROM polls WHERE poll_id=?", (pa.poll_id,))
    row = await cur.fetchone()
    if row and pa.option_ids[0] == row["correct"]:
        await add_score(row["chat_id"], pa.user.id, pa.user.full_name, 2, True)


# ════════════════════════════ KUBIK DUYELI ════════════════════════════
@r.callback_query(F.data == "g:dice")
async def g_dice(cb: CallbackQuery):
    chat, mid = cb.message.chat.id, cb.message.message_id
    st = await inherit(chat, mid, {"rolls": {}})
    await save_game(chat, mid, "dice", st)
    rows = [[("🎲 Tashlash", "d:roll")]]
    if is_private(cb.message):
        info = "Sen va 🤖 Bot kubik tashlaysizlar."
    else:
        info = "Ikki o'yinchi ham <b>Tashlash</b> tugmasini bosadi."
        if await get_partner(cb.from_user.id):
            rows.append([("💞 Faqat sevgilim bilan", "d:love")])
    rows.append(BACK_G)
    await upd(cb, box("🎲 KUBIK DUYELI", f"Kim katta son tashlasa — o'sha g'olib!\n{info}"), K(rows))


@r.callback_query(F.data == "d:love")
async def dice_love(cb: CallbackQuery):
    p = await get_partner(cb.from_user.id)
    if not p:
        return await cb.answer("Avval juftlik tanlang: /pair", show_alert=True)
    await save_game(cb.message.chat.id, cb.message.message_id, "dice", {"rolls": {}, "only": [cb.from_user.id, p["user_id"]]})
    await upd(cb, box("🎲 KUBIK DUYELI", "💞 Faqat siz va sevgilingiz o'ynaydi.\nIkkalangiz <b>Tashlash</b> ni bosing!"),
              K([[("🎲 Tashlash", "d:roll")], BACK_G]))


@r.callback_query(F.data == "d:roll")
async def dice_roll(cb: CallbackQuery):
    chat, mid = cb.message.chat.id, cb.message.message_id
    u = cb.from_user
    again = K([[("🎲 Yana tashlash", "d:roll")], BACK_G])
    async with await game_lock(chat, mid):
        kind, st = await load_game(chat, mid)
        if kind != "dice":
            return await cb.answer("Yangi o'yin boshlang", show_alert=True)
        if is_private(cb.message) and not st.get("mirror"):
            await cb.answer("🎲 Tashlayapman…")
            me, _ = await names(u)
            a = await cb.bot.send_dice(chat)
            await asyncio.sleep(3.5)
            b = await cb.bot.send_dice(chat)
            await asyncio.sleep(3.5)
            players = [[me, a.dice.value, u.id], ["🤖 Bot", b.dice.value, 0]]
        else:
            if st.get("only") and u.id not in st["only"]:
                return await cb.answer("Bu o'yin faqat juftlik uchun 💞", show_alert=True)
            uid = str(u.id)
            if uid in st["rolls"]:
                return await cb.answer("Siz tashlab bo'ldingiz 🎲")
            if len(st["rolls"]) >= 2:
                return await cb.answer("O'yin to'la", show_alert=True)
            await cb.answer("🎲")
            m = await cb.bot.send_dice(chat)
            st["rolls"][uid] = [u.full_name, m.dice.value, u.id]
            await save_game(chat, mid, "dice", st)
            await asyncio.sleep(3.5)
            if len(st["rolls"]) < 2:
                return await sync(cb, box("🎲 KUBIK DUYELI",
                                          f"✅ <b>{esc(u.full_name)}</b> tashladi.\n⏳ Ikkinchi o'yinchi navbati…"),
                                  K([[("🎲 Tashlash", "d:roll")], BACK_G]))
            players = list(st["rolls"].values())
        (n1, v1, i1), (n2, v2, i2) = players
        if v1 == v2:
            verdict = "🤝 <b>Durang!</b> Yana tashlab ko'ring."
        else:
            wn, wid = (n1, i1) if v1 > v2 else (n2, i2)
            verdict = f"🏆 <b>{esc(wn)} yutdi!</b> 🎉"
            if wid:
                await add_score(chat, wid, wn, 2, True)
        st["rolls"] = {}
        await save_game(chat, mid, "dice", st)
        await sync(cb, box("🎲 NATIJA", f"{esc(n1)}: <b>{v1}</b>\n{esc(n2)}: <b>{v2}</b>\n\n{verdict}"), again)


# ════════════════════════════ RAQAMNI TOP ════════════════════════════
def guess_view(st, note=""):
    rows = []
    for rr in range(3):
        row = []
        for c in range(4):
            k = rr * 4 + c + 1
            if st["over"]:
                row.append(("💖" if k == st["n"] else "▫️", "noop"))
            elif k in st["wrong"]:
                row.append(("✖️", "noop"))
            else:
                row.append((str(k), f"n:{k}"))
        rows.append(row)
    rows.append([("🔄 Yana", "g:guess"), ("🎮 O'yinlar", "m:games")] if st["over"] else BACK_G)
    hearts = "💗" * st["tries"] or "—"
    body = f"Men 1 dan 12 gacha son o'yladim 🤭\nUrinishlar: {hearts}"
    if note:
        body += f"\n\n{note}"
    return box("🔢 RAQAMNI TOP", body), K(rows)


@r.callback_query(F.data == "g:guess")
async def g_guess(cb: CallbackQuery):
    chat, mid = cb.message.chat.id, cb.message.message_id
    st = await inherit(chat, mid, {"n": random.randint(1, 12), "tries": 3, "wrong": [], "over": False})
    await save_game(chat, mid, "guess", st)
    text, mk = guess_view(st)
    await upd(cb, text, mk)


@r.callback_query(F.data.startswith("n:"))
async def guess_pick(cb: CallbackQuery):
    k = int(cb.data.split(":")[1])
    key = (cb.message.chat.id, cb.message.message_id)
    async with await game_lock(*key):
        kind, st = await load_game(*key)
        if kind != "guess" or st["over"]:
            return await cb.answer("O'yin tugagan")
        u = cb.from_user
        if k == st["n"]:
            st["over"] = True
            await add_score(key[0], u.id, u.full_name, 3, True)
            note = f"🎉 <b>{esc(u.full_name)} topdi!</b> +3⭐"
        else:
            st["tries"] -= 1
            st["wrong"].append(k)
            if st["tries"] <= 0:
                st["over"] = True
                note = f"😅 Urinishlar tugadi. Son: <b>{st['n']}</b>"
            else:
                note = "⬆️ Kattaroq!" if k < st["n"] else "⬇️ Kichikroq!"
        await save_game(*key, "guess", st)
        text, mk = guess_view(st, note)
        await upd(cb, text, mk)


# ════════════════════════════ ROMANTIKA ════════════════════════════
def love_percent(a, b):
    key = "".join(sorted([a.strip().lower(), b.strip().lower()]))
    return 60 + int(hashlib.md5(key.encode()).hexdigest(), 16) % 41


def love_card(a, b):
    p = love_percent(a, b)
    bar = "❤️" * (p // 10) + "🤍" * (10 - p // 10)
    verdict = next(t for lim, t in D.VERDICTS if p >= lim)
    return box("💘 SEVGI FOIZI", f"<b>{esc(a)}</b> 💞 <b>{esc(b)}</b>\n\n{bar}\n<b>{p}%</b>\n\n<i>{verdict}</i>")


@r.callback_query(F.data == "l:pct")
async def l_pct(cb: CallbackQuery):
    me, pt = await names(cb.from_user)
    if not pt:
        return await cb.answer("Avval 💑 Bizning juftlik bo'limida ismlarni sozlang yoki /love Ali Vali yozing.",
                               show_alert=True)
    await upd(cb, love_card(me, pt), K([BACK_R]))


@r.callback_query(F.data == "l:comp")
async def l_comp(cb: CallbackQuery):
    _, pt = await names(cb.from_user)
    text = box("🌹 KOMPLIMENT", random.choice(D.COMPLIMENTS).format(n=esc(pt or "Jonim")))
    await upd(cb, text, K([[("🌹 Yana", "l:comp")], BACK_R]))


@r.callback_query(F.data == "l:fortune")
async def l_fortune(cb: CallbackQuery):
    body = (f"🔮 {random.choice(D.FORTUNES)}\n\n"
            f"🎨 Omadli rang: <b>{random.choice(D.COLORS)}</b>\n"
            f"🔢 Omadli son: <b>{random.randint(1, 99)}</b>\n"
            f"💞 Bugungi sevgi darajasi: <b>{random.randint(80, 100)}%</b>")
    await upd(cb, box("🔮 SEVGI FOLBINI", body), K([[("🔮 Yana", "l:fortune")], BACK_R]))


# ════════════════════════════ SEVGI XATI (YOZISHISH) ════════════════════════════
@r.callback_query(F.data == "l:letter")
async def l_letter(cb: CallbackQuery):
    await upd(cb, box("💌 SEVGI XATI",
                      "💌 <b>Tayyor xat</b> — chiroyli tayyor matn\n"
                      "✍️ <b>Xat yozish</b> — sevgan insoningizga o'z so'zlaringiz bilan yozing; "
                      "u botda javob beradi va istagancha yozishasiz."),
              K([[("💌 Tayyor xat", "l:rand")], [("✍️ Xat yozish", "lt:new")], BACK_R]))


@r.callback_query(F.data == "l:rand")
async def l_rand(cb: CallbackQuery):
    me, pt = await names(cb.from_user)
    text = random.choice(D.LETTERS).format(n=esc(pt or "Jonim"), m=esc(me))
    await upd(cb, text, K([[("💌 Yana xat", "l:rand")], [("🔙 Sevgi xati", "l:letter")]]))


async def start_letter(state: FSMContext, target_id, target_name):
    await state.set_state(Form.letter)
    await state.update_data(to=target_id, to_name=target_name)


async def letter_prompt(msg: Message, name):
    await msg.answer(f"✍️ <b>{esc(name)}</b> ga yozing — matn, rasm, ovoz, stiker, hammasi bo'ladi 💌\n"
                     "Istagancha yozishingiz mumkin.\n<i>Tugatish: /cancel</i>",
                     reply_markup=K([[("🚪 Tugatish", "lt:end")]]))


@r.callback_query(F.data == "lt:new")
async def lt_new(cb: CallbackQuery, state: FSMContext):
    if not is_private(cb.message):
        return await cb.answer("Xat yozish uchun botga shaxsiy chatda kiring 💌", show_alert=True)
    p = await get_partner(cb.from_user.id)
    if p:
        return await upd(cb, box("✍️ KIMGA YOZAMIZ?", "Sevgan insoningizgami yoki boshqagami?"),
                         K([[(f"💞 {pdisplay(p)[:20]}", f"lt:to:{p['user_id']}")],
                            [("👤 Boshqa @username", "lt:user")], [("🔙 Sevgi xati", "l:letter")]]))
    await state.set_state(Form.letter_user)
    await cb.message.answer("✍️ Kimga yozamiz? <b>@username</b> yuboring.\n"
                            "<i>U botga /start bosgan bo'lishi kerak. Bekor qilish: /cancel</i>")
    await cb.answer()


@r.callback_query(F.data == "lt:user")
async def lt_user(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Form.letter_user)
    await cb.message.answer("👤 <b>@username</b> yuboring. <i>(bekor qilish: /cancel)</i>")
    await cb.answer()


@r.callback_query(F.data.startswith("lt:to:"))
async def lt_to(cb: CallbackQuery, state: FSMContext):
    to = int(cb.data.split(":")[2])
    row = await get_user(to)
    if not row or not row["started"]:
        return await cb.answer("❗ U botga /start bosmagan.", show_alert=True)
    await start_letter(state, to, pdisplay(row))
    await letter_prompt(cb.message, pdisplay(row))
    await cb.answer()


@r.message(Form.letter_user, F.text)
async def f_letter_user(m: Message, state: FSMContext):
    row = await find_user(m.text.split()[0])
    if not row:
        return await m.answer("❗ Bunday foydalanuvchi topilmadi. Boshqa @username yuboring yoki /cancel.")
    if row["user_id"] == m.from_user.id:
        return await m.answer("😄 O'zingizga yozmoqchimisiz? Boshqa @username yuboring.")
    if not row["started"]:
        return await m.answer(f"❗ <b>{esc(pdisplay(row))}</b> hali botga /start bosmagan.\n"
                              f"Unga havolani yuboring: {invite_link()}")
    if await is_blocked(m.from_user.id, row["user_id"]):
        return await m.answer("🚫 Bu foydalanuvchiga yozib bo'lmaydi.")
    await start_letter(state, row["user_id"], pdisplay(row))
    await letter_prompt(m, pdisplay(row))


@r.message(Form.letter)
async def f_letter(m: Message, state: FSMContext):
    d = await state.get_data()
    to = d.get("to")
    if not to:
        await state.clear()
        return
    if m.text and m.text.startswith("/"):
        return await m.answer("Tugatish: /cancel")
    if m.text and len(m.text) > 3500:
        return await m.answer("❗ Matn juda uzun. Qisqaroq yozing.")
    if await is_blocked(m.from_user.id, to):
        await state.clear()
        return await m.answer("🚫 Bu foydalanuvchiga yozib bo'lmaydi.")
    me, _ = await names(m.from_user)
    kb = K([[("↩️ Javob yozish", f"lt:re:{m.from_user.id}"), ("🚫 Bloklash", f"bl:{m.from_user.id}")]])
    head = f"💌 <b>{esc(me)}</b> sizga xat yo'lladi:"
    try:
        if m.text:
            await m.bot.send_message(to, f"{head}\n\n{esc(m.text)}", reply_markup=kb)
        else:
            await m.bot.send_message(to, head)
            await m.bot.copy_message(to, m.chat.id, m.message_id, reply_markup=kb)
    except (TelegramForbiddenError, TelegramBadRequest):
        await state.clear()
        return await m.answer("❗ Xat yetib bormadi (u botni to'xtatgan bo'lishi mumkin).")
    await m.answer("✅ Yuborildi 💌", reply_markup=K([[("🚪 Tugatish", "lt:end")]]))


@r.callback_query(F.data.startswith("lt:re:"))
async def lt_reply(cb: CallbackQuery, state: FSMContext):
    to = int(cb.data.split(":")[2])
    row = await get_user(to)
    if not is_private(cb.message):
        return await cb.answer("Javob yozish uchun shaxsiy chatda bosing.", show_alert=True)
    await start_letter(state, to, pdisplay(row))
    await letter_prompt(cb.message, pdisplay(row))
    await cb.answer()


@r.callback_query(F.data == "lt:end")
async def lt_end(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.answer("🚪 Yozishma tugadi. Yangi xat kelsa, «Javob yozish» ni bosing 💞", reply_markup=main_kb())
    await cb.answer()


@r.callback_query(F.data.startswith("bl:"))
async def cb_block(cb: CallbackQuery):
    bid = int(cb.data.split(":")[1])
    await DB.execute("INSERT OR IGNORE INTO blocks(user_id,blocked_id) VALUES(?,?)", (cb.from_user.id, bid))
    await DB.commit()
    await cb.answer("🚫 Bloklandi. U endi sizga xat va sovg'a yubora olmaydi.", show_alert=True)


# ════════════════════════════ SOVG'ALAR ════════════════════════════
def gift_rows(make_cb):
    items = [(f"{v[0]} {v[1]} · {v[3]}⭐", make_cb(k)) for k, v in D.GIFTS.items()]
    return [items[i:i + 2] for i in range(0, len(items), 2)]


async def do_gift(bot: Bot, sender: User, to_row, key):
    emoji, gname, gmsg, price = D.GIFTS[key]
    if not to_row:
        return False, "❗ Foydalanuvchi topilmadi."
    to_id, tname = to_row["user_id"], pdisplay(to_row)
    if to_id == sender.id:
        return False, "😄 O'zingizga sovg'a yubora olmaysiz."
    if not to_row["started"]:
        return False, (f"❗ <b>{esc(tname)}</b> hali botga /start bosmagan, shuning uchun sovg'a yuborilmadi.\n"
                       f"Unga havolani yuboring: {invite_link()}")
    if await is_blocked(sender.id, to_id):
        return False, "🚫 Bu foydalanuvchiga sovg'a yubora olmaysiz."
    if not await spend(sender.id, price):
        bal = await balance(sender.id)
        return False, (f"❗ Ball yetarli emas: kerak <b>{price}⭐</b>, sizda <b>{bal}⭐</b>.\n"
                       "O'yin o'ynab ball yig'ing 🎮 (🎁 kunlik bonusni ham oling)")
    cur = await DB.execute("INSERT INTO gifts(from_id,to_id,gift,price,created) VALUES(?,?,?,?,?)",
                           (sender.id, to_id, key, price, int(time.time())))
    gid = cur.lastrowid
    await DB.commit()
    me, _ = await names(sender)
    handle = f" (@{sender.username})" if sender.username else ""
    text = box("🎁 SIZGA SOVG'A YUBORILDI!",
               f"{emoji}  {emoji}  {emoji}\n\n<b>{esc(me)}</b>{handle} sizga <b>{gname}</b> sovg'a qildi!\n\n<i>{gmsg}</i>")
    kb = K([[("📥 Kolleksiyaga qo'shish", f"gc:{gid}")],
            [("💌 Javob yozish", f"lt:re:{sender.id}"), ("🚫 Bloklash", f"bl:{sender.id}")]])
    try:
        await bot.send_message(to_id, text, reply_markup=kb)
    except (TelegramForbiddenError, TelegramBadRequest):
        await DB.execute("DELETE FROM gifts WHERE id=?", (gid,))
        await DB.execute("UPDATE users SET started=0 WHERE user_id=?", (to_id,))
        await DB.commit()
        await add_balance(sender.id, price)
        return False, "❗ Sovg'a yetib bormadi (foydalanuvchi botni to'xtatgan). Ballaringiz qaytarildi."
    bal = await balance(sender.id)
    return True, (f"✅ {emoji} <b>{gname}</b> ➜ <b>{esc(tname)}</b> ga yuborildi!\n"
                  f"⭐ Qolgan balans: <b>{bal}</b>")


@r.callback_query(F.data == "l:gift")
async def l_gift(cb: CallbackQuery):
    if not is_private(cb.message):
        return await cb.answer("Guruhda: /gift @username yozing yoki xabarga /gift deb javob bering 🎁", show_alert=True)
    bal = await balance(cb.from_user.id)
    rows = gift_rows(lambda k: f"l:g:{k}") + [BACK_R]
    await upd(cb, box("🎁 SOVG'A YUBORISH",
                      f"⭐ Balansingiz: <b>{bal}</b>\nSovg'a narxi ball bilan to'lanadi. "
                      "Ball o'yinlarda yutib yig'iladi 🎮"), K(rows))


@r.callback_query(F.data.startswith("l:g:"))
async def l_gift_pick(cb: CallbackQuery, state: FSMContext):
    key = cb.data.split(":")[2]
    emoji, gname, _, price = D.GIFTS[key]
    bal = await balance(cb.from_user.id)
    if bal < price:
        return await cb.answer(f"Ball yetarli emas: kerak {price}⭐, sizda {bal}⭐. O'yin o'ynab ball yig'ing 🎮",
                               show_alert=True)
    p = await get_partner(cb.from_user.id)
    if p:
        return await upd(cb, box("🎁 KIMGA?", f"{emoji} <b>{gname}</b> · {price}⭐"),
                         K([[(f"💞 {pdisplay(p)[:20]}", f"lg:{key}:{p['user_id']}")],
                            [("👤 Boshqa @username", f"l:gu:{key}")], [("🔙 Sovg'alar", "l:gift")]]))
    await ask_gift_user(cb, state, key)


@r.callback_query(F.data.startswith("l:gu:"))
async def l_gift_user(cb: CallbackQuery, state: FSMContext):
    await ask_gift_user(cb, state, cb.data.split(":")[2])


async def ask_gift_user(cb: CallbackQuery, state: FSMContext, key):
    emoji, gname, _, price = D.GIFTS[key]
    await state.set_state(Form.gift_user)
    await state.update_data(gift=key)
    await cb.message.answer(f"{emoji} <b>{gname}</b> ({price}⭐)\n\nKimga yuboramiz? <b>@username</b> yozing.\n"
                            "<i>U botga /start bosgan bo'lishi kerak. Bekor qilish: /cancel</i>")
    await cb.answer()


@r.message(Form.gift_user, F.text)
async def f_gift_user(m: Message, state: FSMContext):
    d = await state.get_data()
    row = await find_user(m.text.split()[0])
    if not row:
        return await m.answer("❗ Bunday foydalanuvchi topilmadi. Boshqa @username yuboring yoki /cancel.")
    await state.clear()
    ok, text = await do_gift(m.bot, m.from_user, row, d["gift"])
    await m.answer(text, reply_markup=K([[("🎁 Yana sovg'a", "l:gift")], BACK_R]))


@r.callback_query(F.data.startswith("lg:"))
async def cb_gift_send(cb: CallbackQuery):
    _, key, to_id = cb.data.split(":")
    ok, text = await do_gift(cb.bot, cb.from_user, await get_user(int(to_id)), key)
    if is_private(cb.message):
        kb = K([[("🎁 Yana sovg'a", "l:gift")], BACK_R])
    else:
        kb = None
    if ok and not is_private(cb.message):
        text = f"💝 <b>{esc(cb.from_user.full_name)}</b> sovg'a yubordi!\n\n{text}"
    await upd(cb, text, kb, "Sovg'a yuborildi 💝" if ok else None)


@r.message(Command("gift"))
async def cmd_gift(m: Message, command: CommandObject):
    target = None
    rp = m.reply_to_message
    if rp and rp.from_user and not rp.from_user.is_bot:
        await touch_user(rp.from_user, False)
        target = await get_user(rp.from_user.id)
    elif command.args:
        target = await find_user(command.args.split()[0])
    else:
        return await m.answer("🎁 Foydalanish: <code>/gift @username</code> yoki biror xabarga <code>/gift</code> deb javob bering.")
    if not target:
        return await m.answer("❗ Bunday foydalanuvchi topilmadi.")
    bal = await balance(m.from_user.id)
    rows = gift_rows(lambda k: f"lg:{k}:{target['user_id']}")
    await m.answer(box("🎁 SOVG'A", f"Kimga: <b>{esc(pdisplay(target))}</b>\n⭐ Balansingiz: <b>{bal}</b>"),
                   reply_markup=K(rows))


# ════════════════════════════ KOLLEKSIYA ════════════════════════════
def level_info(total):
    lvl = 0
    for i, (lim, _) in enumerate(D.LEVELS):
        if total >= lim:
            lvl = i
    cur_lim, cur_name = D.LEVELS[lvl]
    if lvl + 1 < len(D.LEVELS):
        nxt = D.LEVELS[lvl + 1][0]
        prog = (total - cur_lim) / (nxt - cur_lim)
        tail = f"{total}/{nxt}"
    else:
        prog, tail = 1.0, f"{total} (maksimal daraja!)"
    filled = int(prog * 10)
    return lvl + 1, cur_name, "▰" * filled + "▱" * (10 - filled), tail


async def collection_total(uid):
    cur = await DB.execute("SELECT COALESCE(SUM(price),0) s FROM gifts WHERE to_id=? AND collected=1", (uid,))
    return (await cur.fetchone())["s"]


async def collection_parts(uid):
    cur = await DB.execute("SELECT gift, COUNT(*) c FROM gifts WHERE to_id=? AND collected=1 GROUP BY gift", (uid,))
    have = {x["gift"]: x["c"] for x in await cur.fetchall()}
    cur = await DB.execute("SELECT COUNT(*) c FROM gifts WHERE to_id=? AND collected=0", (uid,))
    pending = (await cur.fetchone())["c"]
    cur = await DB.execute("SELECT COUNT(*) c FROM gifts WHERE from_id=?", (uid,))
    sent = (await cur.fetchone())["c"]
    total = await collection_total(uid)
    lvl, name, bar, tail = level_info(total)
    lines = [f"🏅 <b>Daraja {lvl}</b> — {name}", f"{bar}  {tail}", ""]
    for k, v in D.GIFTS.items():
        lines.append(f"{v[0]} {v[1]} × <b>{have[k]}</b>" if k in have else f"🔒 <i>{v[1]}</i>")
    lines.append(f"\n📤 Yuborgan sovg'alaringiz: <b>{sent}</b>")
    rows = []
    if pending:
        lines.append(f"📬 Kolleksiyaga qo'shilmagan: <b>{pending}</b>")
        rows.append([("📥 Hammasini qo'shish", "gc:all")])
    rows.append([("🎁 Sovg'a yuborish", "l:gift")])
    rows.append([("🔙 Bosh menyu", "m:main")])
    return box("🗂 KOLLEKSIYA", "\n".join(lines)), K(rows)


@r.callback_query(F.data == "c:col")
async def cb_col(cb: CallbackQuery):
    text, mk = await collection_parts(cb.from_user.id)
    await upd(cb, text, mk, unlink=True)


@r.message(Command("collection"))
async def cmd_col(m: Message):
    text, mk = await collection_parts(m.from_user.id)
    await m.answer(text, reply_markup=mk)


@r.callback_query(F.data.startswith("gc:"))
async def gift_collect(cb: CallbackQuery):
    arg = cb.data.split(":")[1]
    uid = cb.from_user.id
    before = level_info(await collection_total(uid))[0]
    sender_id = None
    if arg == "all":
        cur = await DB.execute("UPDATE gifts SET collected=1 WHERE to_id=? AND collected=0", (uid,))
    else:
        row = await (await DB.execute("SELECT from_id,gift FROM gifts WHERE id=? AND to_id=? AND collected=0",
                                      (int(arg), uid))).fetchone()
        cur = await DB.execute("UPDATE gifts SET collected=1 WHERE id=? AND to_id=? AND collected=0", (int(arg), uid))
        if row:
            sender_id, gkey = row["from_id"], row["gift"]
    await DB.commit()
    if cur.rowcount == 0:
        return await cb.answer("Bu sovg'a allaqachon kolleksiyada ✅", show_alert=True)
    after = level_info(await collection_total(uid))[0]
    toast = f"🎉 Yangi daraja: {after}!" if after > before else "✅ Kolleksiyaga qo'shildi!"
    if arg == "all":
        text, mk = await collection_parts(uid)
        return await upd(cb, text, mk, toast)
    await upd(cb, f"{cb.message.html_text}\n\n✅ <b>Kolleksiyaga qo'shildi!</b>",
              K([[("🗂 Kolleksiyam", "c:col")]]), toast, after > before)
    if sender_id:
        me, _ = await names(cb.from_user)
        try:
            await cb.bot.send_message(sender_id, f"💝 <b>{esc(me)}</b> sovg'angizni "
                                                 f"{D.GIFTS[gkey][0]} kolleksiyasiga qo'shdi!")
        except (TelegramForbiddenError, TelegramBadRequest):
            pass


# ════════════════════════════ SEVGI DAFTARI ════════════════════════════
async def diary_text(uid):
    cur = await DB.execute("SELECT text,created FROM notes WHERE user_id=? ORDER BY id DESC LIMIT 8", (uid,))
    rows = await cur.fetchall()
    if not rows:
        body = "Hali yozuv yo'q. Birinchi xotirangizni yozing 💭"
    else:
        body = "\n\n".join(
            f"🕰 <i>{datetime.fromtimestamp(x['created']).strftime('%d.%m.%Y')}</i>\n{esc(x['text'])}" for x in rows)
    return box("📖 SEVGI DAFTARI", body)


@r.callback_query(F.data == "l:diary")
async def l_diary(cb: CallbackQuery):
    await upd(cb, await diary_text(cb.from_user.id), K([[("✍️ Yozish", "l:write")], BACK_R]))


@r.callback_query(F.data == "l:write")
async def l_write(cb: CallbackQuery, state: FSMContext):
    if not is_private(cb.message):
        return await cb.answer("Guruhda: /note matn — deb yozing.", show_alert=True)
    await state.set_state(Form.note)
    await cb.message.answer("✍️ <b>Xotirangizni yozing</b> 💭\n<i>(bekor qilish: /cancel)</i>")
    await cb.answer()


@r.message(Form.note, F.text)
async def f_note(m: Message, state: FSMContext):
    await DB.execute("INSERT INTO notes(user_id,text,created) VALUES(?,?,?)",
                     (m.from_user.id, m.text.strip()[:500], int(time.time())))
    await DB.commit()
    await state.clear()
    await m.answer("📖 Daftarga yozildi 💕", reply_markup=K([[("📖 Daftarni ko'rish", "l:diary")], BACK_R]))


# ════════════════════════════ XATOLIKLAR VA ISHGA TUSHIRISH ════════════════════════════
@r.errors()
async def on_error(ev: ErrorEvent):
    log.exception("Xatolik: %s", ev.exception)
    return True


async def main():
    global BOT_USERNAME
    if not TOKEN:
        raise SystemExit("❌ BOT_TOKEN topilmadi! .env faylga yozing (env.example ga qarang).")
    await db_init()
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    BOT_USERNAME = (await bot.get_me()).username or ""
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(r)
    await bot.set_my_commands([
        BotCommand(command="start", description="💞 Boshlash"),
        BotCommand(command="menu", description="🏠 Bosh menyu"),
        BotCommand(command="games", description="🎮 O'yinlar"),
        BotCommand(command="pair", description="💑 Juftlik tanlash"),
        BotCommand(command="gift", description="🎁 Sovg'a yuborish"),
        BotCommand(command="collection", description="🗂 Kolleksiya"),
        BotCommand(command="balance", description="⭐ Balans"),
        BotCommand(command="bonus", description="🎁 Kunlik bonus"),
        BotCommand(command="top", description="🏆 Reyting"),
        BotCommand(command="help", description="ℹ️ Yordam"),
    ])
    await bot.delete_webhook(drop_pending_updates=True)
    log.info("💞 LOVE TIME ishga tushdi: @%s", BOT_USERNAME)
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())
