import asyncio
import sqlite3
import os
import time
import logging
import sys
import io
from aiogram import Bot, Dispatcher, types, F
from aiogram.types import LabeledPrice, PreCheckoutQuery, Message
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from telethon import TelegramClient, functions
from telethon.errors import (
    SessionPasswordNeededError,
    ChatWriteForbiddenError,
    ChannelPrivateError
)

# --- ИМПОРТ CRYPTOPAY ---
try:
    from aiocryptopay import AioCryptoPay, Networks
except ImportError:
    AioCryptoPay = None

# --- КОНФИГУРАЦИЯ ---
API_TOKEN = '8648072212:AAE-hC9VtVpHpAgdY3tgj8GNNEucu1QfRXc'
API_ID = 20652575
API_HASH = 'c0d5c94ec3c668444dca9525940d876d'
ADMIN_ID = 7785932103
CRYPTO_PAY_TOKEN = '540011:AARTDw8jiNvxfbJNrCKkEp4l6l50XTuJOYX'
STAR_RATE = 0.02

# ССЫЛКИ НА КАРТИНКИ (Замени на свои FileID или прямые ссылки)
IMG_MAIN = "https://i.imgur.com/8n9n8n8.jpg"
IMG_CATALOG = "https://i.imgur.com/8n9n8n8.jpg"
IMG_BALANCE = "https://i.imgur.com/8n9n8n8.jpg"
IMG_MY_RENT = "https://i.imgur.com/8n9n8n8.jpg"

logging.basicConfig(level=logging.INFO, stream=sys.stdout, format='%(levelname)s:%(name)s:%(message)s')
logger = logging.getLogger(__name__)

bot = Bot(token=API_TOKEN)
dp = Dispatcher()

crypto = None
if AioCryptoPay:
    crypto = AioCryptoPay(token=CRYPTO_PAY_TOKEN, network=Networks.MAIN_NET)

# --- БАЗА ДАННЫХ ---
db = sqlite3.connect('bot_data.db', check_same_thread=False)
cur = db.cursor()


def init_db():
    cur.execute('''CREATE TABLE IF NOT EXISTS accounts 
                   (phone TEXT PRIMARY KEY, owner_id INTEGER, expires INTEGER, 
                    text TEXT DEFAULT 'Привет!', photo_id TEXT, 
                    interval INTEGER DEFAULT 30, chats TEXT DEFAULT '',
                    is_running INTEGER DEFAULT 0, price_per_min REAL DEFAULT 0.10)''')
    cur.execute('''CREATE TABLE IF NOT EXISTS users 
                   (user_id INTEGER PRIMARY KEY, balance REAL DEFAULT 0.0)''')
    db.commit()


init_db()


class States(StatesGroup):
    waiting_for_phone = State()
    waiting_for_code = State()
    waiting_for_password = State()
    waiting_for_rent_time = State()
    edit_text = State()
    edit_chats = State()
    edit_photo = State()
    edit_interval = State()
    top_up_amount = State()


# --- ВСПОМОГАТЕЛЬНЫЕ ---
def get_balance(user_id):
    cur.execute('INSERT OR IGNORE INTO users (user_id) VALUES (?)', (user_id,))
    cur.execute('SELECT balance FROM users WHERE user_id = ?', (user_id,))
    res = cur.fetchone()
    return round(res[0], 2)


def add_balance(user_id, amount):
    cur.execute('UPDATE users SET balance = balance + ? WHERE user_id = ?', (amount, user_id))
    db.commit()


def main_menu():
    kb = ReplyKeyboardBuilder()
    kb.button(text="📂 Каталог аккаунтов")
    kb.button(text="🔑 Моя аренда")
    kb.button(text="💰 Баланс")
    kb.adjust(2, 1)
    return kb.as_markup(resize_keyboard=True)


# --- ОСНОВНЫЕ КОМАНДЫ ---

@dp.message(Command("start"))
async def start_cmd(message: Message, state: FSMContext):
    await state.clear()
    await message.answer_photo(
        photo=IMG_MAIN,
        caption="👋 Добро пожаловать! Выберите нужный раздел в меню ниже:",
        reply_markup=main_menu()
    )


# --- ОПЛАТА (STARS & CRYPTO) ---

@dp.pre_checkout_query()
async def process_pre_checkout(pre_checkout_query: PreCheckoutQuery):
    await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)


