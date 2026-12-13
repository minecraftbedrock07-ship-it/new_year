"""
Telegram-бот: обратный отсчёт + ежедневные видео + Gemini AI (разговор и юмористические сводки в новогоднем стиле).

Установка:
    pip install aiogram aiohttp aiohttp-socks google-genai aiosqlite python-dotenv

Переменная окружения:
    BOT_TOKEN — токен Telegram бота
    GEMINI_API_KEY — ключ API от Google Gemini

Владелец:
    OWNER_ID — твой Telegram ID.
"""

import asyncio
import json
import logging
import os
import socket
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import aiohttp
import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.types import BotCommand, Message, FSInputFile
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.filters import Command

# Импорт Gemini API
from google import genai


# ───────────────────── НАСТРОЙКИ ─────────────────────

TOKEN = os.getenv("BOT_TOKEN", "9269484019:AAEZAFQ-BtT0Ncct2Vu9-UiczMrlBD720Hg")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

OWNER_ID = 1377920047

HAPP_PROXY = "socks5://127.0.0.1:10808"

MSK = timezone(timedelta(hours=3), "MSK")

BASE_DIR = Path(__file__).resolve().parent

CHATS_FILE = BASE_DIR / "chats.json"
DB_FILE = BASE_DIR / "bot_messages.db"

GITHUB_VIDEO_URL = (
    "https://raw.githubusercontent.com/"
    "minecraftbedrock07-ship-it/new_year/main/videos/"
)

VIDEO_CACHE = Path(tempfile.gettempdir()) / "newyear_bot_videos"
VIDEO_CACHE.mkdir(parents=True, exist_ok=True)


# ───────────────────── ЛОГИ ──────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("newyear")

dp = Dispatcher()

# Инициализация клиента Gemini
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None


# ───────────────────── БАЗА ДАННЫХ ДЛЯ СООБЩЕНИЙ ──────

