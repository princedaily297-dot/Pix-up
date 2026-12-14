import asyncio
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import os
import random
import re
import subprocess
import threading
from urllib.parse import quote
import requests
from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
import yt_dlp

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN environment variable is not set.")

PORT = int(os.getenv("PORT", "10000"))
START_IMAGE_URL = os.getenv("START_IMAGE_URL", "").strip()
POLLINATIONS_API_KEY = os.getenv("POLLINATIONS_API_KEY", "").strip()

WORK_DIR = "./bot_media"
os.makedirs(WORK_DIR, exist_ok=True)

URL_REGEX = re.compile(r"https?://[^\s]+")
GEN_IMG_REGEX = re.compile(r"^\s*generate\s+(?:img|image)\s+(?:of\s+)?(.+)$", re.IGNORECASE)
TAG_TEXT_REGEX = re.compile(r"^\s*(?:make|create|generate)?\s*tag\s+(?:for\s+)?(.+)$", re.IGNORECASE)

user_videos: dict[int, str] = {}
pending_img_prompts: dict[int, dict[str, str]] = {}
pending_tag_names: dict[int, dict[str, str]] = {}
BOT_START_TIME = datetime.now(timezone.utc)

RESOLUTIONS = {
    "360": ("360p", 360),
    "480": ("480p", 480),
    "1080": ("1080p", 1080),
    "2k": ("2K (1440p)", 1440),
    "4k": ("4K (2160p)", 2160),
    "8k": ("8K (4320p)", 4320),
}

IMG_STYLES = {
    "manga": ("Manga", "black and white ink manga panel style, crisp screentone shading, expressive lineart"),
    "anime": ("Anime", "vibrant modern anime key visual, dramatic lighting, sharp cel shading"),
    "cinematic": ("Cinematic", "cinematic film still, dramatic rim lighting, shallow depth of field, rich color grading"),
    "cyberpunk": ("Cyberpunk", "neon cyberpunk aesthetic, moody night glow, futuristic details, rain reflections"),
}

IMG_QUALITIES = {
    "std": ("Standard (512x512)", 512, 512),
    "hd": ("HD (768x768)", 768, 768),
    "ultra": ("Ultra (1024x1024)", 1024, 1024),
}

TAG_STYLES = {
    "gothic": "Gothic",
    "crown": "Crown",
    "cyber": "Cyber",
    "minimal": "Minimal",
}

SMALL_CAPS = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
)
GOTHIC_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ",
)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Pixup bot is alive")

    def log_message(self, format, *args):
        return


def start_background_port_server(port: int):
    def _serve():
        try:
            server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
            logger.info("Bound background HTTP port %s", port)
            server.serve_forever()
        except Exception as e:
            logger.warning("Background port %s binding note: %s", port, e)

    threading.Thread(target=_serve, daemon=True).start()


async def animate_msg(msg, label: str, stop_event: asyncio.Event):
    dots = ["[ ◉ · · · ]", "[ · ◉ · · ]", "[ · · ◉ · ]", "[ · · · ◉ ]"]
    i = 0
    while not stop_event.is_set():
        try:
            await msg.edit_text(f"{label}  {dots[i % len(dots)]}")
        except Exception:
            pass
        i += 1
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=0.5)
        except asyncio.TimeoutError:
            continue