@dp.message(F.successful_payment)
async def success_payment(message: Message):
    payload = message.successful_payment.invoice_payload
    if payload.startswith("pay_"):
        amt = float(payload.split("_")[1])
        add_balance(message.from_user.id, amt)
        await message.answer(f"✅ Баланс успешно пополнен на ${round(amt, 2)}")


@dp.message(F.text == "💰 Баланс")
async def bal_menu(message: Message):
    bal = get_balance(message.from_user.id)
    kb = InlineKeyboardBuilder()
    kb.button(text="💎 Stars", callback_data="topup_stars")
    kb.button(text="🔌 CryptoPay", callback_data="topup_crypto")
    await message.answer_photo(
        photo=IMG_BALANCE,
        caption=f"💳 Ваш текущий баланс: **${bal}**\n\nВыберите способ пополнения:",
        reply_markup=kb.as_markup(),
        parse_mode="Markdown"
    )


@dp.callback_query(F.data.startswith("topup_"))
async def topup_init(call: types.CallbackQuery, state: FSMContext):
    method = call.data.split("_")[1]
    await state.update_data(method=method)
    await call.message.answer("Введите сумму (в Stars или USD):")
    await state.set_state(States.top_up_amount)


@dp.message(States.top_up_amount)
async def create_pay(message: Message, state: FSMContext):
    data = await state.get_data()
    try:
        val = float(message.text.replace(",", ".").strip())
        if val <= 0: raise ValueError
    except:
        return await message.answer("❌ Введите корректное число.")

    if data['method'] == 'stars':
        usd = val * STAR_RATE
        await message.answer_invoice(
            title="Пополнение баланса", description=f"Зачисление ${round(usd, 2)}",
            payload=f"pay_{usd}", currency="XTR",
            prices=[LabeledPrice(label="XTR", amount=int(val))]
        )
    elif crypto:
        try:
            inv = await crypto.create_invoice(asset='USDT', amount=val)
            kb = InlineKeyboardBuilder()
            kb.button(text="💳 Оплатить", url=inv.bot_invoice_url)
            kb.button(text="🔄 Проверить", callback_data=f"chk_{inv.invoice_id}_{val}")
            await message.answer(f"💎 Счет на ${val} USDT создан:", reply_markup=kb.as_markup())
        except Exception as e:
            await message.answer(f"Ошибка API: {e}")
    await state.clear()


@dp.callback_query(F.data.startswith("chk_"))
async def check_pay(call: types.CallbackQuery):
    _, inv_id, amt = call.data.split("_")
    inv = await crypto.get_invoices(invoice_ids=int(inv_id))
    if inv and inv.status == 'paid':
        add_balance(call.from_user.id, float(amt))
        await call.message.edit_text(f"✅ Баланс пополнен на ${amt}!")
    else:
        await call.answer("❌ Оплата не подтверждена.", show_alert=True)


# --- КАТАЛОГ И АРЕНДА ---

@dp.message(F.text == "📂 Каталог аккаунтов")
async def catalog(message: Message):
    cur.execute('SELECT phone, price_per_min FROM accounts WHERE owner_id IS NULL OR expires < ?', (int(time.time()),))
    rows = cur.fetchall()
    if not rows: return await message.answer("📭 Свободных аккаунтов пока нет.")

    kb = InlineKeyboardBuilder()
    for r in rows: kb.button(text=f"📱 {r[0]} — ${r[1]}/мин", callback_data=f"rent_{r[0]}")
    await message.answer_photo(
        photo=IMG_CATALOG,
        caption="🛒 Выберите номер для аренды:",
        reply_markup=kb.adjust(1).as_markup()
    )


@dp.callback_query(F.data.startswith("rent_"))
async def rent_start(call: types.CallbackQuery, state: FSMContext):
    await state.update_data(rent_phone=call.data.split("_")[1])
    await call.message.answer("На сколько минут арендуем?")
    await state.set_state(States.waiting_for_rent_time)


@dp.message(States.waiting_for_rent_time)
async def rent_fin(message: Message, state: FSMContext):
    data = await state.get_data()
    try:
        m = int(message.text)
        cur.execute('SELECT price_per_min FROM accounts WHERE phone = ?', (data['rent_phone'],))
        cost = round(m * cur.fetchone()[0], 2)
        if get_balance(message.from_user.id) < cost: return await message.answer("❌ Недостаточно средств.")
        add_balance(message.from_user.id, -cost)
        exp = int(time.time()) + (m * 60)
        cur.execute('UPDATE accounts SET owner_id = ?, expires = ?, is_running = 0 WHERE phone = ?',
                    (message.from_user.id, exp, data['rent_phone']))
        db.commit()
        await message.answer("✅ Арендовано! Перейдите в раздел 'Моя аренда' для запуска.")
        await state.clear()
    except:
        await message.answer("Ошибка ввода. Введите число минут.")


