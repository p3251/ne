import os
import logging
import sqlite3
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler, MessageHandler, ContextTypes, filters, ChatMemberHandler

# ========== КОНФИГУРАЦИЯ ==========
REWARD_PER_TASK = 2.5
REFERRAL_REWARD = 5.0
MIN_WITHDRAWAL = 100
DB_PATH = os.environ.get("DB_PATH", "bot_data.db")

ADMIN_IDS_STR = os.environ.get("ADMIN_IDS", "")
ADMIN_IDS = set()
if ADMIN_IDS_STR:
    for x in ADMIN_IDS_STR.split(","):
        try:
            ADMIN_IDS.add(int(x.strip()))
        except ValueError:
            pass

DEV_ID = 5845336275

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)


# ========== БАЗА ДАННЫХ ==========
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    c.execute('''CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        referrer_id INTEGER,
        balance REAL DEFAULT 0,
        total_earned REAL DEFAULT 0,
        total_withdrawn REAL DEFAULT 0,
        joined_at TEXT
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel_url TEXT NOT NULL,
        channel_name TEXT NOT NULL,
        description TEXT,
        reward REAL DEFAULT 2.5,
        is_active INTEGER DEFAULT 1,
        created_at TEXT
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS user_tasks (
        user_id INTEGER,
        task_id INTEGER,
        status TEXT DEFAULT 'pending',
        completed_at TEXT,
        PRIMARY KEY (user_id, task_id)
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS withdrawals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        amount REAL,
        status TEXT DEFAULT 'pending',
        created_at TEXT,
        completed_at TEXT
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS bot_channels (
        chat_id INTEGER PRIMARY KEY,
        chat_title TEXT,
        chat_username TEXT,
        chat_type TEXT,
        invite_link TEXT,
        added_at TEXT,
        is_admin INTEGER DEFAULT 0
    )''')
    try:
        c.execute("ALTER TABLE bot_channels ADD COLUMN is_admin INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass

    c.execute("SELECT COUNT(*) FROM tasks")
    if c.fetchone()[0] == 0:
        demo = [
            ("https://t.me/telegram", "Telegram News", "Официальный канал Telegram", 2.5),
            ("https://t.me/durov", "Durov's Channel", "Канал Павла Дурова", 2.5),
            ("https://t.me/tdesktop", "Telegram Desktop", "Новости Telegram Desktop", 2.5),
        ]
        for url, name, desc, reward in demo:
            c.execute(
                "INSERT INTO tasks (channel_url, channel_name, description, reward, created_at) VALUES (?, ?, ?, ?, ?)",
                (url, name, desc, reward, datetime.now().isoformat())
            )

    conn.commit()
    conn.close()


def db_query(sql, params=(), fetchone=False, fetchall=False):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(sql, params)
    result = c.fetchone() if fetchone else (c.fetchall() if fetchall else None)
    conn.commit()
    conn.close()
    return result


# ========== МОДЕЛИ ==========
def get_user(user_id):
    return db_query("SELECT * FROM users WHERE user_id = ?", (user_id,), fetchone=True)


def create_user(user_id, username, first_name, referrer_id=None):
    existing = get_user(user_id)
    if existing:
        return False
    db_query(
        "INSERT INTO users (user_id, username, first_name, referrer_id, joined_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, username, first_name, referrer_id, datetime.now().isoformat())
    )
    return True


def get_active_tasks():
    return db_query("SELECT * FROM tasks WHERE is_active = 1 ORDER BY id", fetchall=True)


def get_all_tasks():
    return db_query("SELECT * FROM tasks ORDER BY id DESC", fetchall=True)


def get_task(task_id):
    return db_query("SELECT * FROM tasks WHERE id = ?", (task_id,), fetchone=True)


def add_task(url, name, desc, reward):
    db_query(
        "INSERT INTO tasks (channel_url, channel_name, description, reward, created_at) VALUES (?, ?, ?, ?, ?)",
        (url, name, desc, reward, datetime.now().isoformat())
    )


def remove_task(task_id):
    db_query("DELETE FROM tasks WHERE id = ?", (task_id,))


def update_task(task_id, url=None, name=None, desc=None, reward=None):
    fields = []
    values = []
    if url is not None:
        fields.append("channel_url = ?")
        values.append(url)
    if name is not None:
        fields.append("channel_name = ?")
        values.append(name)
    if desc is not None:
        fields.append("description = ?")
        values.append(desc)
    if reward is not None:
        fields.append("reward = ?")
        values.append(reward)
    if not fields:
        return
    values.append(task_id)
    sql = "UPDATE tasks SET " + ", ".join(fields) + " WHERE id = ?"
    db_query(sql, tuple(values))


def get_user_task(user_id, task_id):
    return db_query(
        "SELECT * FROM user_tasks WHERE user_id = ? AND task_id = ?",
        (user_id, task_id), fetchone=True
    )


def complete_task(user_id, task_id, reward):
    now = datetime.now().isoformat()
    db_query(
        "INSERT OR REPLACE INTO user_tasks (user_id, task_id, status, completed_at) VALUES (?, ?, 'completed', ?)",
        (user_id, task_id, now)
    )
    db_query(
        "UPDATE users SET balance = balance + ?, total_earned = total_earned + ? WHERE user_id = ?",
        (reward, reward, user_id)
    )


def get_completed_count(user_id):
    row = db_query(
        "SELECT COUNT(*) FROM user_tasks WHERE user_id = ? AND status = 'completed'",
        (user_id,), fetchone=True
    )
    return row[0] if row else 0


def get_referrals_count(user_id):
    row = db_query("SELECT COUNT(*) FROM users WHERE referrer_id = ?", (user_id,), fetchone=True)
    return row[0] if row else 0


def get_referral_earnings(user_id):
    count = get_referrals_count(user_id)
    return count * REFERRAL_REWARD


def add_referral_bonus(referrer_id):
    db_query(
        "UPDATE users SET balance = balance + ?, total_earned = total_earned + ? WHERE user_id = ?",
        (REFERRAL_REWARD, REFERRAL_REWARD, referrer_id)
    )


def create_withdrawal(user_id, amount):
    now = datetime.now().isoformat()
    db_query(
        "INSERT INTO withdrawals (user_id, amount, status, created_at) VALUES (?, ?, 'pending', ?)",
        (user_id, amount, now)
    )
    db_query(
        "UPDATE users SET balance = balance - ?, total_withdrawn = total_withdrawn + ? WHERE user_id = ?",
        (amount, amount, user_id)
    )


def get_pending_withdrawals():
    return db_query(
        "SELECT w.*, u.username FROM withdrawals w JOIN users u ON w.user_id = u.user_id WHERE w.status = 'pending' ORDER BY w.created_at",
        fetchall=True
    )


def get_user_withdrawals(user_id, limit=10):
    return db_query(
        "SELECT * FROM withdrawals WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
        (user_id, limit), fetchall=True
    )


def approve_withdrawal(wid):
    now = datetime.now().isoformat()
    db_query("UPDATE withdrawals SET status = 'approved', completed_at = ? WHERE id = ?", (now, wid))


def get_stats():
    total_users = db_query("SELECT COUNT(*) FROM users", fetchone=True)[0]
    total_tasks = db_query("SELECT COUNT(*) FROM tasks", fetchone=True)[0]
    completed = db_query("SELECT COUNT(*) FROM user_tasks WHERE status = 'completed'", fetchone=True)[0]
    total_earned = db_query("SELECT COALESCE(SUM(total_earned), 0) FROM users", fetchone=True)[0]
    total_withdrawn = db_query("SELECT COALESCE(SUM(total_withdrawn), 0) FROM users", fetchone=True)[0]
    pending_withdrawals = db_query("SELECT COUNT(*) FROM withdrawals WHERE status = 'pending'", fetchone=True)[0]
    return {
        "users": total_users,
        "tasks": total_tasks,
        "completed": completed,
        "earned": total_earned,
        "withdrawn": total_withdrawn,
        "pending": pending_withdrawals
    }


def get_task_stats(task_id):
    total = db_query("SELECT COUNT(*) FROM user_tasks WHERE task_id = ?", (task_id,), fetchone=True)[0]
    done = db_query("SELECT COUNT(*) FROM user_tasks WHERE task_id = ? AND status = 'completed'", (task_id,), fetchone=True)[0]
    reward = db_query("SELECT reward FROM tasks WHERE id = ?", (task_id,), fetchone=True)
    reward_val = reward[0] if reward else 2.5
    return {"total": total, "done": done, "reward": reward_val, "earned": done * reward_val}


def add_bot_channel(chat_id, title, username, chat_type, invite_link=None, is_admin=0):
    existing = db_query("SELECT invite_link FROM bot_channels WHERE chat_id = ?", (chat_id,), fetchone=True)
    if invite_link is None and existing:
        invite_link = existing[0]
    db_query(
        "INSERT OR REPLACE INTO bot_channels (chat_id, chat_title, chat_username, chat_type, invite_link, added_at, is_admin) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (chat_id, title, username, chat_type, invite_link, datetime.now().isoformat(), int(is_admin))
    )


def set_channel_invite_link(chat_id, invite_link):
    db_query("UPDATE bot_channels SET invite_link = ? WHERE chat_id = ?", (invite_link, chat_id))


def remove_bot_channel(chat_id):
    db_query("DELETE FROM bot_channels WHERE chat_id = ?", (chat_id,))


def get_bot_channels():
    return db_query("SELECT * FROM bot_channels ORDER BY chat_title", fetchall=True)


def get_admin_channels():
    return db_query(
        "SELECT * FROM bot_channels WHERE is_admin = 1 AND chat_type = 'channel' ORDER BY chat_title",
        fetchall=True
    )


def get_channel_by_id(chat_id):
    return db_query("SELECT * FROM bot_channels WHERE chat_id = ?", (chat_id,), fetchone=True)


# ========== ОТСЛЕЖИВАНИЕ КАНАЛОВ, ГДЕ БОТ — АДМИН ==========
async def track_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Срабатывает, когда меняется статус самого бота в чате/канале."""
    result = update.my_chat_member
    if not result:
        return

    chat = result.chat
    new_status = result.new_chat_member.status

    if new_status == "administrator":
        add_bot_channel(chat.id, chat.title, chat.username, chat.type, is_admin=1)
    elif new_status in ("left", "kicked", "banned"):
        remove_bot_channel(chat.id)
    else:
        # бот в чате, но без прав администратора
        add_bot_channel(chat.id, chat.title, chat.username, chat.type, is_admin=0)


async def get_channel_link(context, chat_id, username, stored_link=None):
    """Возвращает ссылку на канал: юзернейм, сохранённый invite-link, либо новый экспортированный."""
    if username:
        return f"https://t.me/{username}"
    if stored_link:
        return stored_link
    try:
        link = await context.bot.export_chat_invite_link(chat_id)
        set_channel_invite_link(chat_id, link)
        return link
    except Exception as e:
        logger.warning(f"Не удалось получить invite-link для {chat_id}: {e}")
        return None


# ========== КЛАВИАТУРЫ ==========
def menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 Заработать", callback_data="earn")],
        [InlineKeyboardButton("📊 Профиль", callback_data="profile")],
        [InlineKeyboardButton("💸 Вывод", callback_data="withdraw")],
        [InlineKeyboardButton("👥 Рефералы", callback_data="refs")],
    ])


def back_kb(to="menu"):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("◀️ Назад", callback_data="back_" + to)]
    ])


# ========== ОБРАБОТЧИКИ ПОЛЬЗОВАТЕЛЕЙ ==========
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    args = context.args

    referrer_id = None
    if args and args[0].startswith("ref_"):
        try:
            ref = int(args[0].replace("ref_", ""))
            if ref != user.id:
                referrer_id = ref
        except ValueError:
            pass

    is_new = create_user(user.id, user.username, user.first_name, referrer_id)

    if is_new and referrer_id:
        ref_user = get_user(referrer_id)
        if ref_user:
            add_referral_bonus(referrer_id)
            try:
                await context.bot.send_message(
                    referrer_id,
                    f"🎉 Новый реферал! +{REFERRAL_REWARD} ⭐ на баланс."
                )
            except Exception:
                pass

    text = (
        f"👋 Привет, {user.first_name}!\n\n"
        "Добро пожаловать в бот для заработка Telegram Stars!\n\n"
        "💎 +2.5 ⭐ за подписку на канал\n"
        "👥 +5 ⭐ за каждого друга\n"
        "Самые высокие цены на рынке!\n\n"
        "Выбери действие ↓"
    )

    if update.message:
        await update.message.reply_text(text, reply_markup=menu_kb())
    elif update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=menu_kb())


async def _auto_check_job(context, uid, tid, chat_id, message_id):
    """Фоновая задача: проверяет подписку каждые 5 сек в течении 30 сек."""
    import asyncio
    task = get_task(tid)
    if not task:
        return

    channel_url = task[1]
    channel = None
    if "t.me/" in channel_url:
        channel = "@" + channel_url.split("t.me/")[-1].split("/")[0]
    else:
        channel = channel_url

    for attempt in range(6):
        await asyncio.sleep(5)

        # Проверим, не выполнено ли уже
        ut = get_user_task(uid, tid)
        if ut and ut[2] == "completed":
            return

        try:
            member = await context.bot.get_chat_member(channel, uid)
            if member.status in ["member", "administrator", "creator"]:
                complete_task(uid, tid, task[4])
                user = get_user(uid)
                bal = user[4] if user else 0
                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("💰 Ещё задания", callback_data="earn")],
                    [InlineKeyboardButton("🏠 В меню", callback_data="back_menu")],
                ])
                try:
                    await context.bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=message_id,
                        text=(
                            f"🎉 <b>Автопроверка пройдена!</b>\n\n"
                            f"+⭐ {task[4]} зачислены\n"
                            f"💰 Баланс: {bal:.1f} ⭐"
                        ),
                        reply_markup=kb,
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
                return
        except Exception as e:
            logger.warning(f"Auto-check attempt {attempt+1} failed: {e}")

    # 30 сек прошли — автопроверка не удалась
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Проверить снова", callback_data="check_" + str(tid))],
        [InlineKeyboardButton("⏭️ Пропустить", callback_data="earn")],
        [InlineKeyboardButton("◀️ В меню", callback_data="back_menu")],
    ])
    try:
        await context.bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=(
                f"📢 Задание: {task[2]}\n\n"
                f"📝 {task[3]}\n\n"
                f"💰 Награда: +{task[4]} ⭐\n\n"
                "❌ <b>Автопроверка не удалась.</b>\n"
                "Убедись, что ты подписался, и нажми Проверить снова."
            ),
            reply_markup=kb,
            parse_mode="HTML"
        )
    except Exception:
        pass


async def cb_earn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id

    tasks = get_active_tasks()
    if not tasks:
        await q.edit_message_text("😕 Пока нет заданий. Заходи позже!", reply_markup=back_kb("menu"))
        return

    import random
    available = []
    for t in tasks:
        ut = get_user_task(uid, t[0])
        if not ut or ut[2] != "completed":
            available.append(t)

    if not available:
        await q.edit_message_text("✅ Ты выполнил все задания!\nНовые появятся скоро.", reply_markup=back_kb("menu"))
        return

    task = random.choice(available)
    tid = task[0]

    text = (
        f"📢 Задание: {task[2]}\n\n"
        f"📝 {task[3]}\n\n"
        f"💰 Награда: +{task[4]} ⭐\n\n"
        "⏳ <b>Автопроверка запущена...</b>\n"
        "Подпишись на канал и жди результат до 30 сек."
    )

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔗 Подписаться", url=task[1])],
        [InlineKeyboardButton("⏭️ Пропустить", callback_data="earn")],
        [InlineKeyboardButton("◀️ В меню", callback_data="back_menu")],
    ])

    await q.edit_message_text(text, reply_markup=kb, disable_web_page_preview=True, parse_mode="HTML")

    # Запускаем фоновую автопроверку
    import asyncio
    asyncio.create_task(_auto_check_job(context, uid, tid, q.message.chat_id, q.message.message_id))


async def cb_task(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    tid = int(q.data.replace("task_", ""))
    uid = q.from_user.id

    task = get_task(tid)
    if not task:
        await q.edit_message_text("❌ Задание не найдено.", reply_markup=back_kb("earn"))
        return

    text = (
        f"📢 {task[2]}\n\n"
        f"📝 {task[3]}\n\n"
        f"💰 Награда: +{task[4]} ⭐\n\n"
        "Нажми Подписаться ↓"
    )

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔗 Подписаться", url=task[1])],
        [InlineKeyboardButton("✅ Я подписался", callback_data="check_" + str(tid))],
        [InlineKeyboardButton("◀️ Назад", callback_data="back_earn")],
    ])

    await q.edit_message_text(text, reply_markup=kb, disable_web_page_preview=True)


async def _do_check(context, uid, tid, task, q):
    channel_url = task[1]
    try:
        if "t.me/" in channel_url:
            channel = "@" + channel_url.split("t.me/")[-1].split("/")[0]
        else:
            channel = channel_url

        member = await context.bot.get_chat_member(channel, uid)
        if member.status in ["member", "administrator", "creator"]:
            complete_task(uid, tid, task[4])
            user = get_user(uid)
            bal = user[4] if user else 0
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("💰 Ещё задания", callback_data="earn")],
                [InlineKeyboardButton("🏠 В меню", callback_data="back_menu")],
            ])
            try:
                await q.edit_message_text(
                    f"🎉 Автопроверка пройдена!\n\n"
                    f"+⭐ {task[4]} зачислены\n"
                    f"💰 Баланс: {bal:.1f} ⭐",
                    reply_markup=kb
                )
            except Exception:
                pass
            return True
    except Exception as e:
        logger.warning(f"Subscription check failed: {e}")
    return False


async def cb_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    tid = int(q.data.replace("check_", ""))
    uid = q.from_user.id

    task = get_task(tid)
    if not task:
        await q.edit_message_text("❌ Задание уже не доступно.", reply_markup=back_kb("earn"))
        return

    ut = get_user_task(uid, tid)
    if ut and ut[2] == "completed":
        await q.edit_message_text("✅ Это задание уже выполнено!", reply_markup=back_kb("earn"))
        return

    # Показываем сообщение об автопроверке
    await q.edit_message_text("⏳ Автопроверка подписки... Подожди 30 секунд.")

    import asyncio
    await asyncio.sleep(30)

    ok = await _do_check(context, uid, tid, task, q)
    if not ok:
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Проверить снова", callback_data="check_" + str(tid))],
            [InlineKeyboardButton("⏭️ Пропустить", callback_data="earn")],
            [InlineKeyboardButton("◀️ В меню", callback_data="back_menu")],
        ])
        try:
            await q.edit_message_text(
                "❌ Автопроверка не подтвердила подписку.\n\n"
                "Убедись, что ты подписался, и попробуй снова.",
                reply_markup=kb
            )
        except Exception:
            pass


async def cb_profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id

    user = get_user(uid)
    if not user:
        create_user(uid, q.from_user.username, q.from_user.first_name)
        user = get_user(uid)

    bal = user[4] if user else 0
    earned = user[5] if user else 0
    withdrawn = user[6] if user else 0
    done = get_completed_count(uid)
    refs = get_referrals_count(uid)
    ref_earn = get_referral_earnings(uid)

    text = (
        f"📊 Профиль\n\n"
        f"💰 Баланс: {bal:.1f} ⭐\n"
        f"📈 Заработано: {earned:.1f} ⭐\n"
        f"💸 Выведено: {withdrawn:.1f} ⭐\n"
        f"✅ Заданий: {done}\n"
        f"👥 Рефералов: {refs}\n"
        f"🎁 С рефералов: {ref_earn:.1f} ⭐"
    )

    await q.edit_message_text(text, reply_markup=back_kb("menu"))


async def cb_withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id

    user = get_user(uid)
    if not user:
        create_user(uid, q.from_user.username, q.from_user.first_name)
        user = get_user(uid)

    bal = user[4] if user else 0

    text = (
        f"💸 Вывод Stars\n\n"
        f"💰 Баланс: {bal:.1f} ⭐\n"
        f"📉 Минимум: {MIN_WITHDRAWAL} ⭐\n\n"
    )

    if bal >= MIN_WITHDRAWAL:
        text += (
            f"✅ Можно вывести {bal:.1f} ⭐!\n\n"
            "⚠️ Заявка обрабатывается модератором до 24 часов."
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("💸 Запросить вывод", callback_data="request_withdraw")],
            [InlineKeyboardButton("◀️ Назад", callback_data="back_menu")],
        ])
    else:
        need = MIN_WITHDRAWAL - bal
        text += (
            f"❌ Нужно ещё {need:.1f} ⭐\n\n"
            "Почему так много? У нас легко заработать и в данный момент наши модераторы по выплатам очень заняты. "
            "На данный момент мы лучшие по ценам (самые высокие)."
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("💰 Заработать", callback_data="earn")],
            [InlineKeyboardButton("◀️ Назад", callback_data="back_menu")],
        ])

    await q.edit_message_text(text, reply_markup=kb)


async def cb_request_withdraw(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id

    user = get_user(uid)
    if not user or user[4] < MIN_WITHDRAWAL:
        await q.edit_message_text("❌ Недостаточно средств для вывода.", reply_markup=back_kb("withdraw"))
        return

    bal = user[4]
    create_withdrawal(uid, bal)
    new = get_user(uid)
    new_bal = new[4] if new else 0

    text = (
        f"✅ Заявка создана!\n\n"
        f"💸 Сумма: {bal:.1f} ⭐\n"
        f"💰 Баланс: {new_bal:.1f} ⭐\n\n"
        "⏰ Модератор обработает заявку в течение 24 часов.\n"
        "📋 Проверить статус можно командой /rep"
    )

    await q.edit_message_text(text, reply_markup=back_kb("menu"))


async def cb_refs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id

    me = await context.bot.get_me()
    bot_name = me.username
    link = "https://t.me/" + bot_name + "?start=ref_" + str(uid)

    refs = get_referrals_count(uid)
    earn = get_referral_earnings(uid)

    text = (
        f"👥 Реферальная система\n\n"
        f"🔗 Ваша ссылка:\n{link}\n\n"
        f"👥 Приглашено: {refs}\n"
        f"🎁 Заработано: {earn:.1f} ⭐\n\n"
        f"🎉 За каждого друга — +{REFERRAL_REWARD} ⭐!"
    )

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📤 Поделиться", url="https://t.me/share/url?url=" + link + "&text=Зарабатывай+Stars!")],
        [InlineKeyboardButton("◀️ Назад", callback_data="back_menu")],
    ])

    await q.edit_message_text(text, reply_markup=kb)


async def cb_back(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    to = q.data.replace("back_", "")

    if to == "menu":
        await start(update, context)
    elif to == "earn":
        await cb_earn(update, context)
    elif to == "withdraw":
        await cb_withdraw(update, context)
    elif to == "refs":
        await cb_refs(update, context)
    elif to == "dev":
        await cmd_dev(update, context)


# ========== СЛУЖЕБНАЯ КОМАНДА ==========
async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    await update.message.reply_text(f"👤 Ваш ID: <code>{uid}</code>", parse_mode="HTML")


async def cmd_rep(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает пользователю реальный статус его заявок на вывод."""
    uid = update.effective_user.id
    rows = get_user_withdrawals(uid)

    if not rows:
        await update.message.reply_text("📋 У тебя пока нет заявок на вывод.\nСоздать заявку: /start → 💸 Вывод")
        return

    status_labels = {
        "pending": "⏳ В обработке",
        "approved": "✅ Выплачено",
        "declined": "❌ Отклонена",
    }

    text = "📋 <b>Твои заявки на вывод</b>\n\n"
    for r in rows:
        wid, wuid, amount, status, created, completed = r
        label = status_labels.get(status, status)
        date_str = created.split("T")[0] if created else "-"
        text += f"#{wid} | {amount:.1f} ⭐ | {label} | {date_str}\n"

    text += "\n⏰ Обычный срок обработки — до 24 часов."
    await update.message.reply_text(text, parse_mode="HTML")


# ========== DEV-КОМАНДЫ (для 5845336275) ==========
async def cmd_dev(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid != DEV_ID:
        return

    stats = get_stats()
    text = (
        "🛡 <b>Dev-панель</b>\n\n"
        f"👤 Пользователей: {stats['users']}\n"
        f"📋 Заданий: {stats['tasks']}\n"
        f"✅ Выполнено: {stats['completed']}\n"
        f"💰 Заработано: {stats['earned']:.1f} ⭐\n"
        f"💸 Выведено: {stats['withdrawn']:.1f} ⭐\n\n"
        "Что хотите сделать?"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Статистика по каналам", callback_data="dev_stats")],
        [InlineKeyboardButton("➕ Добавить канал", callback_data="dev_add")],
        [InlineKeyboardButton("📋 Список каналов", callback_data="dev_list")],
        [InlineKeyboardButton("📡 Каналы, где бот админ", callback_data="dev_channels")],
    ])
    await update.message.reply_text(text, reply_markup=kb, parse_mode="HTML")


async def cb_dev_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid != DEV_ID:
        return

    tasks = get_all_tasks()
    if not tasks:
        await q.edit_message_text("❌ Нет каналов.", reply_markup=back_kb("dev"))
        return

    text = "📊 <b>Статистика по каналам</b>\n\n"
    for t in tasks:
        st = get_task_stats(t[0])
        status = "🟢" if t[5] else "🔴"
        text += (
            f"{status} <b>{t[2]}</b> (#{t[0]})\n"
            f"  📝 {t[3]}\n"
            f"  💰 Награда: {t[4]} ⭐\n"
            f"  👥 Выдано: {st['total']} | ✅ Выполнено: {st['done']} | 💰 Заработано: {st['earned']:.1f} ⭐\n\n"
        )

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Обновить", callback_data="dev_stats")],
        [InlineKeyboardButton("◀️ Назад", callback_data="back_dev")],
    ])
    await q.edit_message_text(text, reply_markup=kb, parse_mode="HTML")