async def init_db():
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER,
                thread_id INTEGER,
                user_id INTEGER,
                username TEXT,
                text TEXT,
                timestamp INTEGER
            )
        """)
        await db.commit()

async def save_message(chat_id: int, thread_id: int, user_id: int, username: str, text: str):
    if not text or text.startswith("/"):
        return
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT INTO messages (chat_id, thread_id, user_id, username, text, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            (chat_id, thread_id, user_id, username, text, int(time.time()))
        )
        await db.commit()

async def get_recent_messages(chat_id: int, hours: int = 2):
    since_time = int(time.time()) - (hours * 3600)
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute(
            "SELECT username, text FROM messages WHERE chat_id = ? AND timestamp >= ? ORDER BY timestamp ASC",
            (chat_id, since_time)
        ) as cursor:
            return await cursor.fetchall()


# ───────────────────── GEMINI СЕРВИС (НОВОГОДНИЙ СТИЛЬ) ─

async def ask_gemini(prompt: str) -> str:
    if not gemini_client:
        return "⚠️ Ой, мешок с подарками полон, а API-ключ Gemini забыли положить в переменные окружения!"
    try:
        system_instruction = (
            "Ты — новогодний, остроумный, саркастичный, но по-праздничному безумный бот-собеседник в Telegram-чате. "
            "Ты помешан на Новом годе, мандаринах, оливье, гирляндах и суете. "
            "Любишь шутить, подкалывать участников, сыпать новогодними метафорами и праздничным сарказмом, "
            "но остаешься невероятно интересным и харизматичным собеседником. Отвечай с обилием эмодзи 🎄🎅✨🍊."
        )
        full_prompt = f"{system_instruction}\n\nСообщение смертного: {prompt}"
        
        response = await asyncio.to_thread(
            gemini_client.models.generate_content,
            model="gemini-3.5-flash-lite",
            contents=full_prompt
        )
        return response.text
    except Exception as e:
        log.exception(f"Ошибка Gemini API: {e}")
        return "❄️ У меня в гирлянде короткое замыкание от таких вопросов! Попробуй еще раз позже 🤖🎄"

async def generate_digest(messages: list) -> str:
    if not messages:
        return "❄️ За последние 2 часа в чате была тишина, как в сугробе. Все ушли резать оливье! 🥗😴"
    
    chat_log = "\n".join([f"@{msg[0]}: {msg[1]}" for msg in messages])
    
    prompt = (
        "Вот лог сообщений из новогоднего чата за последние 2 часа:\n"
        f"{chat_log}\n\n"
        "Сделай ультра-смешную, сатирическую и праздничную юмористическую сводку того, "
        "что здесь происходило. Оцени этот базар сквозь призму подготовки к новому году, "
        "добавь едких комментариев от лица новогоднего ИИ, который устал следить за смертными. "
        "Пиши ярко, с праздничным юмором, кучей новогодних эмодзи 🎄🎁🍾 мандаринов и сарказма."
    )
    
    try:
        response = await asyncio.to_thread(
            gemini_client.models.generate_content,
            model="gemini-3.5-flash-lite",
            contents=prompt
        )
        return response.text
    except Exception as e:
        log.exception(f"Ошибка генерации дайджеста: {e}")
        return "🎄 Пытался проанализировать ваш новогодний бред за 2 часа, но мой праздничный процессор расплавился от ёлочного напряжения! 🤡"


# ───────────────────── ОТСЧЁТ ────────────────────────

def plural(number, one, few, many):
    n = abs(number) % 100
    if 11 <= n <= 14:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many

def get_days_left(now=None):
    now = now or datetime.now(MSK)
    target = datetime(now.year + 1, 1, 1, 0, 0, 0, tzinfo=MSK)
    seconds = max(0, int((target - now).total_seconds()))
    return seconds // 86400

def countdown_text_by_days(days, now=None):
    now = now or datetime.now(MSK)
    target = datetime(now.year + 1, 1, 1, 0, 0, 0, tzinfo=MSK)
    total = max(0, int((target - now).total_seconds()))
    hours_total, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    hours = hours_total % 24

    if days == 0:
        left = f"{minutes} мин {seconds} с" if hours_total == 0 else f"{hours_total} ч {minutes} мин {seconds} с"
    else:
        left = f"{days} д {hours:02d}:{minutes:02d}:{seconds:02d}"

    return (
        f"🎄✨ <b>До Нового года {target.year} осталось совсем чуть-чуть!</b> 🍾🎅\n\n"
        f"🎁 <b>{days} {plural(days, 'день', 'дня', 'дней')}</b> до мандаринов и курантов!\n\n"
        f"📅 Дата: {target:%d.%m.%Y}\n"
        f"⏱ Время суеты: {left} ⏳🍊"
    )


# ───────────────────── ЧАТЫ ──────────────────────────

def chats():
    try:
        raw = json.loads(CHATS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []

    if not isinstance(raw, list):
        return []

    result = []
    for item in raw:
        try:
            if isinstance(item, dict):
                chat_id = int(item["chat_id"])
                thread = item.get("thread_id")
                thread_id = int(thread) if thread is not None else None
                result.append((chat_id, thread_id))
            else:
                result.append((int(item), None))
        except (ValueError, TypeError, KeyError):
            log.warning("Некорректная запись чата: %s", item)
    return result

def save_chats(pairs):
    data = []
    for chat_id, thread_id in sorted(pairs, key=lambda p: (p[0], p[1] or 0)):
        item = {"chat_id": chat_id}
        if thread_id is not None:
            item["thread_id"] = thread_id
        data.append(item)
    CHATS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def remember(chat_id, thread_id=None):
    try:
        known = set(chats())
        pair = (chat_id, thread_id)
        if pair not in known:
            known.add(pair)
            save_chats(known)
            log.info("🎄 Сохранён новогодний чат %s, тема %s", chat_id, thread_id)
    except OSError as exc:
        log.warning("Не удалось сохранить чаты: %s", exc)


# ───────────────────── СКАЧИВАНИЕ ВИДЕО ───────────────

async def download_video(day: int):
    filename = f"{day}.mp4"
    cached_path = VIDEO_CACHE / filename

    if cached_path.exists() and cached_path.stat().st_size > 0:
        return cached_path

    url = GITHUB_VIDEO_URL + filename

    try:
        timeout = aiohttp.ClientTimeout(total=120)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as response:
                if response.status == 404:
                    return None
                response.raise_for_status()
                with open(cached_path, "wb") as file:
                    async for chunk in response.content.iter_chunked(65536):
                        file.write(chunk)

        if cached_path.stat().st_size > 0:
            return cached_path
    except Exception:
        log.exception("Ошибка скачивания %s", filename)
        if cached_path.exists():
            cached_path.unlink()
    return None


# ───────────────────── ОТПРАВКА ОТСЧЁТА ───────────────

async def send_countdown(message: Message):
    now = datetime.now(MSK)
    days = get_days_left(now)

    text = countdown_text_by_days(days, now)

    # Гарантированно и мгновенно отправляем текст
    await message.answer(text)

    # Пробуем отправить видео параллельно (без зависаний)
    try:
        video_path = await download_video(days)
        if video_path:
            await message.answer_video(video=FSInputFile(video_path))
    except Exception:
        log.exception("Ошибка отправки праздничного видео")


# ───────────────────── КОМАНДЫ И ОБРАБОТКА ───────────

@dp.message(Command("start", "days", "ny", "newyear"))
async def cmd_days(message: Message):
    log.info(
        "🎄 Новогодняя команда из чата %s, тема %s",
        message.chat.id,
        message.message_thread_id
    )

    await send_countdown(message)

    remember(
        message.chat.id,
        message.message_thread_id
    )


@dp.message(Command("video"))
async def cmd_video(message: Message):
    if message.chat.type != "private":
        await message.answer("🎅 Эту праздничную команду лучше использовать в личных сообщениях, дружище!")
        return

    if not message.from_user or message.from_user.id != OWNER_ID:
        await message.answer("🛑 У тебя нет доступа к мешку с секретными видео Деда Мороза!")
        return

    args = (message.text or "").split()
    if len(args) > 2:
        await message.answer("🎁 Использование: /video или /video 16")
        return

    try:
        days = int(args[1]) if len(args) == 2 else get_days_left()
        if days < 0:
            raise ValueError
    except ValueError:
        await message.answer("🎁 Использование: /video или /video 16")
        return

    await message.answer(f"📦 Распаковываю новогоднее видео {days}.mp4...")

    video_path = await download_video(days)

    if not video_path:
        await message.answer(f"❄️ Упс! Видео {days}.mp4 не найдено на GitHub-ёлке.")
        return

    try:
        await message.answer_video(
            video=FSInputFile(video_path),
            caption=f"🎁 Праздничное видео за {days}-й день до Нового года!"
        )
        log.info("🎅 Владелец забрал видео %s.mp4", days)
    except Exception:
        log.exception("Ошибка отправки видео властью")
        await message.answer("❌ Ошибка при отправке видео подарка.")


@dp.message(F.text)
async def handle_all_messages(message: Message, bot: Bot):
    chat_id = message.chat.id
    thread_id = message.message_thread_id
    user_id = message.from_user.id if message.from_user else 0
    username = message.from_user.username or message.from_user.first_name if message.from_user else "Anonym"
    text = message.text

    # 1. Сохраняем в БД для сводок (исключая команды)
    if not text.startswith("/"):
        await save_message(chat_id, thread_id, user_id, username, text)

    # 2. Команды пропускаем (их ловят хендлеры выше)
    if text.startswith("/"):
        return

    # 3. Проверяем чат (в ЛС отвечаем всегда, в группе — по реплаю или упоминаю)
    is_private = message.chat.type == "private"

    if is_private:
        should_answer = True
        clean_text = text
    else:
        is_reply_to_bot = message.reply_to_message and message.reply_to_message.from_user.id == bot.id
        bot_user = await bot.get_me()
        is_mentioned = bot_user.username and f"@{bot_user.username}" in text
        
        should_answer = is_reply_to_bot or is_mentioned
        
        clean_text = text
        if is_mentioned and bot_user.username:
            clean_text = clean_text.replace(f"@{bot_user.username}", "").strip()

    if should_answer:
        if not clean_text:
            return

        await bot.send_chat_action(chat_id=chat_id, action="typing")
        
        # Получаем новогодний ответ от Gemini
        ai_reply = await ask_gemini(clean_text)
        
        # Отвечаем
        await message.reply(ai_reply)


# ───────────────────── РАССЫЛКА И ДАЙДЖЕСТ ─────────────

async def push_daily_ny(bot: Bot):
    targets = chats()
    if not targets:
        return

    now = datetime.now(MSK)
    days = get_days_left(now)
    text = countdown_text_by_days(days, now)
    video_path = await download_video(days)
    uploaded_file_id = None

    for chat_id, thread_id in targets:
        extra = {}
        if thread_id is not None:
            extra["message_thread_id"] = thread_id

        try:
            await bot.send_message(chat_id=chat_id, text=text, **extra)

            if video_path:
                if uploaded_file_id:
                    await bot.send_video(chat_id=chat_id, video=uploaded_file_id, **extra)
                else:
                    msg = await bot.send_video(chat_id=chat_id, video=FSInputFile(video_path), **extra)
                    if msg.video:
                        uploaded_file_id = msg.video.file_id
        except Exception:
            log.exception("Ошибка новогодней рассылки в чат %s", chat_id)


async def push_ai_digest(bot: Bot):
    targets = chats()
    if not targets:
        return

    for chat_id, thread_id in targets:
        messages = await get_recent_messages(chat_id, hours=2)
        if not messages:
            continue

        digest_text = await generate_digest(messages)
        
        extra = {}
        if thread_id is not None:
            extra["message_thread_id"] = thread_id

        try:
            await bot.send_message(
                chat_id=chat_id, 
                text=f"🎄🎅 **Праздничный дайджест чата за последние 2 часа:**\n\n{digest_text}", 
                parse_mode="Markdown",
                **extra
            )
        except Exception:
            log.exception("Ошибка отправки новогоднего дайджеста в чат %s", chat_id)


# ───────────────────── РАСПИСАНИЕ ────────────────────

def next_midnight(now=None):
    now = now or datetime.now(MSK)
    target = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


async def scheduler(bot: Bot):
    log.info("🎄 Новогодний планировщик запущен.")
    last_digest_time = time.time()

    while True:
        now = datetime.now(MSK)
        target_midnight = next_midnight(now)
        seconds_to_midnight = (target_midnight - now).total_seconds()

        # Каждые 2 часа отправляем юмористический дайджест
        if time.time() - last_digest_time >= 7200:
            try:
                await push_ai_digest(bot)
            except Exception:
                log.exception("Ошибка в задаче праздничного дайджеста")
            last_digest_time = time.time()

        sleep_time = min(60, seconds_to_midnight)
        await asyncio.sleep(max(1, sleep_time))
        
        if abs((datetime.now(MSK) - target_midnight).total_seconds()) < 5:
            try:
                await push_daily_ny(bot)
            except Exception:
                log.exception("Ошибка полуночной новогодней рассылки")


# ───────────────────── ПОДКЛЮЧЕНИЕ ───────────────────

def port_open(host, port, timeout=2):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False

def proxy_candidates():
    if "SOCKS_PROXY" in os.environ:
        proxy = os.environ["SOCKS_PROXY"].strip()
        return [proxy or None]
    parsed = urlparse(HAPP_PROXY)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 10808
    if port_open(host, port):
        return [HAPP_PROXY, None]
    return [None, HAPP_PROXY]

async def connect():
    if not TOKEN:
        raise SystemExit("Не указан BOT_TOKEN в переменных окружения.")

    problems = []
    for proxy in proxy_candidates():
        session = AiohttpSession(proxy=proxy) if proxy else None
        bot = Bot(
            TOKEN,
            session=session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML)
        )
        try:
            me = await bot.get_me()
            log.info("🎄 Подключился как @%s", me.username)
            return bot
        except TelegramUnauthorizedError:
            await bot.session.close()
            raise SystemExit("Telegram отверг токен.")
        except Exception as exc:
            problems.append(f"{proxy or 'без прокси'}: {exc}")
            await bot.session.close()

    raise SystemExit("Не удалось подключиться к Telegram:\n" + "\n".join(problems))


# ───────────────────── ЗАПУСК ────────────────────────

async def main():
    await init_db()

    bot = await connect()

    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="🎄 Запустить новогодний отсчёт"),
            BotCommand(command="days", description="⏳ Сколько до Нового года"),
            BotCommand(command="video", description="🎁 Запросить видео (владелец)")
        ])

        await bot.delete_webhook(drop_pending_updates=True)

        log.info("🎅 Новогодний бот запущен и готов раздавать праздничное настроение!")

        scheduler_task = asyncio.create_task(scheduler(bot))

        try:
            await dp.start_polling(bot)
        finally:
            scheduler_task.cancel()
            try:
                await scheduler_task
            except asyncio.CancelledError:
                pass
    finally:
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("🎄 Новогодний бот остановлен.")