# --- МОЯ АРЕНДА И УПРАВЛЕНИЕ ---

@dp.message(F.text == "🔑 Моя аренда")
async def my_rent(message: Message):
    cur.execute('SELECT phone FROM accounts WHERE owner_id = ? AND expires > ?',
                (message.from_user.id, int(time.time())))
    rows = cur.fetchall()
    if not rows: return await message.answer("У вас нет активных арен.")

    kb = InlineKeyboardBuilder()
    for (p,) in rows: kb.button(text=f"⚙️ {p}", callback_data=f"manage_{p}")
    await message.answer_photo(
        photo=IMG_MY_RENT,
        caption="🔧 Список ваших номеров. Нажмите для настройки:",
        reply_markup=kb.adjust(1).as_markup()
    )


@dp.callback_query(F.data.startswith("manage_"))
async def manage_acc(call: types.CallbackQuery):
    p = call.data.split("_")[1]
    cur.execute('SELECT is_running FROM accounts WHERE phone = ?', (p,))
    res = cur.fetchone()
    kb = InlineKeyboardBuilder()
    kb.button(text="📝 Текст", callback_data=f"set_text_{p}")
    kb.button(text="🖼 Фото", callback_data=f"set_photo_{p}")
    kb.button(text="👥 Чаты", callback_data=f"set_chats_{p}")
    kb.button(text="⏳ Сек", callback_data=f"set_int_{p}")
    kb.button(text="🛑 СТОП" if res[0] else "🚀 ПУСК", callback_data=f"{'off' if res[0] else 'on'}_{p}")
    kb.button(text="❌ ОТМЕНИТЬ АРЕНДУ", callback_data=f"cancel_{p}")

    await call.message.edit_caption(
        caption=f"📱 Управление номером: {p}\nСтатус: {'РАБОТАЕТ' if res[0] else 'НА ПАУЗЕ'}",
        reply_markup=kb.adjust(2).as_markup()
    )


@dp.callback_query(F.data.startswith("cancel_"))
async def cancel_rent(call: types.CallbackQuery):
    p = call.data.split("_")[1]
    cur.execute('UPDATE accounts SET owner_id = NULL, expires = 0, is_running = 0 WHERE phone = ?', (p,))
    db.commit()
    await call.message.answer(f"✅ Аренда номера {p} отменена.")


# --- РАССЫЛКА (TELETHON) ---

async def broadcast_loop(phone):
    client = TelegramClient(f"sessions/{phone}", API_ID, API_HASH)
    try:
        await client.connect()
        if not await client.is_user_authorized(): return
        while True:
            cur.execute('SELECT is_running, text, interval, chats, expires, photo_id FROM accounts WHERE phone = ?',
                        (phone,))
            res = cur.fetchone()
            if not res or not res[0] or int(time.time()) > res[4]:
                cur.execute('UPDATE accounts SET is_running = 0 WHERE phone = ?', (phone,))
                db.commit();
                break

            chats = [c.strip() for c in res[3].split(',') if c.strip()]
            for chat in chats:
                cur.execute('SELECT is_running FROM accounts WHERE phone = ?', (phone,))
                if not cur.fetchone()[0]: break
                try:
                    if res[5]:  # Отправка фото
                        f = await bot.get_file(res[5])
                        p_io = await bot.download_file(f.file_path)
                        buf = io.BytesIO(p_io.getvalue());
                        buf.name = "img.jpg"
                        await client.send_file(chat, buf, caption=res[1], force_document=False)
                    else:
                        await client.send_message(chat, res[1])
                except:
                    try:
                        await client(functions.channels.JoinChannelRequest(channel=chat))
                        await asyncio.sleep(1)
                    except:
                        pass
                await asyncio.sleep(res[2])
            await asyncio.sleep(10)
    finally:
        await client.disconnect()


# --- АДМИН-КОМАНДЫ ---