async def cb_dev_add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid != DEV_ID:
        return

    context.user_data["dev_mode"] = "add"
    await q.edit_message_text(
        "➕ <b>Добавление канала</b>\n\n"
        "Отправьте сообщение в формате:\n"
        "<code>Ссылка | Название | Описание</code>\n\n"
        "Пример:\n"
        "<code>https://t.me/mychannel | Мой Канал | Канал о всём</code>",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Отмена", callback_data="back_dev")]]),
        parse_mode="HTML"
    )


async def cb_dev_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid != DEV_ID:
        return

    tasks = get_all_tasks()
    if not tasks:
        await q.edit_message_text("❌ Нет каналов.", reply_markup=back_kb("dev"))
        return

    buttons = []
    for t in tasks:
        status = "🟢" if t[5] else "🔴"
        buttons.append([InlineKeyboardButton(f"{status} {t[2]} (#{t[0]})", callback_data="dev_edit_" + str(t[0]))])
    buttons.append([InlineKeyboardButton("◀️ Назад", callback_data="back_dev")])

    await q.edit_message_text("📋 <b>Каналы</b>\n\nВыбери канал для редактирования:", reply_markup=InlineKeyboardMarkup(buttons), parse_mode="HTML")


async def cb_dev_channels(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid != DEV_ID:
        return

    channels = get_admin_channels()
    if not channels:
        await q.edit_message_text(
            "❌ Нет каналов, где бот является администратором.\n\n"
            "Добавь бота админом в нужный канал и нажми «Обновить».",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Обновить", callback_data="dev_channels")],
                [InlineKeyboardButton("◀️ Назад", callback_data="back_dev")],
            ])
        )
        return

    buttons = []
    for ch in channels:
        chat_id, title, username, chat_type, invite_link, added_at, is_admin = ch
        label = f"📡 {title or username or chat_id}"
        buttons.append([InlineKeyboardButton(label, callback_data="dev_pick_" + str(chat_id))])
    buttons.append([InlineKeyboardButton("🔄 Обновить", callback_data="dev_channels")])
    buttons.append([InlineKeyboardButton("◀️ Назад", callback_data="back_dev")])

    await q.edit_message_text(
        "📡 <b>Каналы, где бот админ</b>\n\n"
        "Нажми на канал — задание с ним добавится автоматически:",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode="HTML"
    )