def main_menu_text(first_name: str) -> str:
    return (
        "╔══════════════════════╗\n"
        "       ⚔️  𝔓ℑ𝔛𝔘𝔓 ℭ𝔒ℜ𝔈  ⚔️\n"
        "╚══════════════════════╝\n\n"
        f"𝔚𝔢𝔩𝔠𝔬𝔪𝔢, {first_name}.\n"
        "𝔐𝔢𝔡𝔦𝔞 𝔉𝔢𝔱𝔠𝔥𝔢𝔯, 𝔄ℑ ℑ𝔪𝔞𝔤𝔢, 𝔗𝔞𝔤𝔰 & 360–8K 𝔘𝔭𝔰𝔠𝔞𝔩𝔢𝔯\n\n"
        "▸ /get <link> — 𝔇𝔬𝔴𝔫𝔩𝔬𝔞𝔡 𝔳𝔦𝔡𝔢𝔬\n"
        "▸ /audio <link> — 𝔈𝔵𝔱𝔯𝔞𝔠𝔱 𝔐𝔓3\n"
        "▸ /enhance — 𝔘𝔭𝔰𝔠𝔞𝔩𝔢 𝔲𝔭𝔩𝔬𝔞𝔡𝔢𝔡 𝔳𝔦𝔡𝔢𝔬\n"
        "▸ /img <prompt> — 𝔄ℑ ℑ𝔪𝔞𝔤𝔢 (𝔬𝔯: generate img of ...)\n"
        "▸ /tag <name> — 𝔓𝔯𝔢𝔪𝔦𝔲𝔪 𝔫𝔞𝔪𝔢 𝔱𝔞𝔤𝔰\n"
        "▸ /status — 𝔅𝔬𝔱 𝔲𝔭𝔱𝔦𝔪𝔢 & 𝔰𝔱𝔞𝔱𝔲𝔰\n"
        "▸ /help & /about — 𝔊𝔲𝔦𝔡𝔢 & 𝔦𝔫𝔣𝔬\n\n"
        "𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
    )


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📥 𝔉𝔢𝔱𝔠𝔥", callback_data="menu|get"),
            InlineKeyboardButton("🎧 𝔐𝔓3", callback_data="menu|audio"),
            InlineKeyboardButton("✨ 𝔈𝔫𝔥𝔞𝔫𝔠𝔢", callback_data="menu|enhance"),
        ],
        [
            InlineKeyboardButton("🎨 𝔄ℑ ℑ𝔪𝔞𝔤𝔢", callback_data="menu|img"),
            InlineKeyboardButton("🏷️ 𝔗𝔞𝔤 𝔊𝔢𝔫", callback_data="menu|tag"),
            InlineKeyboardButton("📡 𝔖𝔱𝔞𝔱𝔲𝔰", callback_data="menu|status"),
        ],
        [
            InlineKeyboardButton("📖 ℌ𝔢𝔩𝔭", callback_data="menu|help"),
            InlineKeyboardButton("⚙️ 𝔄𝔟𝔬𝔲𝔱", callback_data="menu|about"),
        ],
    ])


async def post_init(application: Application):
    commands = [
        BotCommand("start", "Open Pixup dashboard"),
        BotCommand("get", "Fetch video from link"),
        BotCommand("audio", "Extract MP3 from link"),
        BotCommand("enhance", "Upscale uploaded video"),
        BotCommand("img", "Generate AI image"),
        BotCommand("tag", "Generate stylish name tags"),
        BotCommand("status", "Check bot uptime & status"),
        BotCommand("help", "Show help guide"),
        BotCommand("about", "About Pixup"),
    ]
    try:
        await application.bot.set_my_commands(commands)
    except Exception as e:
        logger.warning("Command sync warning: %s", e)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    first_name = update.effective_user.first_name or "User"
    text = main_menu_text(first_name)
    kb = main_menu_keyboard()
    if START_IMAGE_URL:
        try:
            await update.message.reply_photo(
                photo=START_IMAGE_URL,
                caption=text,
                reply_markup=kb,
                read_timeout=120,
                write_timeout=120,
            )
            return
        except Exception as e:
            logger.warning("START_IMAGE_URL fallback: %s", e)
    await update.message.reply_text(text, reply_markup=kb)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 𝔓ℑ𝔛𝔘𝔓 ℌ𝔈𝔏𝔓\n\n"
        "• /get <link> — 𝔇𝔬𝔴𝔫𝔩𝔬𝔞𝔡 𝔳𝔦𝔡𝔢𝔬\n"
        "• /audio <link> — 𝔈𝔵𝔱𝔯𝔞𝔠𝔱 𝔐𝔓3\n"
        "• 𝔘𝔭𝔩𝔬𝔞𝔡 𝔳𝔦𝔡𝔢𝔬 + /enhance — 𝔘𝔭𝔰𝔠𝔞𝔩𝔢 360p–8K\n"
        "• /img Tanjiro  𝔬𝔯  generate img of Tanjiro\n"
        "• /tag Kira  𝔬𝔯  make tag for Kira\n\n"
        "𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
    )


