"""
💞 LOVE TIME — romantik o'yinlar boti
Aiogram 3 + SQLite | Shaxsiy chatda ham, guruhda ham ishlaydi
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
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import (JOIN_TRANSITION, ChatMemberUpdatedFilter, Command,
                             CommandObject, CommandStart)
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("lovetime")
r = Router()
LOCKS: dict = defaultdict(asyncio.Lock)
DB: aiosqlite.Connection = None  # type: ignore

LINE = "━━━━━━━━━━━━━━━━━━"

# ════════════════════════════ DATABASE ════════════════════════════
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    user_id INTEGER PRIMARY KEY, tg_name TEXT, name TEXT, partner TEXT,
    anniversary TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS scores(
    chat_id INTEGER, user_id INTEGER, name TEXT,
    points INTEGER DEFAULT 0, wins INTEGER DEFAULT 0,
    PRIMARY KEY(chat_id, user_id));
CREATE TABLE IF NOT EXISTS games(
    chat_id INTEGER, message_id INTEGER, kind TEXT, state TEXT, updated INTEGER,
    PRIMARY KEY(chat_id, message_id));
CREATE TABLE IF NOT EXISTS polls(poll_id TEXT PRIMARY KEY, chat_id INTEGER, correct INTEGER);
CREATE TABLE IF NOT EXISTS notes(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, text TEXT, created INTEGER);
"""


async def db_init():
    global DB
    DB = await aiosqlite.connect(DB_PATH)
    DB.row_factory = aiosqlite.Row
    await DB.executescript(SCHEMA)
    await DB.execute("DELETE FROM games WHERE updated < ?", (int(time.time()) - 14 * 86400,))
    await DB.commit()


async def save_game(chat_id, mid, kind, state):
    await DB.execute(
        "INSERT OR REPLACE INTO games(chat_id,message_id,kind,state,updated) VALUES(?,?,?,?,?)",
        (chat_id, mid, kind, json.dumps(state, ensure_ascii=False), int(time.time())))
    await DB.commit()


async def load_game(chat_id, mid):
    cur = await DB.execute("SELECT kind,state FROM games WHERE chat_id=? AND message_id=?", (chat_id, mid))
    row = await cur.fetchone()
    return (row["kind"], json.loads(row["state"])) if row else (None, None)


async def add_score(chat_id, uid, name, pts, win=False):
    await DB.execute(
        """INSERT INTO scores(chat_id,user_id,name,points,wins) VALUES(?,?,?,?,?)
           ON CONFLICT(chat_id,user_id) DO UPDATE SET
           points=points+excluded.points, wins=wins+excluded.wins, name=excluded.name""",
        (chat_id, uid, name, pts, 1 if win else 0))
    await DB.commit()


async def get_user(uid):
    cur = await DB.execute("SELECT * FROM users WHERE user_id=?", (uid,))
    return await cur.fetchone()


async def upsert_user(u: User):
    await DB.execute(
        """INSERT INTO users(user_id,tg_name,created) VALUES(?,?,?)
           ON CONFLICT(user_id) DO UPDATE SET tg_name=excluded.tg_name""",
        (u.id, u.full_name, int(time.time())))
    await DB.commit()


async def set_field(uid, field, value):
    assert field in ("name", "partner", "anniversary")
    await DB.execute("INSERT OR IGNORE INTO users(user_id,created) VALUES(?,?)", (uid, int(time.time())))
    await DB.execute(f"UPDATE users SET {field}=? WHERE user_id=?", (value, uid))
    await DB.commit()


async def names(u: User):
    row = await get_user(u.id)
    me = (row["name"] if row and row["name"] else None) or u.first_name
    pt = row["partner"] if row else None
    return me, pt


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


async def edit(cb: CallbackQuery, text, markup=None):
    try:
        await cb.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            log.warning("edit xato: %s", e)


async def upd(cb: CallbackQuery, text, markup=None, toast=None, alert=False):
    await edit(cb, text, markup)
    await cb.answer(toast, show_alert=alert)


def parse_date(s):
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            d = datetime.strptime(s.strip(), fmt).date()
            return d if d <= date.today() else None
        except ValueError:
            continue
    return None


# ════════════════════════════ MENYULAR ════════════════════════════
def main_kb():
    return K([
        [("🎮 O'yinlar", "m:games"), ("💌 Romantika", "m:romance")],
        [("💑 Bizning juftlik", "c:me"), ("🏆 Reyting", "m:top")],
        [("ℹ️ Yordam", "m:help")],
    ])