async def cb_dev_pick_channel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid != DEV_ID:
        return

    chat_id = int(q.data.replace("dev_pick_", ""))
    ch = get_channel_by_id(chat_id)
    if not ch:
        await q.edit_message_text("❌ Канал не найден.", reply_markup=back_kb("dev"))
        return

    _, title, username, chat_type, invite_link, added_at, is_admin = ch

    url = await get_channel_link(context, chat_id, username, invite_link)
    if not url:
        await q.edit_message_text(
            f"❌ Не удалось получить ссылку на канал «{title}».\n\n"
            "У канала нет юзернейма, а боту не хватает прав, чтобы создать invite-ссылку "
            "(нужно право «Добавление участников по ссылке»).",
            reply_markup=back_kb("dev")
        )
        return

    add_task(url, title or username or str(chat_id), "", REWARD_PER_TASK)

    await q.edit_message_text(
        f"✅ Задание добавлено!\n\n"
        f"📢 <b>{title}</b>\n"
        f"🔗 {url}\n"
        f"💰 Награда: {REWARD_PER_TASK} ⭐",
        reply_markup=back_kb("dev"),
        parse_mode="HTML",
        disable_web_page_preview=True
    )


async def cb_dev_edit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid != DEV_ID:
        return

    tid = int(q.data.replace("dev_edit_", ""))
    task = get_task(tid)
    if not task:
        await q.edit_message_text("❌ Канал не найден.", reply_markup=back_kb("dev"))
        return

    context.user_data["dev_edit_id"] = tid
    st = get_task_stats(tid)
    text = (
        f"📢 <b>{task[2]}</b> (#{tid})\n\n"
        f"📝 {task[3]}\n"
        f"🔗 {task[1]}\n"
        f"💰 Награда: {task[4]} ⭐\n"
        f"👥 Выдано: {st['total']} | ✅ Выполнено: {st['done']} | 💰 Заработано: {st['earned']:.1f} ⭐\n\n"
        "Что хотите сделать?"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ Редактировать", callback_data="dev_edit_field")],
        [InlineKeyboardButton("🗑 Удалить", callback_data="dev_delete_" + str(tid))],
        [InlineKeyboardButton("◀️ Назад", callback_data="dev_list")],
    ])
    await q.edit_message_text(text, reply_markup=kb, parse_mode="HTML")


