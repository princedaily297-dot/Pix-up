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
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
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
    "manga": ("Manga", "black and white ink manga panel style, crisp screentone shading, expressive lineart, high contrast"),
    "anime": ("Anime", "vibrant modern anime key visual, dramatic lighting, sharp cel shading, detailed background"),
    "cinematic": ("Cinematic", "cinematic film still, dramatic rim lighting, shallow depth of field, rich color grading, 85mm lens"),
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

SMALL_CAPS_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
)

GOTHIC_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ",
)

FETCHING_FRAMES = [
    "📥  𝔣𝔢𝔱𝔠𝔥𝔦𝔫𝔤 𝔳𝔦𝔡𝔢𝔬  [ ◉ · · · ]",
    "📥  𝔣𝔢𝔱𝔠𝔥𝔦𝔫𝔤 𝔳𝔦𝔡𝔢𝔬  [ · ◉ · · ]",
    "📥  𝔣𝔢𝔱𝔠𝔥𝔦𝔫𝔤 𝔳𝔦𝔡𝔢𝔬  [ · · ◉ · ]",
    "📥  𝔣𝔢𝔱𝔠𝔥𝔦𝔫𝔤 𝔳𝔦𝔡𝔢𝔬  [ · · · ◉ ]",
]

AUDIO_FRAMES = [
    "🎧  𝔢𝔵𝔱𝔯𝔞𝔠𝔱𝔦𝔫𝔤 𝔞𝔲𝔡𝔦𝔬  [ ◉ · · · ]",
    "🎧  𝔢𝔵𝔱𝔯𝔞𝔠𝔱𝔦𝔫𝔤 𝔞𝔲𝔡𝔦𝔬  [ · ◉ · · ]",
    "🎧  𝔢𝔵𝔱𝔯𝔞𝔠𝔱𝔦𝔫𝔤 𝔞𝔲𝔡𝔦𝔬  [ · · ◉ · ]",
    "🎧  𝔢𝔵𝔱𝔯𝔞𝔠𝔱𝔦𝔫𝔤 𝔞𝔲𝔡𝔦𝔬  [ · · · ◉ ]",
]

IMG_FRAMES = [
    "🎨  𝔣𝔬𝔯𝔤𝔦𝔫𝔤 𝔦𝔪𝔞𝔤𝔢...  [ ◉ · · · ]",
    "🎨  𝔣𝔬𝔯𝔤𝔦𝔫𝔤 𝔦𝔪𝔞𝔤𝔢...  [ · ◉ · · ]",
    "🎨  𝔣𝔬𝔯𝔤𝔦𝔫𝔤 𝔦𝔪𝔞𝔤𝔢...  [ · · ◉ · ]",
    "🎨  𝔣𝔬𝔯𝔤𝔦𝔫𝔤 𝔦𝔪𝔞𝔤𝔢...  [ · · · ◉ ]",
]

LOADING_FRAMES = [
    "⚔️  𝔓𝔦𝔵𝔦𝔫𝔤 𝔱𝔥𝔢 𝔳𝔦𝔡𝔢𝔬...  [ ◉ · · · ]",
    "⚔️  𝔓𝔦𝔵𝔦𝔫𝔤 𝔱𝔥𝔢 𝔳𝔦𝔡𝔢𝔬...  [ · ◉ · · ]",
    "⚔️  𝔓𝔦𝔵𝔦𝔫𝔤 𝔱𝔥𝔢 𝔳𝔦𝔡𝔢𝔬...  [ · · ◉ · ]",
    "⚔️  𝔓𝔦𝔵𝔦𝔫𝔤 𝔱𝔥𝔢 𝔳𝔦𝔡𝔢𝔬...  [ · · · ◉ ]",
]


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

    t = threading.Thread(target=_serve, daemon=True)
    t.start()