async def about_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "⚙️ 𝔄𝔅𝔒𝔘𝔗 𝔓ℑ𝔛𝔘𝔓\n"
        "• 𝔈𝔫𝔤𝔦𝔫𝔢: Python + FFmpeg + yt-dlp + AI Image & Tag Gen\n"
        "• ℭ𝔯𝔢𝔞𝔱𝔬𝔯: ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    elapsed = datetime.now(timezone.utc) - BOT_START_TIME
    hrs, rem = divmod(int(elapsed.total_seconds() // 60), 60)
    await update.message.reply_text(
        "📡 𝔓ℑ𝔛𝔘𝔓 𝔖𝔗𝔄𝔗𝔘𝔖\n"
        "• 𝔖𝔱𝔞𝔱𝔢: Online & Polling\n"
        f"• 𝔘𝔭𝔱𝔦𝔪𝔢: {hrs}h {rem}m\n"
        f"• 𝔅𝔞𝔫𝔫𝔢𝔯: {'Set' if START_IMAGE_URL else 'Unset'}\n"
        f"• 𝔄ℑ 𝔎𝔢𝔶: {'Set' if POLLINATIONS_API_KEY else 'Public'}"
    )


def build_name_tags(name: str, style_key: str) -> list[str]:
    clean = " ".join(name.strip().split())
    sc = clean.translate(SMALL_CAPS)
    gt = clean.translate(GOTHIC_MAP)
    pools = {
        "gothic": [f"† {gt} †", f"『{gt}』✞", f"⚔️ {clean} ✞", f"𝔖𝔥𝔞𝔡𝔬𝔴 {gt}", f"✦ {gt} ✦"],
        "crown": [f"👑 {clean}", f"♛ {sc} ♛", f"『👑』{clean}", f"♔ {clean} ♔", f"✦ 👑 {sc} ✦"],
        "cyber": [f"⚡ {sc} // 01", f"『{sc}』⚡", f"◈ {clean} ◈", f"⟦{sc}⟧", f"⚡ {clean} ⚡"],
        "minimal": [f"{sc}", f"• {sc} •", f"「{sc}」", f"{clean} ✦", f"『{clean}』"],
    }
    items = pools.get(style_key, pools["gothic"]).copy()
    random.shuffle(items)
    return items


def build_tag_keyboard(user_id: int, style_key: str) -> InlineKeyboardMarkup:
    r1 = [
        InlineKeyboardButton(f"{'✓ ' if k == style_key else ''}{lbl}", callback_data=f"tagstyle|{k}|{user_id}")
        for k, lbl in list(TAG_STYLES.items())[:2]
    ]
    r2 = [
        InlineKeyboardButton(f"{'✓ ' if k == style_key else ''}{lbl}", callback_data=f"tagstyle|{k}|{user_id}")
        for k, lbl in list(TAG_STYLES.items())[2:]
    ]
    return InlineKeyboardMarkup([r1, r2, [InlineKeyboardButton("🎲 ℜ𝔢𝔯𝔬𝔩𝔩", callback_data=f"tagroll|{user_id}")]])


def render_tag_card(name: str, style_key: str) -> str:
    tags = "\n".join(f"• {t}" for t in build_name_tags(name, style_key))
    return (
        f"🏷️ 𝔓ℑ𝔛𝔘𝔓 𝔗𝔄𝔊 𝔊𝔈𝔑 ({TAG_STYLES.get(style_key, 'Gothic')})\n"
        f"• 𝔑𝔞𝔪𝔢: {name}\n\n"
        f"{tags}\n\n"
        "𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
    )


async def prompt_tag_options(update: Update, raw_name: str):
    uid = update.effective_user.id
    clean = raw_name.strip()
    if not clean:
        await update.message.reply_text("🏷️ 𝔘𝔰𝔞𝔤𝔢: /tag Kira  𝔬𝔯  make tag for Kira")
        return
    pending_tag_names[uid] = {"name": clean, "style": "gothic"}
    await update.message.reply_text(render_tag_card(clean, "gothic"), reply_markup=build_tag_keyboard(uid, "gothic"))


async def tag_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await prompt_tag_options(update, " ".join(context.args) if context.args else "")


async def tag_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split("|")
    owner_id = int(parts[-1])
    if query.from_user.id != owner_id:
        await query.answer("Not your menu.", show_alert=True)
        return
    state = pending_tag_names.get(owner_id)
    if not state:
        await query.edit_message_text("⚠️ 𝔗𝔞𝔤 𝔰𝔢𝔰𝔰𝔦𝔬𝔫 𝔢𝔵𝔭𝔦𝔯𝔢𝔡. 𝔖𝔢𝔫𝔡 /tag <name>.")
        return
    if parts[0] == "tagstyle":
        state["style"] = parts[1]
    try:
        await query.edit_message_text(render_tag_card(state["name"], state["style"]), reply_markup=build_tag_keyboard(owner_id, state["style"]))
    except Exception:
        pass


def build_img_keyboard(user_id: int, style_key: str, qual_key: str) -> InlineKeyboardMarkup:
    s_row1 = [
        InlineKeyboardButton(f"{'✓ ' if k == style_key else ''}{v[0]}", callback_data=f"imgstyle|{k}|{user_id}")
        for k, v in list(IMG_STYLES.items())[:2]
    ]
    s_row2 = [
        InlineKeyboardButton(f"{'✓ ' if k == style_key else ''}{v[0]}", callback_data=f"imgstyle|{k}|{user_id}")
        for k, v in list(IMG_STYLES.items())[2:]
    ]
    q_row = [
        InlineKeyboardButton(f"{'✓ ' if k == qual_key else ''}{v[0].split()[0]}", callback_data=f"imgqual|{k}|{user_id}")
        for k, v in IMG_QUALITIES.items()
    ]
    return InlineKeyboardMarkup([s_row1, s_row2, q_row, [InlineKeyboardButton("🚀 𝔊𝔢𝔫𝔢𝔯𝔞𝔱𝔢", callback_data=f"imgrun|{user_id}")]])


async def prompt_image_options(update: Update, prompt_text: str):
    uid = update.effective_user.id
    clean = prompt_text.strip()
    if not clean:
        await update.message.reply_text("🎨 𝔘𝔰𝔞𝔤𝔢: /img Tanjiro  𝔬𝔯  generate img of Tanjiro")
        return
    pending_img_prompts[uid] = {"prompt": clean, "style": "manga", "quality": "hd"}
    await update.message.reply_text(
        f"🎨 𝔓𝔯𝔬𝔪𝔭𝔱: {clean}\n• 𝔖𝔱𝔶𝔩𝔢: Manga\n• 𝔔𝔲𝔞𝔩𝔦𝔱𝔶: HD",
        reply_markup=build_img_keyboard(uid, "manga", "hd"),
    )


async def img_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await prompt_image_options(update, " ".join(context.args) if context.args else "")


def generate_image_bytes(prompt: str, style_key: str, quality_key: str) -> bytes:
    _, style_desc = IMG_STYLES.get(style_key, IMG_STYLES["manga"])
    _, width, height = IMG_QUALITIES.get(quality_key, IMG_QUALITIES["hd"])
    encoded = quote(f"{prompt}, {style_desc}")
    headers = {"Authorization": f"Bearer {POLLINATIONS_API_KEY}"} if POLLINATIONS_API_KEY else {}
    urls = [
        f"https://gen.pollinations.ai/image/{encoded}?width={width}&height={height}&nologo=true",
        f"https://image.pollinations.ai/prompt/{encoded}?width={width}&height={height}&nologo=true",
    ]
    last_err = "Image generation failed"
    for url in urls:
        try:
            r = requests.get(url, headers=headers, timeout=90)
            if r.status_code == 200 and r.content and len(r.content) > 1024:
                return r.content
            last_err = f"HTTP {r.status_code}"
        except Exception as e:
            last_err = str(e)
    raise RuntimeError(last_err)


async def img_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split("|")
    owner_id = int(parts[-1])
    if query.from_user.id != owner_id:
        await query.answer("Not your menu.", show_alert=True)
        return
    state = pending_img_prompts.get(owner_id)
    if not state:
        await query.edit_message_text("⚠️ 𝔓𝔯𝔬𝔪𝔭𝔱 𝔢𝔵𝔭𝔦𝔯𝔢𝔡. 𝔖𝔢𝔫𝔡 /img <prompt>.")
        return
    if parts[0] == "imgstyle":
        state["style"] = parts[1]
    elif parts[0] == "imgqual":
        state["quality"] = parts[1]
    elif parts[0] == "imgrun":
        stop_event = asyncio.Event()
        task = asyncio.create_task(animate_msg(query.message, "🎨 𝔣𝔬𝔯𝔤𝔦𝔫𝔤 𝔦𝔪𝔞𝔤𝔢...", stop_event))
        img_path = os.path.join(WORK_DIR, f"img_{owner_id}_{query.id}.jpg")
        try:
            loop = asyncio.get_running_loop()
            data = await loop.run_in_executor(None, generate_image_bytes, state["prompt"], state["style"], state["quality"])
            with open(img_path, "wb") as f:
                f.write(data)
            with open(img_path, "rb") as pf:
                await query.message.reply_photo(
                    photo=pf,
                    caption=(
                        f"🎨 {state['prompt']}\n"
                        f"• {IMG_STYLES[state['style']][0]} | {IMG_QUALITIES[state['quality']][0]}\n"
                        "𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
                    ),
                    read_timeout=180,
                    write_timeout=180,
                )
            stop_event.set()
            await task
            await query.delete_message()
        except Exception as e:
            stop_event.set()
            await task
            await query.edit_message_text(f"❌ ℑ𝔪𝔞𝔤𝔢 𝔣𝔞𝔦𝔩𝔢𝔡: {str(e)[:180]}")
        finally:
            if os.path.exists(img_path):
                os.remove(img_path)
        return

    await query.edit_message_text(
        f"🎨 𝔓𝔯𝔬𝔪𝔭𝔱: {state['prompt']}\n"
        f"• 𝔖𝔱𝔶𝔩𝔢: {IMG_STYLES[state['style']][0]}\n"
        f"• 𝔔𝔲𝔞𝔩𝔦𝔱𝔶: {IMG_QUALITIES[state['quality']][0]}",
        reply_markup=build_img_keyboard(owner_id, state["style"], state["quality"]),
    )


def fetch_media(url: str, uid: str, audio_only: bool = False) -> str:
    tmpl = os.path.join(WORK_DIR, f"get_{uid}_%(title).40s.%(ext)s")
    opts = {
        "outtmpl": tmpl,
        "format": "bestaudio/best" if audio_only else "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    if audio_only:
        opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    else:
        opts["merge_output_format"] = "mp4"
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        path = ydl.prepare_filename(info)
        base = os.path.splitext(path)[0]
        if audio_only and os.path.exists(base + ".mp3"):
            return base + ".mp3"
        if not os.path.exists(path):
            for ext in (".mp4", ".mkv", ".webm", ".mp3", ".m4a"):
                if os.path.exists(base + ext):
                    return base + ext
        return path


async def get_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    m = URL_REGEX.search(" ".join(context.args) if context.args else "")
    if not m:
        await update.message.reply_text("⚔️ 𝔘𝔰𝔞𝔤𝔢: /get <video_link>")
        return
    msg = await update.message.reply_text("📥 𝔣𝔢𝔱𝔠𝔥𝔦𝔫𝔤 𝔳𝔦𝔡𝔢𝔬...")
    stop = asyncio.Event()
    task = asyncio.create_task(animate_msg(msg, "📥 𝔣𝔢𝔱𝔠𝔥𝔦𝔫𝔤 𝔳𝔦𝔡𝔢𝔬", stop))
    fp = None
    try:
        fp = await asyncio.get_running_loop().run_in_executor(None, fetch_media, m.group(0), str(update.message.message_id), False)
        with open(fp, "rb") as v:
            await update.message.reply_video(video=v, caption="📥 𝔓𝔦𝔵𝔲𝔭 — ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ", supports_streaming=True, read_timeout=300, write_timeout=300)
        stop.set()
        await task
        await msg.delete()
    except Exception as e:
        stop.set()
        await task
        await msg.edit_text(f"❌ 𝔉𝔞𝔦𝔩𝔢𝔡: {str(e)[:180]}")
    finally:
        if fp and os.path.exists(fp):
            os.remove(fp)


async def audio_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    m = URL_REGEX.search(" ".join(context.args) if context.args else "")
    if not m:
        await update.message.reply_text("🎧 𝔘𝔰𝔞𝔤𝔢: /audio <video_link>")
        return
    msg = await update.message.reply_text("🎧 𝔢𝔵𝔱𝔯𝔞𝔠𝔱𝔦𝔫𝔤 𝔞𝔲𝔡𝔦𝔬...")
    stop = asyncio.Event()
    task = asyncio.create_task(animate_msg(msg, "🎧 𝔢𝔵𝔱𝔯𝔞𝔠𝔱𝔦𝔫𝔤 𝔞𝔲𝔡𝔦𝔬", stop))
    fp = None
    try:
        fp = await asyncio.get_running_loop().run_in_executor(None, fetch_media, m.group(0), str(update.message.message_id), True)
        with open(fp, "rb") as a:
            await update.message.reply_audio(audio=a, caption="🎧 𝔓𝔦𝔵𝔲𝔭 — ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ", read_timeout=300, write_timeout=300)
        stop.set()
        await task
        await msg.delete()
    except Exception as e:
        stop.set()
        await task
        await msg.edit_text(f"❌ 𝔉𝔞𝔦𝔩𝔢𝔡: {str(e)[:180]}")
    finally:
        if fp and os.path.exists(fp):
            os.remove(fp)


def quality_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("360p", callback_data=f"enh|360|{user_id}"),
            InlineKeyboardButton("480p", callback_data=f"enh|480|{user_id}"),
            InlineKeyboardButton("1080p", callback_data=f"enh|1080|{user_id}"),
        ],
        [
            InlineKeyboardButton("2K", callback_data=f"enh|2k|{user_id}"),
            InlineKeyboardButton("4K", callback_data=f"enh|4k|{user_id}"),
            InlineKeyboardButton("8K", callback_data=f"enh|8k|{user_id}"),
        ],
    ])