async def cb_dev_delete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid != DEV_ID:
        return

    tid = int(q.data.replace("dev_delete_", ""))
    remove_task(tid)
    await q.edit_message_text(f"🗑 Канал #{tid} удалён.", reply_markup=back_kb("dev"))


async def cb_dev_edit_field(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid != DEV_ID:
        return

    tid = context.user_data.get("dev_edit_id")
    if not tid:
        await q.edit_message_text("❌ Ошибка.", reply_markup=back_kb("dev"))
        return

    context.user_data["dev_mode"] = "edit"
    task = get_task(tid)
    text = (
        f"✏️ <b>Редактирование #{tid}</b>\n\n"
        f"Текущее:\n"
        f"Ссылка: {task[1]}\n"
        f"Название: {task[2]}\n"
        f"Описание: {task[3]}\n"
        f"Награда: {task[4]} ⭐\n\n"
        "Отправьте новые данные в формате:\n"
        "<code>Ссылка | Название | Описание | Награда</code>\n\n"
        "Используйте '-' для пропуска поля."
    )
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Отмена", callback_data="dev_edit_" + str(tid))]]), parse_mode="HTML")


async def handle_dev_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid != DEV_ID:
        return

    mode = context.user_data.get("dev_mode")
    if not mode:
        return

    text = update.message.text.strip()
    parts = [p.strip() for p in text.split("|")]

    if mode == "add":
        if len(parts) < 2:
            await update.message.reply_text("❌ Формат: URL | Название | [Описание]")
            return
        url = parts[0]
        name = parts[1]
        desc = parts[2] if len(parts) > 2 else ""
        add_task(url, name, desc, REWARD_PER_TASK)
        context.user_data.pop("dev_mode", None)
        await update.message.reply_text(f"✅ Канал «{name}» добавлен!", reply_markup=back_kb("dev"))

    elif mode == "edit":
        tid = context.user_data.get("dev_edit_id")
        if not tid:
            await update.message.reply_text("❌ Ошибка.")
            return
        url = parts[0] if len(parts) > 0 and parts[0] != "-" else None
        name = parts[1] if len(parts) > 1 and parts[1] != "-" else None
        desc = parts[2] if len(parts) > 2 and parts[2] != "-" else None
        reward = float(parts[3]) if len(parts) > 3 and parts[3] != "-" else None
        update_task(tid, url=url, name=name, desc=desc, reward=reward)
        context.user_data.pop("dev_mode", None)
        context.user_data.pop("dev_edit_id", None)
        await update.message.reply_text(f"✅ Канал #{tid} обновлён!", reply_markup=back_kb("dev"))


async def cb_dev_back(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid != DEV_ID:
        return
    context.user_data.pop("dev_mode", None)
    context.user_data.pop("dev_edit_id", None)
    await cmd_dev(update, context)


# ========== АДМИН-КОМАНДЫ ==========
async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in ADMIN_IDS:
        await update.message.reply_text("❌ Доступ запрещен.")
        return

    stats = get_stats()
    text = (
        "🛠 Админ-панель\n\n"
        f"👤 Пользователей: {stats['users']}\n"
        f"📋 Заданий: {stats['tasks']}\n"
        f"✅ Выполнено: {stats['completed']}\n"
        f"💰 Заработано всего: {stats['earned']:.1f} ⭐\n"
        f"💸 Выведено всего: {stats['withdrawn']:.1f} ⭐\n"
        f"⏳ Заявок на вывод: {stats['pending']}\n\n"
        "Команды:\n"
        "/addtask URL | Name | Desc\n"
        "/deltask ID\n"
        "/withdrawals"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 Заявки", callback_data="admin_withdrawals")],
        [InlineKeyboardButton("📋 Задания", callback_data="admin_tasks")],
    ])
    await update.message.reply_text(text, reply_markup=kb)


async def cmd_addtask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in ADMIN_IDS:
        return

    if not context.args:
        await update.message.reply_text("❌ Формат: /addtask URL | Name | [Desc]")
        return

    text = " ".join(context.args)
    parts = text.split("|")
    if len(parts) < 2:
        await update.message.reply_text("❌ Формат: /addtask URL | Name | [Desc]")
        return

    url = parts[0].strip()
    name = parts[1].strip()
    desc = parts[2].strip() if len(parts) > 2 else ""

    add_task(url, name, desc, REWARD_PER_TASK)
    await update.message.reply_text(f"✅ Задание «{name}» добавлено!")


async def cmd_deltask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in ADMIN_IDS:
        return

    if not context.args:
        await update.message.reply_text("❌ Формат: /deltask ID")
        return

    try:
        tid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("❌ ID должен быть числом.")
        return

    remove_task(tid)
    await update.message.reply_text(f"✅ Задание {tid} удалено.")


async def cmd_withdrawals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in ADMIN_IDS:
        return

    rows = get_pending_withdrawals()
    if not rows:
        await update.message.reply_text("✅ Нет ожидающих заявок.")
        return

    text = "⏳ Заявки на вывод:\n\n"
    buttons = []
    for r in rows:
        wid, wuid, amount, status, created, completed, username = r
        text += f"#{wid} | {username or wuid} | {amount:.1f} ⭐\n"
        buttons.append([InlineKeyboardButton(f"✅ #{wid} — {amount:.1f} ⭐", callback_data="approve_" + str(wid))])

    await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(buttons))