def build_name_tags(name: str, style_key: str) -> list[str]:
    clean = " ".join(name.strip().split())
    sc = clean.translate(SMALL_CAPS_MAP)
    gt = clean.translate(GOTHIC_MAP)

    pools = {
        "gothic": [
            f"† {gt} †",
            f"『{gt}』✞",
            f"⚔️ {clean} ✞",
            f"𝔖𝔥𝔞𝔡𝔬𝔴 {gt}",
            f"✦ {gt} ✦",
            f"「{clean}」†",
        ],
        "crown": [
            f"👑 {clean}",
            f"♛ {sc} ♛",
            f"『👑』{clean}",
            f" Sovereign {sc}",
            f"♔ {clean} ♔",
            f"✦ 👑 {sc} ✦",
        ],
        "cyber": [
            f"⚡ {sc} // 01",
            f"『{sc}』⚡",
            f"◈ {clean} ◈",
            f"⟦{sc}⟧",
            f"✦ {sc} ✦",
            f"⚡ {clean} ⚡",
        ],
        "minimal": [
            f"{sc}",
            f"• {sc} •",
            f"「{sc}」",
            f"{clean} ✦",
            f"– {sc} –",
            f"『{clean}』",
        ],
    }
    options = pools.get(style_key, pools["gothic"]).copy()
    random.shuffle(options)
    return options[:5]


def build_tag_keyboard(user_id: int, selected_style: str) -> InlineKeyboardMarkup:
    style_row_1 = []
    style_row_2 = []
    for idx, (key, label) in enumerate(TAG_STYLES.items()):
        mark = "✓ " if key == selected_style else ""
        btn = InlineKeyboardButton(f"{mark}{label}", callback_data=f"tagstyle|{key}|{user_id}")
        if idx < 2:
            style_row_1.append(btn)
        else:
            style_row_2.append(btn)

    return InlineKeyboardMarkup(
        [
            style_row_1,
            style_row_2,
            [InlineKeyboardButton("🎲 ℜ𝔢𝔯𝔬𝔩𝔩 𝔗𝔞𝔤𝔰", callback_data=f"tagroll|{user_id}")],
        ]
    )


def format_tag_message(name: str, style_key: str) -> str:
    style_label = TAG_STYLES.get(style_key, "Gothic")
    tags = build_name_tags(name, style_key)
    lines = "\n".join(f"• {t}" for t in tags)
    return (
        f"╔══════════════════════╗\n"
        f"       🏷️  𝔓ℑ𝔛𝔘𝔓 𝔗𝔄𝔊 𝔊𝔈𝔑\n"
        f"╚══════════════════════╝\n\n"
        f"• 𝔑𝔞𝔪𝔢: {name}\n"
        f"• 𝔖𝔱𝔶𝔩𝔢: {style_label}\n\n"
        f"━━━  𝔓ℜ𝔈𝔐ℑ𝔘𝔐 𝔗𝔄𝔊𝔖  ━━━\n"
        f"{lines}\n\n"
        f"𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
    )


async def prompt_tag_options(update: Update, raw_name: str):
    user_id = update.effective_user.id
    clean_name = raw_name.strip()
    if not clean_name:
        await update.message.reply_text("🏷️ 𝔘𝔰𝔞𝔤𝔢: /tag Kira  𝔬𝔯  make tag for Kira")
        return

    pending_tag_names[user_id] = {"name": clean_name, "style": "gothic"}
    await update.message.reply_text(
        format_tag_message(clean_name, "gothic"),
        reply_markup=build_tag_keyboard(user_id, "gothic"),
    )


async def tag_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name_text = " ".join(context.args) if context.args else ""
    await prompt_tag_options(update, name_text)


async def tag_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    parts = query.data.split("|")
    action = parts[0]
    owner_id = int(parts[-1])

    if query.from_user.id != owner_id:
        await query.answer("This menu is not for you.", show_alert=True)
        return

    state = pending_tag_names.get(owner_id)
    if not state:
        await query.edit_message_text("⚠️ 𝔗𝔞𝔤 𝔰𝔢𝔰𝔰𝔦𝔬𝔫 𝔢𝔵𝔭𝔦𝔯𝔢𝔡. 𝔖𝔢𝔫𝔡 /tag <name> 𝔞𝔤𝔞𝔦𝔫.")
        return

    if action == "tagstyle":
        state["style"] = parts[1]

    try:
        await query.edit_message_text(
            format_tag_message(state["name"], state["style"]),
            reply_markup=build_tag_keyboard(owner_id, state["style"]),
        )
    except Exception:
        pass