async def enhance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if update.message.reply_to_message:
        rep = update.message.reply_to_message.video or update.message.reply_to_message.document
        if rep:
            user_videos[uid] = rep.file_id
    if uid not in user_videos:
        await update.message.reply_text("📤 𝔘𝔭𝔩𝔬𝔞𝔡 𝔞 𝔳𝔦𝔡𝔢𝔬 𝔣𝔦𝔯𝔰𝔱, 𝔱𝔥𝔢𝔫 𝔰𝔢𝔫𝔡 /enhance.")
        return
    await update.message.reply_text("⚔️ 𝔖𝔢𝔩𝔢𝔠𝔱 𝔮𝔲𝔞𝔩𝔦𝔱𝔶:", reply_markup=quality_keyboard(uid))


async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    vid = update.message.video or update.message.document
    if not vid:
        return
    user_videos[uid] = vid.file_id
    if "enhance" in (update.message.caption or "").lower():
        await update.message.reply_text("⚔️ 𝔖𝔢𝔩𝔢𝔠𝔱 𝔮𝔲𝔞𝔩𝔦𝔱𝔶:", reply_markup=quality_keyboard(uid))
    else:
        await update.message.reply_text("✅ 𝔙𝔦𝔡𝔢𝔬 𝔩𝔬𝔠𝔨𝔢𝔡. 𝔗𝔞𝔭 /enhance.")


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = (update.message.text or "").strip()
    low = raw.lower()
    if "enhance video quality" in low:
        await enhance_cmd(update, context)
    elif m := GEN_IMG_REGEX.match(raw):
        await prompt_image_options(update, m.group(1))
    elif m := TAG_TEXT_REGEX.match(raw):
        await prompt_tag_options(update, m.group(1))


