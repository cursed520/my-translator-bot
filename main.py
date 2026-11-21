import os
import asyncio
import time
import logging
import threading

from pathlib import Path
from dotenv import load_dotenv
from flask import Flask

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)
import requests

# ---------- Логирование ----------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

# ---------- .env ----------
ENV_PATH = Path(__file__).parent / ".env"
load_dotenv(dotenv_path=ENV_PATH)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DEEPL_API_KEY = os.getenv("DEEPL_API_KEY", "").strip()

if not BOT_TOKEN:
    raise ValueError("Не найден BOT_TOKEN в .env или переменных окружения")

if not DEEPL_API_KEY:
    raise ValueError("Не найден DEEPL_API_KEY в .env или переменных окружения")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# ---------- Flask для Render ----------
web = Flask(__name__)

@web.route("/")
@web.route("/health")
def health():
    return "Bot is running", 200


def run_web():
    port = int(os.environ.get("PORT", 10000))
    web.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)


# ---------- Языки ----------
LANGUAGES = {
    "ru":    ("🇷🇺 Русский",     "RU"),
    "en":    ("🇬🇧 Английский",  "EN"),
    "de":    ("🇩🇪 Немецкий",    "DE"),
    "fr":    ("🇫🇷 Французский", "FR"),
    "es":    ("🇪🇸 Испанский",   "ES"),
    "it":    ("🇮🇹 Итальянский", "IT"),
    "uk":    ("🇺🇦 Украинский",  "UK"),
    "zh-CN": ("🇨🇳 Китайский",   "ZH"),
    "ja":    ("🇯🇵 Японский",    "JA"),
    "tr":    ("🇹🇷 Турецкий",    "TR"),
}

MAX_TEXT_LENGTH = 4000
MIN_INTERVAL = 1.0

user_language = {}
_last_request = {}


def _build_language_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text=name, callback_data=f"lang:{code}")]
        for code, (name, _) in LANGUAGES.items()
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)


LANGUAGE_KEYBOARD = _build_language_keyboard()


# ---------- Перевод через DeepL API ----------
def _translate_sync(text: str, target_language: str) -> str:
    _, deepl_code = LANGUAGES[target_language]
    url = "https://api-free.deepl.com/v2/translate"
    headers = {"Authorization": f"DeepL-Auth-Key {DEEPL_API_KEY}"}
    data = {"text": [text], "target_lang": deepl_code.upper()}

    r = requests.post(url, headers=headers, data=data, timeout=15)
    r.raise_for_status()
    return r.json()["translations"][0]["text"]


# ---------- Хендлеры ----------
@dp.message(CommandStart())
async def start(message: Message):
    user_language[message.from_user.id] = "ru"

    await message.answer(
        "👋 Привет! Я бот-переводчик.\n\n"
        "🌍 Перевожу текст через DeepL.\n\n"
        "По умолчанию перевожу на русский.\n\n"
        "Отправь мне текст, и я его переведу!\n\n"
        "⚙️ Команда /lang — выбрать язык перевода."
    )


@dp.message(Command("lang"))
async def choose_language(message: Message):
    await message.answer(
        "🌍 Выбери язык, на который переводить:",
        reply_markup=LANGUAGE_KEYBOARD
    )


@dp.callback_query(F.data.startswith("lang:"))
async def set_language(callback: CallbackQuery):
    language = callback.data.split(":", 1)[1]

    if language not in LANGUAGES:
        await callback.answer("Неизвестный язык", show_alert=True)
        return

    user_language[callback.from_user.id] = language

    try:
        await callback.message.edit_text(
            f"✅ Язык перевода установлен: {LANGUAGES[language][0]}"
        )
    except Exception:
        pass

    await callback.answer("Язык изменён!")


@dp.message(F.text.startswith("/"))
async def unknown_command(message: Message):
    await message.answer(
        "❓ Неизвестная команда.\n"
        "Используй /start или /lang."
    )


@dp.message(F.text)
async def translate_message(message: Message):
    user_id = message.from_user.id
    target_language = user_language.get(user_id, "ru")
    text = message.text.strip()

    if not text:
        await message.answer("Отправь текст для перевода.")
        return

    if len(text) > MAX_TEXT_LENGTH:
        await message.answer(
            f"❌ Текст слишком длинный.\n"
            f"Максимум: {MAX_TEXT_LENGTH} символов.\n"
            f"У тебя: {len(text)}."
        )
        return

    now = time.monotonic()
    last = _last_request.get(user_id, 0.0)
    if now - last < MIN_INTERVAL:
        wait = MIN_INTERVAL - (now - last)
        await message.answer(f"⏳ Слишком часто. Подожди {wait:.1f} сек.")
        return
    _last_request[user_id] = now

    status = await message.answer("🔄 Перевожу...")

    try:
        translated = await asyncio.to_thread(
            _translate_sync, text, target_language
        )

        await status.edit_text(
            f"🌍 Перевод:\n\n{translated}\n\n"
            f"📝 Язык: {LANGUAGES[target_language][0]}"
        )
        log.info("Перевод выполнен через DeepL")

    except Exception as error:
        error_text = str(error)
        log.error(f"Ошибка перевода DeepL: {error_text}")

        low = error_text.lower()
        if "quota" in low or "limit" in low:
            msg = (
                "📊 Закончилась квота DeepL.\n"
                "Проверь расход в личном кабинете DeepL."
            )
        elif "authorization" in low or "403" in low or "401" in low:
            msg = (
                "🔑 Ошибка авторизации DeepL.\n"
                "Проверь DEEPL_API_KEY."
            )
        else:
            msg = (
                "❌ Не удалось перевести текст.\n"
                "Попробуй ещё раз немного позже."
            )

        try:
            await status.edit_text(msg)
        except Exception:
            pass


@dp.message()
async def non_text_message(message: Message):
    await message.answer("Пока я умею переводить только текст 🙂")


# ---------- Запуск ----------
async def main():
    log.info("Бот запущен! Движок: DeepL")

    # Flask в отдельном потоке, чтобы Render видел открытый порт
    threading.Thread(target=run_web, daemon=True).start()

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
