def main_menu_text(first_name: str) -> str:
    return (
        f"╔══════════════════════╗\n"
        f"       ⚔️  𝔓ℑ𝔛𝔘𝔓 ℭ𝔒ℜ𝔈  ⚔️\n"
        f"╚══════════════════════╝\n\n"
        f"𝔚𝔢𝔩𝔠𝔬𝔪𝔢, {first_name}.\n"
        f"𝔐𝔢𝔡𝔦𝔞 𝔉𝔢𝔱𝔠𝔥𝔢𝔯, 𝔄ℑ ℑ𝔪𝔞𝔤𝔢, 𝔗𝔞𝔤𝔰 & 360–8K 𝔘𝔭𝔰𝔠𝔞𝔩𝔢𝔯\n\n"
        f"━━━  ℭ𝔒𝔐𝔐𝔄𝔑𝔇𝔖  ━━━\n"
        f"▸ /get <link> — 𝔇𝔬𝔴𝔫𝔩𝔬𝔞𝔡 𝔳𝔦𝔡𝔢𝔬 𝔣𝔯𝔬𝔪 𝔩𝔦𝔫𝔨\n"
        f"▸ /audio <link> — 𝔈𝔵𝔱𝔯𝔞𝔠𝔱 𝔐𝔓3 𝔣𝔯𝔬𝔪 𝔩𝔦𝔫𝔨\n"
        f"▸ /enhance — 𝔘𝔭𝔰𝔠𝔞𝔩𝔢 𝔲𝔭𝔩𝔬𝔞𝔡𝔢𝔡 𝔳𝔦𝔡𝔢𝔬 (360–8K)\n"
        f"▸ /img <prompt> — 𝔄ℑ ℑ𝔪𝔞𝔤𝔢 (𝔬𝔯: generate img of ...)\n"
        f"▸ /tag <name> — 𝔓𝔯𝔢𝔪𝔦𝔲𝔪 𝔫𝔞𝔪𝔢 𝔱𝔞𝔤 𝔤𝔢𝔫𝔢𝔯𝔞𝔱𝔬𝔯\n"
        f"▸ /status — 𝔅𝔬𝔱 𝔲𝔭𝔱𝔦𝔪𝔢 & 𝔰𝔱𝔞𝔱𝔲𝔰\n"
        f"▸ /help — 𝔘𝔰𝔞𝔤𝔢 & 𝔰𝔲𝔭𝔭𝔬𝔯𝔱𝔢𝔡 𝔰𝔦𝔱𝔢𝔰\n"
        f"▸ /about — 𝔖𝔶𝔰𝔱𝔢𝔪 𝔦𝔫𝔣𝔬\n\n"
        f"𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
    )


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📥 𝔉𝔢𝔱𝔠𝔥 𝔙𝔦𝔡𝔢𝔬", callback_data="menu|get"),
                InlineKeyboardButton("🎧 𝔈𝔵𝔱𝔯𝔞𝔠𝔱 𝔐𝔓3", callback_data="menu|audio"),
            ],
            [
                InlineKeyboardButton("✨ 𝔈𝔫𝔥𝔞𝔫𝔠𝔢 𝔔𝔲𝔞𝔩𝔦𝔱𝔶", callback_data="menu|enhance"),
                InlineKeyboardButton("🎨 𝔄ℑ ℑ𝔪𝔞𝔤𝔢", callback_data="menu|img"),
            ],
            [
                InlineKeyboardButton("🏷️ 𝔗𝔞𝔤 𝔊𝔢𝔫", callback_data="menu|tag"),
                InlineKeyboardButton("📡 𝔖𝔱𝔞𝔱𝔲𝔰", callback_data="menu|status"),
            ],
            [
                InlineKeyboardButton("📖 ℌ𝔢𝔩𝔭", callback_data="menu|help"),
                InlineKeyboardButton("⚙️ 𝔄𝔟𝔬𝔲𝔱", callback_data="menu|about"),
            ],
        ]
    )