def enhance_video(input_path: str, output_path: str, target_height: int):
    vf = (
        f"hqdn3d=3:2:2:3,scale=-2:{target_height}:flags=lanczos+accurate_rnd,"
        f"eq=contrast=1.10:brightness=0.01:saturation=1.15,cas=0.75,unsharp=5:5:0.75:3:3:0.35"
    )
    cmd = [
        "ffmpeg", "-y", "-threads", "1", "-i", input_path, "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18" if target_height >= 1080 else "21",
        "-pix_fmt", "yuv420p", "-c:a", "copy", output_path,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    _, act = q.data.split("|", 1)
    uid = q.from_user.id
    hints = {
        "get": "📥 𝔖𝔢𝔫𝔡 /get <video_link>",
        "audio": "🎧 𝔖𝔢𝔫𝔡 /audio <video_link>",
        "img": "🎨 𝔖𝔢𝔫𝔡 /img Tanjiro  𝔬𝔯  generate img of Tanjiro",
        "tag": "🏷️ 𝔖𝔢𝔫𝔡 /tag Kira  𝔬𝔯  make tag for Kira",
        "help": "📖 /get, /audio, /enhance, /img, /tag, /status, /about",
        "about": "⚙️ 𝔓ℑ𝔛𝔘𝔓 — ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ",
    }
    if act == "enhance":
        if uid not in user_videos:
            await q.message.reply_text("📤 𝔘𝔭𝔩𝔬𝔞𝔡 𝔞 𝔳𝔦𝔡𝔢𝔬 𝔣𝔦𝔯𝔰𝔱, 𝔱𝔥𝔢𝔫 𝔱𝔞𝔭 /enhance.")
        else:
            await q.message.reply_text("⚔️ 𝔖𝔢𝔩𝔢𝔠𝔱 𝔮𝔲𝔞𝔩𝔦𝔱𝔶:", reply_markup=quality_keyboard(uid))
    elif act == "status":
        await status_cmd(update, context)
    else:
        await q.message.reply_text(hints.get(act, "⚙️ 𝔓ℑ𝔛𝔘𝔓"))


async def enhance_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    _, res_key, owner_str = q.data.split("|")
    owner_id = int(owner_str)
    if q.from_user.id != owner_id:
        await q.answer("Not your menu.", show_alert=True)
        return
    fid = user_videos.get(owner_id)
    if not fid:
        await q.edit_message_text("⚠️ 𝔖𝔢𝔰𝔰𝔦𝔬𝔫 𝔢𝔵𝔭𝔦𝔯𝔢𝔡. 𝔘𝔭𝔩𝔬𝔞𝔡 𝔱𝔥𝔢 𝔳𝔦𝔡𝔢𝔬 𝔞𝔤𝔞𝔦𝔫.")
        return

    label, target_h = RESOLUTIONS[res_key]
    stop = asyncio.Event()
    task = asyncio.create_task(animate_msg(q.message, "⚔️ 𝔓𝔦𝔵𝔦𝔫𝔤 𝔱𝔥𝔢 𝔳𝔦𝔡𝔢𝔬...", stop))
    in_p = os.path.join(WORK_DIR, f"in_{owner_id}_{q.id}.mp4")
    out_p = os.path.join(WORK_DIR, f"out_{owner_id}_{q.id}_{res_key}.mp4")
    try:
        tgf = await context.bot.get_file(fid)
        await tgf.download_to_drive(in_p)
        await asyncio.get_running_loop().run_in_executor(None, enhance_video, in_p, out_p, target_h)
        cap = (
            f"✨ 𝔈𝔑ℌ𝔄𝔑ℭ𝔈𝔇 ({label})\n"
            f"• 𝔒𝔯𝔦𝔤𝔦𝔫𝔞𝔩: {os.path.getsize(in_p) // 1024} KB → 𝔑𝔢𝔴: {os.path.getsize(out_p) // 1024} KB\n"
            "𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
        )
        with open(out_p, "rb") as f:
            if target_h >= 2160:
                await q.message.reply_document(document=f, filename=f"pixup_{res_key}.mp4", caption=cap, read_timeout=300, write_timeout=300)
            else:
                await q.message.reply_video(video=f, caption=cap, supports_streaming=True, read_timeout=300, write_timeout=300)
        stop.set()
        await task
        await q.delete_message()
    except Exception as e:
        stop.set()
        await task
        await q.edit_message_text(f"❌ 𝔈𝔫𝔥𝔞𝔫𝔠𝔢 𝔣𝔞𝔦𝔩𝔢𝔡: {str(e)[:180]}")
    finally:
        for p in (in_p, out_p):
            if os.path.exists(p):
                os.remove(p)


def main():
    start_background_port_server(PORT)
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    for cmd, fn in [
        ("start", start), ("get", get_cmd), ("audio", audio_cmd),
        ("enhance", enhance_cmd), ("img", img_cmd), ("tag", tag_cmd),
        ("status", status_cmd), ("help", help_cmd), ("about", about_cmd),
    ]:
        app.add_handler(CommandHandler(cmd, fn))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, handle_video))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menu\|"))
    app.add_handler(CallbackQueryHandler(img_callback, pattern=r"^img(style|qual|run)\|"))
    app.add_handler(CallbackQueryHandler(tag_callback, pattern=r"^tag(style|roll)\|"))
    app.add_handler(CallbackQueryHandler(enhance_callback, pattern=r"^enh\|"))
    print("Pixup bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