def games_kb():
    return K([
        [("❌⭕ Tic-Tac-Toe", "g:ttt"), ("✊✋ Tosh-Qaychi", "g:rps")],
        [("🎭 Haqiqat / Jasorat", "g:td"), ("💬 Savollar", "g:q")],
        [("🤔 Nimani tanlaysan?", "g:wyr"), ("🧠 Viktorina", "g:quiz")],
        [("🎲 Kubik duyeli", "g:dice"), ("🔢 Raqamni top", "g:guess")],
        [("🔙 Bosh menyu", "m:main")],
    ])


def romance_kb():
    return K([
        [("💘 Sevgi foizi", "l:pct"), ("💌 Sevgi xati", "l:letter")],
        [("🌹 Kompliment", "l:comp"), ("🔮 Sevgi folbini", "l:fortune")],
        [("🎁 Virtual sovg'a", "l:gift"), ("📖 Sevgi daftari", "l:diary")],
        [("🔙 Bosh menyu", "m:main")],
    ])


BACK_G = [("🎮 O'yinlar", "m:games")]
BACK_R = [("🔙 Romantika", "m:romance")]


def welcome(name):
    return box("💞 L O V E   T I M E 💞",
               f"Salom, <b>{esc(name)}</b>! 🌹\n\n"
               "Bu yerda sevgan insoningiz bilan vaqt o'tkazish yanada go'zal: "
               "o'yinlar, savollar, romantik sovg'alar va xotiralar.\n\n"
               "<i>Tanlang</i> 👇")


@r.message(CommandStart())
async def cmd_start(m: Message, state: FSMContext):
    await state.clear()
    await upsert_user(m.from_user)
    me, _ = await names(m.from_user)
    await m.answer(welcome(me), reply_markup=main_kb())


@r.message(Command("menu"))
async def cmd_menu(m: Message, state: FSMContext):
    await state.clear()
    me, _ = await names(m.from_user)
    await m.answer(welcome(me), reply_markup=main_kb())


@r.message(Command("games"))
async def cmd_games(m: Message):
    await m.answer(box("🎮 O'YINLAR", "Qaysi o'yinni o'ynaymiz? 💕"), reply_markup=games_kb())


@r.message(Command("help"))
async def cmd_help(m: Message):
    await m.answer(help_text(), reply_markup=K([[("🔙 Bosh menyu", "m:main")]]))


@r.message(Command("cancel"))
async def cmd_cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("✅ Bekor qilindi.", reply_markup=main_kb())


@r.message(Command("top"))
async def cmd_top(m: Message):
    await m.answer(await top_text(m.chat.id), reply_markup=K([[("🎮 O'yinlar", "m:games")]]))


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
        await ev.answer(box("💞 LOVE TIME 💞", "Guruhga qo'shilganim uchun rahmat! 🌹\nO'ynash uchun tugmalarni bosing 👇"),
                        reply_markup=main_kb())


def help_text():
    return box("ℹ️ YORDAM",
               "🎮 <b>O'yinlar</b> — Tic-Tac-Toe, Tosh-Qaychi, Haqiqat/Jasorat, Savollar, "
               "Viktorina, Kubik, Raqam topish\n"
               "💌 <b>Romantika</b> — sevgi foizi, xat, kompliment, folbin, sovg'a, daftar\n"
               "💑 <b>Juftlik</b> — ismlar va birga bo'lgan kunlar\n\n"
               "<b>Buyruqlar</b>\n"
               "/menu — bosh menyu\n/games — o'yinlar\n/top — reyting\n"
               "/love Ali Vali — sevgi foizi\n"
               "/setname, /setpartner, /setdate — profil\n"
               "/note matn — daftarga yozish, /diary — daftar\n\n"
               "👥 Botni guruhga qo'shing — ikki kishilik o'yinlar to'liq ishlaydi!")


@r.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery):
    await cb.answer()