@dp.message(Command("addacc"))
async def add_acc_start(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    await message.answer("📱 Введите номер телефона (+7...):")
    await state.set_state(States.waiting_for_phone)


@dp.message(Command("givebal"))
async def adm_give(message: Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID: return
    try:
        uid, amt = command.args.split()
        add_balance(int(uid), float(amt))
        await message.answer(f"✅ Баланс {uid} пополнен на ${amt}")
    except:
        pass


# --- НАСТРОЙКИ ПАРАМЕТРОВ ---

@dp.callback_query(F.data.startswith("set_"))
async def set_p(call: types.CallbackQuery, state: FSMContext):
    cmd, p = call.data.split("_")[1], call.data.split("_")[2]
    await state.update_data(target=p)
    st_map = {"text": States.edit_text, "photo": States.edit_photo, "chats": States.edit_chats,
              "int": States.edit_interval}
    await call.message.answer(f"Введите новое значение для {cmd}:")
    await state.set_state(st_map[cmd])


@dp.message(States.edit_text)
async def u_t(m: Message, state: FSMContext):
    d = await state.get_data();
    cur.execute('UPDATE accounts SET text = ? WHERE phone = ?', (m.text, d['target']))
    db.commit();
    await m.answer("✅ Сохранено");
    await state.clear()


@dp.message(States.edit_photo)
async def u_p(m: Message, state: FSMContext):
    d = await state.get_data()
    fid = m.photo[-1].file_id if m.photo else None
    cur.execute('UPDATE accounts SET photo_id = ? WHERE phone = ?', (fid, d['target']))
    db.commit();
    await m.answer("✅ Фото обновлено");
    await state.clear()


@dp.message(States.edit_chats)
async def u_c(m: Message, state: FSMContext):
    d = await state.get_data();
    cur.execute('UPDATE accounts SET chats = ? WHERE phone = ?', (m.text, d['target']))
    db.commit();
    await m.answer("✅ Чаты сохранены");
    await state.clear()


@dp.message(States.edit_interval)
async def u_i(m: Message, state: FSMContext):
    if m.text.isdigit():
        d = await state.get_data();
        cur.execute('UPDATE accounts SET interval = ? WHERE phone = ?', (int(m.text), d['target']))
        db.commit();
        await m.answer("✅ Интервал обновлен");
        await state.clear()


@dp.callback_query(F.data.startswith(("on_", "off_")))
async def sw_toggle(call: types.CallbackQuery):
    p = call.data.split("_")[1]
    is_on = 1 if "on" in call.data else 0
    cur.execute('UPDATE accounts SET is_running = ? WHERE phone = ?', (is_on, p))
    db.commit()
    if is_on: asyncio.create_task(broadcast_loop(p))
    await manage_acc(call)


# --- ДОБАВЛЕНИЕ НОМЕРА (ADMIN) ---

@dp.message(States.waiting_for_phone)
async def h_phone(m: Message, state: FSMContext):
    p = m.text.strip().replace(" ", "")
    c = TelegramClient(f"sessions/{p}", API_ID, API_HASH)
    await c.connect()
    try:
        req = await c.send_code_request(p)
        await state.update_data(phone=p, hash=req.phone_code_hash)
        await m.answer("📩 Введите код из Telegram:");
        await state.set_state(States.waiting_for_code)
    except Exception as e:
        await m.answer(f"Ошибка: {e}"); await state.clear()
    finally:
        await c.disconnect()


@dp.message(States.waiting_for_code)
async def h_code(m: Message, state: FSMContext):
    d = await state.get_data()
    c = TelegramClient(f"sessions/{d['phone']}", API_ID, API_HASH)
    await c.connect()
    try:
        await c.sign_in(d['phone'], m.text.strip(), phone_code_hash=d['hash'])
        cur.execute('INSERT OR REPLACE INTO accounts (phone, is_running) VALUES (?, 0)', (d['phone'],))
        db.commit();
        await m.answer("✅ Номер добавлен.");
        await state.clear()
    except SessionPasswordNeededError:
        await m.answer("🔐 Введите 2FA пароль:");
        await state.set_state(States.waiting_for_password)
    except Exception as e:
        await m.answer(f"Ошибка: {e}")
    finally:
        await c.disconnect()


@dp.message(States.waiting_for_password)
async def h_2fa(m: Message, state: FSMContext):
    d = await state.get_data()
    c = TelegramClient(f"sessions/{d['phone']}", API_ID, API_HASH)
    await c.connect()
    try:
        await c.sign_in(password=m.text.strip())
        cur.execute('INSERT OR REPLACE INTO accounts (phone, is_running) VALUES (?, 0)', (d['phone'],))
        db.commit();
        await m.answer("✅ Номер добавлен (2FA).");
        await state.clear()
    except Exception as e:
        await m.answer(f"Ошибка: {e}")
    finally:
        await c.disconnect()


# --- СТАРТ ---

async def main():
    if not os.path.exists('sessions'): os.makedirs('sessions')
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())