async def post_init(application: Application):
    commands = [
        BotCommand("start", "Open Pixup command dashboard"),
        BotCommand("get", "Fetch video from TikTok, YouTube, Snapchat, etc."),
        BotCommand("audio", "Extract MP3 audio from a video link"),
        BotCommand("enhance", "Upscale uploaded video (360p to 8K)"),
        BotCommand("img", "Generate AI image with style & quality options"),
        BotCommand("tag", "Generate stylish name tags"),
        BotCommand("status", "Check bot uptime and status"),
        BotCommand("help", "Show full command guide"),
        BotCommand("about", "About Pixup & REGENT_TECH"),
    ]
    try:
        await application.bot.set_my_commands(commands)
    except Exception as e:
        logger.warning("Failed to set commands: %s", e)


async def animate_message(msg, frames: list[str], stop_event: asyncio.Event, delay: float = 0.5):
    idx = 0
    while not stop_event.is_set():
        try:
            await msg.edit_text(frames[idx % len(frames)])
        except Exception:
            pass
        idx += 1
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
        except asyncio.TimeoutError:
            continue


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    first_name = update.effective_user.first_name or "User"
    caption = main_menu_text(first_name)
    markup = main_menu_keyboard()

    if START_IMAGE_URL:
        try:
            await update.message.reply_photo(
                photo=START_IMAGE_URL,
                caption=caption,
                reply_markup=markup,
                read_timeout=120,
                write_timeout=120,
            )
            return
        except Exception as e:
            logger.warning("START_IMAGE_URL send failed, falling back to text: %s", e)

    await update.message.reply_text(caption, reply_markup=markup)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "╔══════════════════════╗\n"
        "        📖  𝔓ℑ𝔛𝔘𝔓 ℌ𝔈𝔏𝔓\n"
        "╚══════════════════════╝\n\n"
        "1️⃣ 𝔉𝔢𝔱𝔠𝔥 𝔙𝔦𝔡𝔢𝔬 𝔟𝔶 𝔏𝔦𝔫𝔨\n"
        "Send /get <link> (TikTok, YouTube, Snapchat, IG, X).\n\n"
        "2️⃣ 𝔈𝔵𝔱𝔯𝔞𝔠𝔱 𝔐𝔓3 𝔄𝔲𝔡𝔦𝔬\n"
        "Send /audio <link> to extract MP3 audio.\n\n"
        "3️⃣ 𝔈𝔫𝔥𝔞𝔫𝔠𝔢 & 𝔘𝔭𝔰𝔠𝔞𝔩𝔢 𝔙𝔦𝔡𝔢𝔬\n"
        "Upload any video, then send /enhance or 'enhance video quality' and pick 360p–8K.\n\n"
        "4️⃣ 𝔄ℑ ℑ𝔪𝔞𝔤𝔢 𝔊𝔢𝔫𝔢𝔯𝔞𝔱𝔬𝔯\n"
        "Send /img Tanjiro or type 'generate img of Tanjiro', then choose Manga/Anime/Cinematic/Cyberpunk and quality.\n\n"
        "5️⃣ 𝔓𝔯𝔢𝔪𝔦𝔲𝔪 𝔗𝔞𝔤 𝔊𝔢𝔫𝔢𝔯𝔞𝔱𝔬𝔯\n"
        "Send /tag Kira or type 'make tag for Kira', then pick a style or reroll.\n\n"
        "𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
    )
    await update.message.reply_text(text)