# ========== АДМИН-КНОПКИ ==========
async def cb_admin_withdrawals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid not in ADMIN_IDS:
        return

    rows = get_pending_withdrawals()
    if not rows:
        await q.edit_message_text("✅ Нет ожидающих заявок.")
        return

    text = "⏳ Заявки на вывод:\n\n"
    buttons = []
    for r in rows:
        wid, wuid, amount, status, created, completed, username = r
        text += f"#{wid} | {username or wuid} | {amount:.1f} ⭐\n"
        buttons.append([InlineKeyboardButton(f"✅ #{wid} — {amount:.1f} ⭐", callback_data="approve_" + str(wid))])
    buttons.append([InlineKeyboardButton("🔄 Обновить", callback_data="admin_withdrawals")])

    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons))


async def cb_approve(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid not in ADMIN_IDS:
        return

    wid = int(q.data.replace("approve_", ""))
    approve_withdrawal(wid)
    await q.edit_message_text(f"✅ Заявка #{wid} одобрена.")


async def cb_admin_tasks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    if uid not in ADMIN_IDS:
        return

    tasks = get_all_tasks()
    if not tasks:
        await q.edit_message_text("❌ Нет заданий.")
        return

    text = "📋 Все задания:\n\n"
    for t in tasks:
        status = "🟢" if t[5] else "🔴"
        text += f"{status} {t[0]}. {t[2]} — {t[1]}\n"

    await q.edit_message_text(text)


# ========== MAIN ==========
def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        logger.error("TELEGRAM_BOT_TOKEN не задан!")
        return

    init_db()

    app = ApplicationBuilder().token(token).build()

    # Пользователи
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(cb_earn, pattern="^earn$"))
    app.add_handler(CallbackQueryHandler(cb_task, pattern="^task_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_check, pattern="^check_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_profile, pattern="^profile$"))
    app.add_handler(CallbackQueryHandler(cb_withdraw, pattern="^withdraw$"))
    app.add_handler(CallbackQueryHandler(cb_request_withdraw, pattern="^request_withdraw$"))
    app.add_handler(CallbackQueryHandler(cb_refs, pattern="^refs$"))
    app.add_handler(CallbackQueryHandler(cb_back, pattern="^back_.+$"))

    # Админ
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("rep", cmd_rep))
    app.add_handler(CommandHandler("admin", cmd_admin))
    app.add_handler(CommandHandler("addtask", cmd_addtask))
    app.add_handler(CommandHandler("deltask", cmd_deltask))
    app.add_handler(CommandHandler("withdrawals", cmd_withdrawals))
    app.add_handler(CallbackQueryHandler(cb_admin_withdrawals, pattern="^admin_withdrawals$"))
    app.add_handler(CallbackQueryHandler(cb_approve, pattern="^approve_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_admin_tasks, pattern="^admin_tasks$"))

    # Dev-панель
    app.add_handler(CommandHandler("dev", cmd_dev))
    app.add_handler(CallbackQueryHandler(cb_dev_stats, pattern="^dev_stats$"))
    app.add_handler(CallbackQueryHandler(cb_dev_add, pattern="^dev_add$"))
    app.add_handler(CallbackQueryHandler(cb_dev_list, pattern="^dev_list$"))
    app.add_handler(CallbackQueryHandler(cb_dev_channels, pattern="^dev_channels$"))
    app.add_handler(CallbackQueryHandler(cb_dev_pick_channel, pattern="^dev_pick_-?\d+$"))
    app.add_handler(CallbackQueryHandler(cb_dev_edit, pattern="^dev_edit_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_dev_delete, pattern="^dev_delete_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_dev_edit_field, pattern="^dev_edit_field$"))
    app.add_handler(CallbackQueryHandler(cb_dev_back, pattern="^back_dev$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_dev_text))

    # Отслеживание статуса бота в каналах (для списка "Каналы, где бот админ")
    app.add_handler(ChatMemberHandler(track_chat_member, ChatMemberHandler.MY_CHAT_MEMBER))

    logger.info("Бот запущен...")
    app.run_polling()


if __name__ == "__main__":
    main()
