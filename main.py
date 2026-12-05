import os
import asyncio
import time
import logging
import threading
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

from pathlib import Path
from dotenv import load_dotenv
from flask import Flask

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    ReplyKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardRemove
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

BOT_TOKEN = ("9225659328:AAEPlAJrWt6xanaW76rzKCYsqcD0j2Zi3BA")
DEEPL_API_KEY = ("87d770ae-1734-4fb1-a9b9-fd20cb85faa2:fx")

if not BOT_TOKEN:
    raise ValueError("Не найден BOT_TOKEN в .env")

if not DEEPL_API_KEY:
    raise ValueError("Не найден DEEPL_API_KEY в .env")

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

# Сопоставление текста кнопки -> код языка
BUTTON_TO_LANG = {name: code for code, (name, _) in LANGUAGES.items()}


def language_keyboard() -> ReplyKeyboardMarkup:
    buttons = []
    items = list(LANGUAGES.items())
    for i in range(0, len(items), 2):
        row = []
        for code, (name, _) in items[i:i+2]:
            row.append(KeyboardButton(text=name))
        buttons.append(row)
    return ReplyKeyboardMarkup(
        keyboard=buttons,
        resize_keyboard=True,
        one_time_keyboard=False,
        input_field_placeholder="Выбери язык или отправь текст"
    )


# ---------- DeepL ----------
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
        "🌍 Выбери язык кнопкой ниже или отправь текст — переведу на русский.\n\n"
        "⚙️ Язык можно сменить в любой момент, нажав на кнопку.",
        reply_markup=language_keyboard()   # <-- вот эта строка обязательна
    )

@dp.message(Command("lang"))
async def choose_language(message: Message):
    await message.answer(
        "🌍 Выбери язык перевода кнопкой ниже:",
        reply_markup=language_keyboard()
    )


@dp.message(Command("hide"))
async def hide_keyboard(message: Message):
    await message.answer(
        "Клавиатура скрыта. Чтобы вернуть — отправь /lang.",
        reply_markup=ReplyKeyboardRemove()
    )


@dp.message(F.text.in_(BUTTON_TO_LANG.keys()))
async def set_language_by_button(message: Message):
    language = BUTTON_TO_LANG[message.text]
    user_language[message.from_user.id] = language

    await message.answer(
        f"✅ Язык перевода установлен: {LANGUAGES[language][0]}",
        reply_markup=language_keyboard()
    )


@dp.message(F.text.startswith("/"))
async def unknown_command(message: Message):
    await message.answer(
        "❓ Неизвестная команда.\n"
        "Используй /start, /lang или /hide."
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
            msg = "📊 Закончилась квота DeepL."
        elif "authorization" in low or "403" in low or "401" in low:
            msg = "🔑 Ошибка авторизации DeepL. Проверь DEEPL_API_KEY."
        else:
            msg = "❌ Не удалось перевести текст. Попробуй позже."

        try:
            await status.edit_text(msg)
        except Exception:
            pass


@dp.message()
async def non_text_message(message: Message):
    await message.answer("Пока я умею переводить только текст 🙂")


async def main():
    log.info("Бот запущен! Движок: DeepL")

    threading.Thread(target=run_web, daemon=True).start()

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

















