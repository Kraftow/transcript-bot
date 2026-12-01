"""
Телеграм-бот: принимает bot_state.json и собирает из него переписку.
Работает через webhook на Render (Web Service).
"""
import io
import json
import logging
import os
import re
from collections import defaultdict

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.environ["BOT_TOKEN"]
MAX_FILE_SIZE = 20 * 1024 * 1024  # лимит Telegram на скачивание ботом

KIND_LABELS = {
    "photo": "[фото]",
    "sticker": "[стикер]",
    "video": "[видео]",
    "voice": "[голосовое]",
    "video_note": "[кружок]",
    "document": "[файл]",
    "animation": "[гифка]",
    "audio": "[аудио]",
}


def parse_state(raw: bytes) -> dict:
    """Возвращает {chat_id: [(msg_id, name, text, kind), ...]}"""
    data = json.loads(raw.decode("utf-8"))
    chats = defaultdict(list)
    seen = set()
    for item in data.get("msg_cache", []):
        # формат: [business_connection_id, chat_id, msg_id, {name,text,kind,file_id}]
        if not isinstance(item, list) or len(item) < 4:
            continue
        _, chat_id, msg_id, payload = item[:4]
        key = (chat_id, msg_id)
        if key in seen:
            continue
        seen.add(key)
        chats[chat_id].append(
            (
                msg_id,
                payload.get("name") or "?",
                payload.get("text") or "",
                payload.get("kind"),
            )
        )
    for msgs in chats.values():
        msgs.sort(key=lambda m: m[0])  # порядок по message_id
    return chats


def get_participants(msgs: list) -> list:
    """Уникальные имена участников в порядке первого появления."""
    names = []
    for _, name, _, _ in msgs:
        if name not in names:
            names.append(name)
    return names


def title_line(names: list) -> str:
    if len(names) == 2:
        return f"Переписка: {names[0]} и {names[1]}"
    if len(names) == 1:
        return f"Переписка: {names[0]} (второй участник в файле не найден)"
    return "Переписка: " + ", ".join(names)


def format_chat(chat_id: int, msgs: list) -> str:
    names = get_participants(msgs)
    # первая строка — кто эти люди, дальше полная переписка
    lines = [title_line(names), f"Чат {chat_id} — сообщений: {len(msgs)}", "=" * 40, ""]
    for msg_id, name, text, kind in msgs:
        label = KIND_LABELS.get(kind, f"[{kind}]") if kind else ""
        body = " ".join(x for x in (label, text) if x)
        lines.append(f"{name}: {body or '[пусто]'}")
    return "\n".join(lines)


def safe_filename(names: list, chat_id: int) -> str:
    base = "_".join(names[:2]) or "chat"
    base = re.sub(r"[^\w\-]+", "_", base, flags=re.UNICODE).strip("_")
    return f"переписка_{base}_{chat_id}.txt"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Привет! Кинь мне файл bot_state.json — я соберу из него переписку "
        "и пришлю документ с полной перепиской двух людей (в первой строке — кто они)."
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    doc = update.message.document
    if doc.file_size and doc.file_size > MAX_FILE_SIZE:
        await update.message.reply_text("Файл слишком большой (лимит 20 МБ).")
        return

    tg_file = await doc.get_file()
    raw = bytes(await tg_file.download_as_bytearray())

    try:
        chats = parse_state(raw)
    except Exception as e:
        await update.message.reply_text(f"Не смог прочитать файл: {e}")
        return

    if not chats:
        await update.message.reply_text("В файле нет сообщений (msg_cache пуст).")
        return

    await update.message.reply_text(f"Нашёл чатов: {len(chats)}. Собираю…")

    for chat_id, msgs in chats.items():
        names = get_participants(msgs)
        text = format_chat(chat_id, msgs)
        buf = io.BytesIO(text.encode("utf-8"))
        buf.name = safe_filename(names, chat_id)
        await update.message.reply_document(
            buf, caption=f"{' и '.join(names[:2])}: {len(msgs)} сообщ."
        )


def main():
    port = int(os.environ.get("PORT", "10000"))
    base_url = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEBHOOK_URL")
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))

    if base_url:
        # Render: webhook. Путь = токен, чтобы чужие не могли слать апдейты
        app.run_webhook(
            listen="0.0.0.0",
            port=port,
            url_path=BOT_TOKEN,
            webhook_url=f"{base_url.rstrip('/')}/{BOT_TOKEN}",
            drop_pending_updates=True,
        )
    else:
        # локальный запуск без URL
        app.run_polling()


if __name__ == "__main__":
    main()