@r.callback_query(F.data == "m:main")
async def cb_main(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    me, _ = await names(cb.from_user)
    await upd(cb, welcome(me), main_kb())


@r.callback_query(F.data == "m:games")
async def cb_games(cb: CallbackQuery):
    await upd(cb, box("🎮 O'YINLAR", "Qaysi o'yinni o'ynaymiz? 💕"), games_kb())


@r.callback_query(F.data == "m:romance")
async def cb_romance(cb: CallbackQuery):
    await upd(cb, box("💌 ROMANTIKA", "Yurakka yaqin narsalar shu yerda 🌹"), romance_kb())


@r.callback_query(F.data == "m:help")
async def cb_help(cb: CallbackQuery):
    await upd(cb, help_text(), K([[("🔙 Bosh menyu", "m:main")]]))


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
    await upd(cb, await top_text(cb.message.chat.id), K([BACK_G, [("🔙 Bosh menyu", "m:main")]]))


# ════════════════════════════ JUFTLIK PROFILI ════════════════════════════
class Form(StatesGroup):
    me = State()
    partner = State()
    date = State()
    note = State()


async def couple_text(u: User):
    row = await get_user(u.id)
    me = (row["name"] if row and row["name"] else None) or u.first_name
    pt = row["partner"] if row and row["partner"] else "— (sozlanmagan)"
    lines = [f"👤 Sen: <b>{esc(me)}</b>", f"💖 Sevgan insoning: <b>{esc(pt)}</b>"]
    if row and row["anniversary"]:
        d = date.fromisoformat(row["anniversary"])
        today = date.today()
        days = (today - d).days
        years, rem = divmod(days, 365)
        months = rem // 30
        lines.append(f"📅 Boshlangan sana: <b>{d.strftime('%d.%m.%Y')}</b>")
        lines.append(f"⏳ Birgamiz: <b>{days} kun</b> ({years} yil {months} oy)")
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
    return box("💑 BIZNING JUFTLIK", "\n".join(lines))


@r.callback_query(F.data == "c:me")
async def cb_couple(cb: CallbackQuery):
    await upd(cb, await couple_text(cb.from_user),
              K([[("✏️ Sozlash", "c:setup")], [("🔙 Bosh menyu", "m:main")]]))


@r.callback_query(F.data == "c:setup")
async def cb_setup(cb: CallbackQuery, state: FSMContext):
    if not is_private(cb.message):
        return await cb.answer("Shaxsiy chatda sozlang yoki /setname, /setpartner, /setdate buyruqlaridan foydalaning.",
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
    await m.answer("📅 <b>Qachondan beri birgasiz?</b>\nSana yozing: <code>2024-02-14</code> yoki <code>14.02.2024</code>\n"
                   "O'tkazib yuborish uchun <code>-</code> yozing.")


@r.message(Form.date, F.text)
async def f_date(m: Message, state: FSMContext):
    if m.text.strip() != "-":
        d = parse_date(m.text)
        if not d:
            return await m.answer("❗ Sana noto'g'ri. Masalan: <code>14.02.2024</code>")
        await set_field(m.from_user.id, "anniversary", d.isoformat())
    await state.clear()
    await m.answer(await couple_text(m.from_user), reply_markup=K([[("🔙 Bosh menyu", "m:main")]]))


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
    if random.random() < 0.3:  # ba'zan xato qiladi — sevgilingiz ham yutib olsin 😉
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
        if w == "D":
            status = "🤝 <b>Durang!</b> Ikkalangiz ham zo'rsiz 💞"
        else:
            status = f"🏆 <b>G'olib: {esc(st[w][1])}</b> {SYM[w]} 🎉"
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
    if st["over"]:
        rows.append([("🔄 Yana o'ynash", "t:again"), ("🎮 O'yinlar", "m:games")])
    else:
        rows.append([("🎮 O'yinlar", "m:games")])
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
        rows = [[("👫 Ikki o'yinchi", "t:m:pvp")], [("🤖 Botga qarshi", "t:m:bot")]]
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
    else:
        st = ttt_new("pvp", [u.id, u.full_name])
    await save_game(cb.message.chat.id, cb.message.message_id, "ttt", st)
    text, mk = ttt_view(st)
    await upd(cb, text, mk)


@r.callback_query(F.data == "t:join")
async def ttt_join(cb: CallbackQuery):
    key = (cb.message.chat.id, cb.message.message_id)
    async with LOCKS[key]:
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
    async with LOCKS[key]:
        kind, st = await load_game(*key)
        if kind != "ttt" or st["over"]:
            return await cb.answer("O'yin tugagan", show_alert=False)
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
    async with LOCKS[key]:
        kind, st = await load_game(*key)
        if kind != "ttt" or not st["over"]:
            return await cb.answer("Yangi o'yin boshlang", show_alert=True)
        if st["mode"] == "pvp":
            new = ttt_new("pvp", st["O"], st["X"])
        else:
            new = ttt_new(st["mode"], st["X"], st["O"])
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
    rows.append(BACK_G)
    await upd(cb, box("✊✋✌️ TOSH-QAYCHI-QOG'OZ", "Rejimni tanlang:"), K(rows))


@r.callback_query(F.data.startswith("r:m:"))
async def rps_mode(cb: CallbackQuery):
    mode = cb.data.split(":")[2]
    await save_game(cb.message.chat.id, cb.message.message_id, "rps", {"mode": mode, "p": {}})
    info = "Tanlang! 👇" if mode == "bot" else "Ikkala o'yinchi tanlaydi — tanlov yashirin qoladi 🤫"
    await upd(cb, box("✊✋✌️ TOSH-QAYCHI-QOG'OZ", info), K([RPS_ROW, BACK_G]))


def rps_result(a, b):
    if a == b:
        return 0
    return 1 if BEATS[a] == b else 2


@r.callback_query(F.data.startswith("r:c:"))
async def rps_choice(cb: CallbackQuery):
    ch = cb.data.split(":")[2]
    chat, mid = cb.message.chat.id, cb.message.message_id
    u = cb.from_user
    async with LOCKS[(chat, mid)]:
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
        # pvp
        p = st["p"]
        uid = str(u.id)
        if uid not in p:
            if len(p) >= 2:
                return await cb.answer("O'yin to'la", show_alert=True)
            p[uid] = [u.full_name, None]
        if p[uid][1]:
            return await cb.answer("Siz allaqachon tanladingiz ✅")
        p[uid][1] = ch
        pl = list(p.values())
        if len(pl) < 2 or not all(x[1] for x in pl):
            await save_game(chat, mid, "rps", st)
            who = ", ".join(f"✅ {esc(x[0])}" for x in pl)
            await edit(cb, box("✊✋✌️ TOSH-QAYCHI-QOG'OZ", f"{who}\n\n⏳ Ikkinchi o'yinchi tanlashi kerak…"),
                       K([RPS_ROW, BACK_G]))
            return await cb.answer("Tanlov qabul qilindi ✅ (yashirin)")
        (n1, c1), (n2, c2) = pl
        res = rps_result(c1, c2)
        if res == 0:
            verdict = "🤝 <b>Durang!</b>"
        else:
            wn = n1 if res == 1 else n2
            verdict = f"🏆 <b>{esc(wn)} yutdi!</b> 🎉"
            wid = list(p.keys())[0 if res == 1 else 1]
            await add_score(chat, int(wid), wn, 2, True)
        st["p"] = {}
        await save_game(chat, mid, "rps", st)
        body = f"{esc(n1)}: {RPS[c1]}\n{esc(n2)}: {RPS[c2]}\n\n{verdict}"
        await upd(cb, box("✊✋✌️ NATIJA", body), K([[("🔄 Yana", "r:m:pvp")], BACK_G]))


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
@r.callback_query(F.data == "g:q")
async def g_q(cb: CallbackQuery):
    rows = [[(v[0], f"q:{k}")] for k, v in D.QUESTIONS.items()]
    rows.append(BACK_G)
    await upd(cb, box("💬 SAVOLLAR", "Qaysi mavzuda suhbatlashamiz?"), K(rows))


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
    st = {"i": random.randrange(len(D.WYR)), "votes": {}}
    await save_game(cb.message.chat.id, cb.message.message_id, "wyr", st)
    text, mk = wyr_view(st)
    await upd(cb, text, mk)


@r.callback_query(F.data.in_({"w:a", "w:b"}))
async def wyr_vote(cb: CallbackQuery):
    key = (cb.message.chat.id, cb.message.message_id)
    async with LOCKS[key]:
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
    await cb.answer("🧠 To'g'ri javob +2 ball!")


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
    await save_game(cb.message.chat.id, cb.message.message_id, "dice", {"rolls": {}})
    info = ("Sen va 🤖 Bot kubik tashlaysizlar." if is_private(cb.message)
            else "Ikki o'yinchi ham <b>Tashlash</b> tugmasini bosadi.")
    await upd(cb, box("🎲 KUBIK DUYELI", f"Kim katta son tashlasa — o'sha g'olib!\n{info}"),
              K([[("🎲 Tashlash", "d:roll")], BACK_G]))


@r.callback_query(F.data == "d:roll")
async def dice_roll(cb: CallbackQuery):
    chat, mid = cb.message.chat.id, cb.message.message_id
    u = cb.from_user
    again = K([[("🎲 Yana tashlash", "d:roll")], BACK_G])
    async with LOCKS[(chat, mid)]:
        kind, st = await load_game(chat, mid)
        if kind != "dice":
            return await cb.answer("Yangi o'yin boshlang", show_alert=True)
        if is_private(cb.message):
            await cb.answer("🎲 Tashlayapman…")
            me, _ = await names(u)
            a = await cb.bot.send_dice(chat)
            await asyncio.sleep(3.5)
            b = await cb.bot.send_dice(chat)
            await asyncio.sleep(3.5)
            players = [[me, a.dice.value, u.id], ["🤖 Bot", b.dice.value, 0]]
        else:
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
                return await edit(cb, box("🎲 KUBIK DUYELI",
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
        await edit(cb, box("🎲 NATIJA", f"{esc(n1)}: <b>{v1}</b>\n{esc(n2)}: <b>{v2}</b>\n\n{verdict}"), again)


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
    body = f"Men 1 dan 12 gacha son o'yladim 🤭\nUrinishlar: {'💗' * st['tries'] or '—'}"
    if note:
        body += f"\n\n{note}"
    return box("🔢 RAQAMNI TOP", body), K(rows)


@r.callback_query(F.data == "g:guess")
async def g_guess(cb: CallbackQuery):
    st = {"n": random.randint(1, 12), "tries": 3, "wrong": [], "over": False}
    await save_game(cb.message.chat.id, cb.message.message_id, "guess", st)
    text, mk = guess_view(st)
    await upd(cb, text, mk)


@r.callback_query(F.data.startswith("n:"))
async def guess_pick(cb: CallbackQuery):
    k = int(cb.data.split(":")[1])
    key = (cb.message.chat.id, cb.message.message_id)
    async with LOCKS[key]:
        kind, st = await load_game(*key)
        if kind != "guess" or st["over"]:
            return await cb.answer("O'yin tugagan")
        u = cb.from_user
        if k == st["n"]:
            st["over"] = True
            await add_score(key[0], u.id, u.full_name, 3, True)
            note = f"🎉 <b>{esc(u.full_name)} topdi!</b> +3 ball"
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
    full = p // 10
    bar = "❤️" * full + "🤍" * (10 - full)
    verdict = next(t for lim, t in D.VERDICTS if p >= lim)
    return box("💘 SEVGI FOIZI", f"<b>{esc(a)}</b> 💞 <b>{esc(b)}</b>\n\n{bar}\n<b>{p}%</b>\n\n<i>{verdict}</i>")


@r.callback_query(F.data == "l:pct")
async def l_pct(cb: CallbackQuery):
    me, pt = await names(cb.from_user)
    if not pt:
        return await cb.answer("Avval 💑 Bizning juftlik bo'limida ismlarni sozlang yoki /love Ali Vali yozing.",
                               show_alert=True)
    await upd(cb, love_card(me, pt), K([BACK_R]))


@r.callback_query(F.data == "l:letter")
async def l_letter(cb: CallbackQuery):
    me, pt = await names(cb.from_user)
    text = random.choice(D.LETTERS).format(n=esc(pt or "Jonim"), m=esc(me))
    await upd(cb, text, K([[("💌 Yana xat", "l:letter")], BACK_R]))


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


@r.callback_query(F.data == "l:gift")
async def l_gift(cb: CallbackQuery):
    items = [(f"{v[0]} {v[1]}", f"l:g:{k}") for k, v in D.GIFTS.items()]
    rows = [items[i:i + 2] for i in range(0, len(items), 2)]
    rows.append(BACK_R)
    await upd(cb, box("🎁 VIRTUAL SOVG'A", "Sevgan insoningizga sovg'a tanlang:"), K(rows))


@r.callback_query(F.data.startswith("l:g:"))
async def l_gift_send(cb: CallbackQuery):
    emoji, name, msg = D.GIFTS[cb.data.split(":")[2]]
    me, pt = await names(cb.from_user)
    sender = cb.from_user.full_name if not is_private(cb.message) else me
    body = (f"{emoji}  {emoji}  {emoji}\n\n"
            f"<b>{esc(sender)}</b> ➜ <b>{esc(pt or 'sevgan insoniga')}</b>\n"
            f"🎁 <b>{name}</b>\n\n<i>{msg}</i>")
    await upd(cb, box("🎁 SOVG'A", body), K([[("🎁 Yana sovg'a", "l:gift")], BACK_R]), "Sovg'a yuborildi 💝")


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
    if not TOKEN:
        raise SystemExit("❌ BOT_TOKEN topilmadi! .env faylga yozing (env.example ga qarang).")
    await db_init()
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(r)
    await bot.set_my_commands([
        BotCommand(command="start", description="💞 Boshlash"),
        BotCommand(command="menu", description="🏠 Bosh menyu"),
        BotCommand(command="games", description="🎮 O'yinlar"),
        BotCommand(command="top", description="🏆 Reyting"),
        BotCommand(command="love", description="💘 Sevgi foizi"),
        BotCommand(command="note", description="📖 Daftarga yozish"),
        BotCommand(command="help", description="ℹ️ Yordam"),
    ])
    await bot.delete_webhook(drop_pending_updates=True)
    log.info("💞 LOVE TIME ishga tushdi")
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())
