import asyncio
import aiohttp
import os
import glob
import json
import subprocess
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont
from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message, BufferedInputFile
from aiogram.enums import ParseMode

BOT_TOKEN = "8212002352:AAG5oDoK_ANXepDiprRhDgOaQHgsbgw6BxA"
API_URL = "https://api.remanga.org/api/v2/shop/decks/?deck_id=10&page=1"
USERS_FILE = "users.json"

FFMPEG_PATH = r"C:\ffmpeg-8.0-essentials_build\bin\ffmpeg.exe"

# === Вспомогательные функции ===

def cleanup_temp_files():
    for file in glob.glob("temp_*.webm") + glob.glob("frame_*.jpg") + glob.glob("temp_*_img.jpg"):
        try:
            os.remove(file)
        except Exception as e:
            print(f"⚠️ Не удалось удалить {file}: {e}")

def load_users():
    if not os.path.exists(USERS_FILE):
        return []
    with open(USERS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_users(users):
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(users, f, ensure_ascii=False, indent=2)

async def download_file(url, path, retries=3):
    for attempt in range(retries):
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    resp.raise_for_status()
                    data = await resp.read()
                    with open(path, "wb") as f:
                        f.write(data)
            return True
        except (aiohttp.ClientPayloadError, aiohttp.ClientConnectionError) as e:
            print(f"⚠️ Ошибка загрузки {url}: {e}, попытка {attempt+1}/{retries}")
            await asyncio.sleep(1)
    return False

def get_video_duration(path):
    try:
        result = subprocess.run(
            [FFMPEG_PATH, "-i", path],
            stderr=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True
        )
        import re
        match = re.search(r"Duration: (\d+):(\d+):(\d+).(\d+)", result.stderr)
        if match:
            h, m, s, ms = map(int, match.groups())
            return h*3600 + m*60 + s + ms/100
    except:
        pass
    return 0

# === Основные функции ===

async def fetch_cards():
    headers = {"User-Agent": "Mozilla/5.0"}
    cards = []
    async with aiohttp.ClientSession(headers=headers) as session:
        async with session.get(API_URL) as resp:
            resp.raise_for_status()
            data = await resp.json()

        results = data.get("results", [])
        for item in results:
            deck = item.get("deck", {})
            deck_id = deck.get("id")
            if not deck_id:
                continue

            async with session.get(f"https://api.remanga.org/api/v2/shop/decks/{deck_id}/") as deck_resp:
                deck_resp.raise_for_status()
                deck_data = await deck_resp.json()

            for c in deck_data.get("cards", []):
                cover = c.get("cover", {})
                video_url = cover.get("high")
                image_url = cover.get("mid") or cover.get("low")
                rank = c.get("rank", "").replace("rank_", "").upper()

                cards.append({
                    "id": c.get("id"),
                    "rank": rank,
                    "title": c.get("title", f"ID {c.get('id')}"),
                    "file": f"https://remanga.org{video_url}" if video_url else None,
                    "image": f"https://remanga.org{image_url}" if image_url else None
                })
    return cards

async def send_cards(bot: Bot, chat_id: int):
    cards = await fetch_cards()
    if not cards:
        await bot.send_message(chat_id, "⚠️ Карт не найдено.")
        return

    images = []

    async with aiohttp.ClientSession() as session:
        for c in cards:
            img_data = None

            # === S-карты: кадр из видео ===
            if c["rank"] == "S" and c.get("file"):
                video_filename = f"temp_{c['id']}.webm"
                img_filename = f"frame_{c['id']}.jpg"

                success = await download_file(c["file"], video_filename)
                if not success:
                    print(f"❌ Не удалось скачать видео {c['title']}")
                    continue

                duration = get_video_duration(video_filename)
                if duration >= 2:
                    start_time = 2
                elif duration >= 1:
                    start_time = 1
                else:
                    start_time = max(duration / 2, 0)

                try:
                    subprocess.run([
                        FFMPEG_PATH, "-ss", str(start_time), "-i", video_filename,
                        "-vframes", "1", "-q:v", "2", img_filename, "-y"
                    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

                    with open(img_filename, "rb") as f:
                        img_data = f.read()
                except subprocess.CalledProcessError as e:
                    print(f"❌ Ошибка ffmpeg для {c['title']}: {e}")

                for f in [video_filename, img_filename]:
                    if os.path.exists(f):
                        try:
                            os.remove(f)
                        except Exception as e:
                            print(f"⚠️ Не удалось удалить {f}: {e}")

            # === Остальные карты: изображение ===
            elif c.get("image"):
                success = await download_file(c["image"], f"temp_{c['id']}_img.jpg")
                if not success:
                    continue
                with open(f"temp_{c['id']}_img.jpg", "rb") as f:
                    img_data = f.read()
                os.remove(f"temp_{c['id']}_img.jpg")

            if not img_data:
                continue

            # Создание изображения с подписью
            try:
                img = Image.open(BytesIO(img_data)).convert("RGB")
                draw = ImageDraw.Draw(img)
                font_size = int(img.width * 0.05)
                try:
                    font = ImageFont.truetype("arial.ttf", font_size)
                except:
                    font = ImageFont.load_default()
                text = f"{c['title']} ({c['rank']})"
                bbox = draw.textbbox((0, 0), text, font=font)
                text_height = bbox[3] - bbox[1]
                draw.rectangle([(0, img.height - text_height - 10), (img.width, img.height)], fill=(0, 0, 0, 180))
                draw.text(((img.width - (bbox[2] - bbox[0])) / 2, img.height - text_height - 5),
                          text, fill=(255, 255, 255), font=font)
                images.append(img)
            except Exception as e:
                print(f"Ошибка обработки изображения {c['title']}: {e}")

    # === Формирование коллажа ===
    if images:
        max_rows = 4
        total = len(images)
        cols = (total + max_rows - 1) // max_rows
        spacing = 10

        min_w = min(img.width for img in images)
        min_h = min(img.height for img in images)
        max_width = 1800
        scale = min(1.0, max_width / (cols * min_w + (cols - 1) * spacing))
        w, h = int(min_w * scale), int(min_h * scale)
        images_resized = [img.resize((w, h)) for img in images]

        rows = (len(images_resized) + cols - 1) // cols
        collage_width = cols * w + (cols - 1) * spacing
        collage_height = rows * h + (rows - 1) * spacing
        collage = Image.new("RGB", (collage_width, collage_height), (30, 30, 30))

        for i, img in enumerate(images_resized):
            x = (i % cols) * (w + spacing)
            y = (i // cols) * (h + spacing)
            collage.paste(img, (x, y))

        buf = BytesIO()
        collage.save(buf, format="JPEG")
        buf.seek(0)
        photo = BufferedInputFile(buf.getvalue(), filename="collage.jpg")
        await bot.send_photo(chat_id, photo=photo, parse_mode=ParseMode.HTML)
        buf.close()

# === Периодическая рассылка ===

async def periodic_check(bot: Bot):
    while True:
        users = load_users()
        if users:
            print(f"🔁 Рассылка карт для {len(users)} пользователей...")
            for uid in users:
                try:
                    await send_cards(bot, uid)
                except Exception as e:
                    print(f"❌ Ошибка при отправке пользователю {uid}: {e}")
        else:
            print("⏸ Нет пользователей для рассылки.")
        await asyncio.sleep(600)  # каждые 10 минут

# === Запуск бота ===

async def main():
    cleanup_temp_files()
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()

    @dp.message(Command("start"))
    async def start_cmd(message: Message):
        users = load_users()
        if message.chat.id not in users:
            users.append(message.chat.id)
            save_users(users)
        await message.answer(
            "✅ Бот запущен!\nВсе карты будут отправляться коллажем каждые 10 минут.\nКоманда /cards — получить сейчас."
        )
        # Запускаем рассылку каждые 10 минут для этого пользователя
        asyncio.create_task(periodic_check(bot))

    @dp.message(Command("cards"))
    async def cards_cmd(message: Message):
        await send_cards(bot, message.chat.id)

    print("🤖 Бот готов к работе.")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