async def about_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "╔══════════════════════╗\n"
        "       ⚙️  𝔄𝔅𝔒𝔘𝔗 𝔓ℑ𝔛𝔘𝔓\n"
        "╚══════════════════════╝\n\n"
        "• 𝔈𝔫𝔤𝔦𝔫𝔢: Python + FFmpeg + yt-dlp + AI Image & Tag Engine\n"
        "• 𝔙𝔦𝔡𝔢𝔬: 360p / 480p / 1080p / 2K / 4K / 8K + MP3\n"
        "• ℑ𝔪𝔞𝔤𝔢: Manga / Anime / Cinematic / Cyberpunk\n"
        "• ℭ𝔯𝔢𝔞𝔱𝔬𝔯: ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
    )
    await update.message.reply_text(text)


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    elapsed = datetime.now(timezone.utc) - BOT_START_TIME
    mins = int(elapsed.total_seconds() // 60)
    hrs, rem_mins = divmod(mins, 60)
    text = (
        "╔══════════════════════╗\n"
        "      📡  𝔓ℑ𝔛𝔘𝔓 𝔖𝔗𝔄𝔗𝔘𝔖\n"
        "╚══════════════════════╝\n\n"
        "• 𝔖𝔱𝔞𝔱𝔢: Online & Polling\n"
        f"• 𝔘𝔭𝔱𝔦𝔪𝔢: {hrs}h {rem_mins}m\n"
        f"• 𝔅𝔞𝔫𝔫𝔢𝔯 ℑ𝔪𝔞𝔤𝔢: {'Configured' if START_IMAGE_URL else 'Text Mode (set START_IMAGE_URL)'}\n"
        f"• ℑ𝔪𝔞𝔤𝔢 𝔄𝔓ℑ 𝔎𝔢𝔶: {'Configured' if POLLINATIONS_API_KEY else 'Public / Fallback'}"
    )
    await update.message.reply_text(text)


def build_img_options_keyboard(user_id: int, selected_style: str, selected_qual: str) -> InlineKeyboardMarkup:
    style_buttons = []
    for key, (label, _) in IMG_STYLES.items():
        mark = "✓ " if key == selected_style else ""
        style_buttons.append(
            InlineKeyboardButton(f"{mark}{label}", callback_data=f"imgstyle|{key}|{user_id}")
        )

    qual_buttons = []
    for key, (label, _, _) in IMG_QUALITIES.items():
        short_label = label.split(" ")[0]
        mark = "✓ " if key == selected_qual else ""
        qual_buttons.append(
            InlineKeyboardButton(f"{mark}{short_label}", callback_data=f"imgqual|{key}|{user_id}")
        )

    return InlineKeyboardMarkup(
        [
            style_buttons[:2],
            style_buttons[2:],
            qual_buttons,
            [InlineKeyboardButton("🚀 𝔊𝔢𝔫𝔢𝔯𝔞𝔱𝔢 𝔑𝔬𝔴", callback_data=f"imgrun|{user_id}")],
        ]
    )


async def prompt_image_options(update: Update, prompt_text: str):
    user_id = update.effective_user.id
    clean_prompt = prompt_text.strip()
    if not clean_prompt:
        await update.message.reply_text("🎨 𝔘𝔰𝔞𝔤𝔢: /img Tanjiro  𝔬𝔯  generate img of Tanjiro")
        return

    pending_img_prompts[user_id] = {
        "prompt": clean_prompt,
        "style": "manga",
        "quality": "hd",
    }
    await update.message.reply_text(
        f"🎨 𝔓𝔯𝔬𝔪𝔭𝔱: {clean_prompt}\n"
        f"• 𝔖𝔱𝔶𝔩𝔢: Manga\n"
        f"• 𝔔𝔲𝔞𝔩𝔦𝔱𝔶: HD (768x768)\n\n"
        f"𝔓𝔦𝔠𝔨 𝔰𝔱𝔶𝔩𝔢 & 𝔮𝔲𝔞𝔩𝔦𝔱𝔶, 𝔱𝔥𝔢𝔫 𝔱𝔞𝔭 𝔊𝔢𝔫𝔢𝔯𝔞𝔱𝔢 𝔑𝔬𝔴:",
        reply_markup=build_img_options_keyboard(user_id, "manga", "hd"),
    )


async def img_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt_text = " ".join(context.args) if context.args else ""
    await prompt_image_options(update, prompt_text)


def generate_image_bytes(prompt: str, style_key: str, quality_key: str) -> bytes:
    _, style_desc = IMG_STYLES.get(style_key, IMG_STYLES["manga"])
    _, width, height = IMG_QUALITIES.get(quality_key, IMG_QUALITIES["hd"])
    full_prompt = f"{prompt}, {style_desc}"
    encoded = quote(full_prompt)

    headers = {}
    if POLLINATIONS_API_KEY:
        headers["Authorization"] = f"Bearer {POLLINATIONS_API_KEY}"

    urls = [
        f"https://gen.pollinations.ai/image/{encoded}?width={width}&height={height}&nologo=true",
        f"https://image.pollinations.ai/prompt/{encoded}?width={width}&height={height}&nologo=true",
    ]

    last_err = None
    for url in urls:
        try:
            resp = requests.get(url, headers=headers, timeout=90)
            if resp.status_code == 200 and resp.content and len(resp.content) > 1024:
                return resp.content
            last_err = f"HTTP {resp.status_code}: {resp.text[:120]}"
        except Exception as e:
            last_err = str(e)

    raise RuntimeError(last_err or "Image generation failed")


async def img_option_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    parts = query.data.split("|")
    action = parts[0]
    owner_id = int(parts[-1])

    if query.from_user.id != owner_id:
        await query.answer("This menu is not for you.", show_alert=True)
        return

    state = pending_img_prompts.get(owner_id)
    if not state:
        await query.edit_message_text("⚠️ 𝔓𝔯𝔬𝔪𝔭𝔱 𝔢𝔵𝔭𝔦𝔯𝔢𝔡. 𝔖𝔢𝔫𝔡 /img <prompt> 𝔞𝔤𝔞𝔦𝔫.")
        return

    if action == "imgstyle":
        state["style"] = parts[1]
    elif action == "imgqual":
        state["quality"] = parts[1]
    elif action == "imgrun":
        style_key = state["style"]
        quality_key = state["quality"]
        prompt_text = state["prompt"]
        style_label, _ = IMG_STYLES[style_key]
        qual_label, _, _ = IMG_QUALITIES[quality_key]

        stop_event = asyncio.Event()
        anim_task = asyncio.create_task(
            animate_message(query.message, IMG_FRAMES, stop_event)
        )
        img_path = os.path.join(WORK_DIR, f"img_{owner_id}_{query.id}.jpg")
        try:
            loop = asyncio.get_running_loop()
            raw_bytes = await loop.run_in_executor(
                None, generate_image_bytes, prompt_text, style_key, quality_key
            )
            with open(img_path, "wb") as f:
                f.write(raw_bytes)

            with open(img_path, "rb") as photo_file:
                await query.message.reply_photo(
                    photo=photo_file,
                    caption=(
                        f"🎨 𝔓ℑ𝔛𝔘𝔓 ℑ𝔐𝔄𝔊𝔈\n"
                        f"• 𝔓𝔯𝔬𝔪𝔭𝔱: {prompt_text}\n"
                        f"• 𝔖𝔱𝔶𝔩𝔢: {style_label}\n"
                        f"• 𝔔𝔲𝔞𝔩𝔦𝔱𝔶: {qual_label}\n\n"
                        f"𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
                    ),
                    read_timeout=180,
                    write_timeout=180,
                )
            stop_event.set()
            await anim_task
            await query.delete_message()
        except Exception as e:
            stop_event.set()
            await anim_task
            logger.error("Image gen error: %s", e)
            await query.edit_message_text(f"❌ ℑ𝔪𝔞𝔤𝔢 𝔣𝔞𝔦𝔩𝔢𝔡: {str(e)[:180]}")
        finally:
            if os.path.exists(img_path):
                os.remove(img_path)
        return

    style_label, _ = IMG_STYLES[state["style"]]
    qual_label, _, _ = IMG_QUALITIES[state["quality"]]
    await query.edit_message_text(
        f"🎨 𝔓𝔯𝔬𝔪𝔭𝔱: {state['prompt']}\n"
        f"• 𝔖𝔱𝔶𝔩𝔢: {style_label}\n"
        f"• 𝔔𝔲𝔞𝔩𝔦𝔱𝔶: {qual_label}\n\n"
        f"𝔓𝔦𝔠𝔨 𝔰𝔱𝔶𝔩𝔢 & 𝔮𝔲𝔞𝔩𝔦𝔱𝔶, 𝔱𝔥𝔢𝔫 𝔱𝔞𝔭 𝔊𝔢𝔫𝔢𝔯𝔞𝔱𝔢 𝔑𝔬𝔴:",
        reply_markup=build
