import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import os
import re
import subprocess
import threading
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

WORK_DIR = "./bot_media"
os.makedirs(WORK_DIR, exist_ok=True)

URL_REGEX = re.compile(r"https?://[^\s]+")
user_videos = {}

RESOLUTIONS = {
    "360": ("360p", 360),
    "480": ("480p", 480),
    "1080": ("1080p", 1080),
    "2k": ("2K (1440p)", 1440),
    "4k": ("4K (2160p)", 2160),
    "8k": ("8K (4320p)", 4320),
}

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


def main_menu_text(first_name: str) -> str:
    return (
        f"╔══════════════════════╗\n"
        f"       ⚔️  𝔓ℑ𝔛𝔘𝔓 ℭ𝔒ℜ𝔈  ⚔️\n"
        f"╚══════════════════════╝\n\n"
        f"𝔚𝔢𝔩𝔠𝔬𝔪𝔢, {first_name}.\n"
        f"𝔐𝔢𝔡𝔦𝔞 𝔉𝔢𝔱𝔠𝔥𝔢𝔯 & 360–8K 𝔘𝔭𝔰𝔠𝔞𝔩𝔢𝔯\n\n"
        f"━━━  ℭ𝔒𝔐𝔐𝔄𝔑𝔇𝔖  ━━━\n"
        f"▸ /get `<link>` — 𝔇𝔬𝔴𝔫𝔩𝔬𝔞𝔡 𝔳𝔦𝔡𝔢𝔬 𝔣𝔯𝔬𝔪 𝔩𝔦𝔫𝔨\n"
        f"▸ /audio `<link>` — 𝔈𝔵𝔱𝔯𝔞𝔠𝔱 𝔐𝔓3 𝔣𝔯𝔬𝔪 𝔩𝔦𝔫𝔨\n"
        f"▸ /enhance — 𝔘𝔭𝔰𝔠𝔞𝔩𝔢 𝔲𝔭𝔩𝔬𝔞𝔡𝔢𝔡 𝔳𝔦𝔡𝔢𝔬 (360–8K)\n"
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
        BotCommand("help", "Show full command guide"),
        BotCommand("about", "About Pixup & REGENT_TECH"),
    ]
    await application.bot.set_my_commands(commands)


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
    await update.message.reply_text(
        main_menu_text(first_name),
        parse_mode="Markdown",
        reply_markup=main_menu_keyboard(),
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "╔══════════════════════╗\n"
        "        📖  𝔓ℑ𝔛𝔘𝔓 ℌ𝔈𝔏𝔓\n"
        "╚══════════════════════╝\n\n"
        "1️⃣ *𝔉𝔢𝔱𝔠𝔥 𝔙𝔦𝔡𝔢𝔬 𝔟𝔶 𝔏𝔦𝔫𝔨*\n"
        "Send `/get https://...` (TikTok, YouTube, Snapchat, IG, X).\n\n"
        "2️⃣ *𝔈𝔵𝔱𝔯𝔞𝔠𝔱 𝔐𝔓3 𝔄𝔲𝔡𝔦𝔬*\n"
        "Send `/audio https://...` to rip clean audio.\n\n"
        "3️⃣ *𝔈𝔫𝔥𝔞𝔫𝔠𝔢 & 𝔘𝔭𝔰𝔠𝔞𝔩𝔢 𝔙𝔦𝔡𝔢𝔬*\n"
        "Upload any video, then send `/enhance` or `enhance video quality` and pick `360`, `480`, `1080`, `2K`, `4K`, or `8K`.\n\n"
        "𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


async def about_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "╔══════════════════════╗\n"
        "       ⚙️  𝔄𝔅𝔒𝔘𝔗 𝔓ℑ𝔛𝔘𝔓\n"
        "╚══════════════════════╝\n\n"
        "• *𝔈𝔫𝔤𝔦𝔫𝔢:* Python + FFmpeg + yt-dlp\n"
        "• *𝔒𝔲𝔱𝔭𝔲𝔱:* 360p / 480p / 1080p / 2K / 4K / 8K + MP3\n"
        "• *ℭ𝔯𝔢𝔞𝔱𝔬𝔯:* ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ\n"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


def fetch_media_from_url(url: str, uid: str, audio_only: bool = False) -> str:
    out_tmpl = os.path.join(WORK_DIR, f"get_{uid}_%(title).40s.%(ext)s")
    if audio_only:
        ydl_opts = {
            "outtmpl": out_tmpl,
            "format": "bestaudio/best",
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ],
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
        }
    else:
        ydl_opts = {
            "outtmpl": out_tmpl,
            "format": "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best",
            "merge_output_format": "mp4",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "user_agent": (
                "Mozilla/5.0 (Linux; Android 13; Pixel 7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Mobile Safari/537.36"
            ),
        }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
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
    raw_args = " ".join(context.args) if context.args else ""
    match = URL_REGEX.search(raw_args)
    if not match:
        await update.message.reply_text(
            "⚔️ 𝔘𝔰𝔞𝔤𝔢: `/get <video_link>`", parse_mode="Markdown"
        )
        return

    url = match.group(0)
    status_msg = await update.message.reply_text(FETCHING_FRAMES[0])
    stop_event = asyncio.Event()
    anim_task = asyncio.create_task(animate_message(status_msg, FETCHING_FRAMES, stop_event))

    file_path = None
    try:
        loop = asyncio.get_running_loop()
        file_path = await loop.run_in_executor(
            None, fetch_media_from_url, url, str(update.message.message_id), False
        )

        with open(file_path, "rb") as vid:
            await update.message.reply_video(
                video=vid,
                caption="📥 𝔉𝔢𝔱𝔠𝔥𝔢𝔡 𝔟𝔶 𝔓𝔦𝔵𝔲𝔭 — 𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ",
                supports_streaming=True,
                read_timeout=300,
                write_timeout=300,
            )
        stop_event.set()
        await anim_task
        await status_msg.delete()
    except Exception as e:
        stop_event.set()
        await anim_task
        logger.error("Fetch error: %s", e)
        await status_msg.edit_text(f"❌ 𝔙𝔦𝔡𝔢𝔬 𝔩𝔦𝔫𝔨 𝔣𝔞𝔦𝔩𝔢𝔡: {str(e)[:180]}")
    finally:
        if file_path and os.path.exists(file_path):
            os.remove(file_path)


async def audio_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw_args = " ".join(context.args) if context.args else ""
    match = URL_REGEX.search(raw_args)
    if not match:
        await update.message.reply_text(
            "🎧 𝔘𝔰𝔞𝔤𝔢: `/audio <video_link>`", parse_mode="Markdown"
        )
        return

    url = match.group(0)
    status_msg = await update.message.reply_text(AUDIO_FRAMES[0])
    stop_event = asyncio.Event()
    anim_task = asyncio.create_task(animate_message(status_msg, AUDIO_FRAMES, stop_event))

    file_path = None
    try:
        loop = asyncio.get_running_loop()
        file_path = await loop.run_in_executor(
            None, fetch_media_from_url, url, str(update.message.message_id), True
        )

        with open(file_path, "rb") as aud:
            await update.message.reply_audio(
                audio=aud,
                caption="🎧 𝔈𝔵𝔱𝔯𝔞𝔠𝔱𝔢𝔡 𝔟𝔶 𝔓𝔦𝔵𝔲𝔭 — 𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ",
                read_timeout=300,
                write_timeout=300,
            )
        stop_event.set()
        await anim_task
        await status_msg.delete()
    except Exception as e:
        stop_event.set()
        await anim_task
        logger.error("Audio error: %s", e)
        await status_msg.edit_text(f"❌ 𝔄𝔲𝔡𝔦𝔬 𝔢𝔵𝔱𝔯𝔞𝔠𝔱 𝔣𝔞𝔦𝔩𝔢𝔡: {str(e)[:180]}")
    finally:
        if file_path and os.path.exists(file_path):
            os.remove(file_path)


def build_quality_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = [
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
    ]
    return InlineKeyboardMarkup(rows)


async def enhance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if update.message.reply_to_message:
        replied = (
            update.message.reply_to_message.video
            or update.message.reply_to_message.document
        )
        if replied:
            user_videos[user_id] = replied.file_id

    if user_id not in user_videos:
        await update.message.reply_text(
            "📤 𝔘𝔭𝔩𝔬𝔞𝔡 𝔞 𝔳𝔦𝔡𝔢𝔬 𝔣𝔦𝔯𝔰𝔱, 𝔱𝔥𝔢𝔫 𝔰𝔢𝔫𝔡 `/enhance` 𝔬𝔯 `enhance video quality`.",
            parse_mode="Markdown",
        )
        return

    await update.message.reply_text(
        "⚔️ 𝔖𝔢𝔩𝔢𝔠𝔱 𝔱𝔞𝔯𝔤𝔢𝔱 𝔮𝔲𝔞𝔩𝔦𝔱𝔶:",
        reply_markup=build_quality_keyboard(user_id),
    )


async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    video = update.message.video or update.message.document
    if not video:
        return

    user_videos[user_id] = video.file_id
    caption = (update.message.caption or "").strip().lower()

    if "enhance" in caption:
        await update.message.reply_text(
            "⚔️ 𝔖𝔢𝔩𝔢𝔠𝔱 𝔱𝔞𝔯𝔤𝔢𝔱 𝔮𝔲𝔞𝔩𝔦𝔱𝔶:",
            reply_markup=build_quality_keyboard(user_id),
        )
    else:
        await update.message.reply_text(
            "✅ 𝔙𝔦𝔡𝔢𝔬 𝔩𝔬𝔠𝔨𝔢𝔡. 𝔗𝔞𝔭 `/enhance` 𝔬𝔯 𝔰𝔢𝔫𝔡 `enhance video quality`.",
            parse_mode="Markdown",
        )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip().lower()
    if "enhance video quality" in text:
        await enhance_cmd(update, context)


def enhance_video(input_path: str, output_path: str, target_height: int):
    vf = (
        f"hqdn3d=3:2:2:3,"
        f"scale=-2:{target_height}:flags=lanczos+accurate_rnd,"
        f"eq=contrast=1.10:brightness=0.01:saturation=1.15,"
        f"cas=0.75,"
        f"unsharp=5:5:0.75:3:3:0.35"
    )
    crf = "18" if target_height >= 1080 else "21"

    cmd = [
        "ffmpeg",
        "-y",
        "-threads",
        "1",
        "-i",
        input_path,
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        crf,
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        output_path,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    _, action = query.data.split("|", 1)
    user_id = query.from_user.id

    if action == "get":
        await query.message.reply_text(
            "📥 𝔖𝔢𝔫𝔡 `/get <video_link>`\nExample: `/get https://vm.tiktok.com/...`",
            parse_mode="Markdown",
        )
    elif action == "audio":
        await query.message.reply_text(
            "🎧 𝔖𝔢𝔫𝔡 `/audio <video_link>`\nExample: `/audio https://youtu.be/...`",
            parse_mode="Markdown",
        )
    elif action == "enhance":
        if user_id not in user_videos:
            await query.message.reply_text(
                "📤 𝔘𝔭𝔩𝔬𝔞𝔡 𝔞 𝔳𝔦𝔡𝔢𝔬 𝔣𝔦𝔯𝔰𝔱, 𝔱𝔥𝔢𝔫 𝔱𝔞𝔭 `/enhance`.",
                parse_mode="Markdown",
            )
        else:
            await query.message.reply_text(
                "⚔️ 𝔖𝔢𝔩𝔢𝔠𝔱 𝔱𝔞𝔯𝔤𝔢𝔱 𝔮𝔲𝔞𝔩𝔦𝔱𝔶:",
                reply_markup=build_quality_keyboard(user_id),
            )
    elif action == "help":
        await query.message.reply_text(
            "📖 𝔘𝔰𝔢 `/get <link>`, `/audio <link>`, or upload a video and run `/enhance`.",
            parse_mode="Markdown",
        )
    elif action == "about":
        await query.message.reply_text(
            "⚙️ 𝔓ℑ𝔛𝔘𝔓 ℭ𝔒ℜ𝔈 — 𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
        )


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    _, res_key, owner_id_str = query.data.split("|")
    owner_id = int(owner_id_str)

    if query.from_user.id != owner_id:
        await query.answer("This menu is not for you.", show_alert=True)
        return

    file_id = user_videos.get(owner_id)
    if not file_id:
        await query.edit_message_text("⚠️ 𝔖𝔢𝔰𝔰𝔦𝔬𝔫 𝔢𝔵𝔭𝔦𝔯𝔢𝔡. 𝔘𝔭𝔩𝔬𝔞𝔡 𝔱𝔥𝔢 𝔳𝔦𝔡𝔢𝔬 𝔞𝔤𝔞𝔦𝔫.")
        return

    label, target_height = RESOLUTIONS[res_key]
    stop_event = asyncio.Event()
    anim_task = asyncio.create_task(
        animate_message(query.message, LOADING_FRAMES, stop_event)
    )

    in_path = os.path.join(WORK_DIR, f"in_{owner_id}_{query.id}.mp4")
    out_path = os.path.join(WORK_DIR, f"out_{owner_id}_{query.id}_{res_key}.mp4")

    try:
        tg_file = await context.bot.get_file(file_id)
        await tg_file.download_to_drive(in_path)

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, enhance_video, in_path, out_path, target_height)

        orig_kb = os.path.getsize(in_path) / 1024
        new_kb = os.path.getsize(out_path) / 1024
        compare_caption = (
            f"✨ 𝔑𝔈𝔚 𝔈𝔑ℌ𝔄𝔑ℭ𝔈𝔇 𝔙ℑ𝔇𝔈𝔒 ({label})\n"
            f"• 𝔒𝔯𝔦𝔤𝔦𝔫𝔞𝔩: 𝔶𝔬𝔲𝔯 𝔲𝔭𝔩𝔬𝔞𝔡𝔢𝔡 𝔠𝔩𝔦𝔭 ({orig_kb:.0f} KB)\n"
            f"• 𝔑𝔢𝔴 𝔒𝔲𝔱𝔭𝔲𝔱: {label} ({new_kb:.0f} KB) — 𝔠𝔬𝔪𝔭𝔞𝔯𝔢 𝔞𝔟𝔬𝔳𝔢 𝔴𝔦𝔱𝔥 𝔬𝔩𝔡 𝔳𝔦𝔡𝔢𝔬\n\n"
            f"𝔟𝔯𝔬𝔲𝔤𝔥𝔱 𝔱𝔬 𝔲 𝔟𝔶 ℜ𝔈𝔊𝔈𝔑𝔗_𝔗𝔈ℭℌ"
        )

        with open(out_path, "rb") as f:
            if target_height >= 2160:
                await query.message.reply_document(
                    document=f,
                    filename=f"pixup_new_{res_key}.mp4",
                    caption=compare_caption,
                    read_timeout=300,
                    write_timeout=300,
                )
            else:
                await query.message.reply_video(
                    video=f,
                    caption=compare_caption,
                    supports_streaming=True,
                    read_timeout=300,
                    write_timeout=300,
                )
        stop_event.set()
        await anim_task
        await query.delete_message()
    except Exception as e:
        stop_event.set()
        await anim_task
        logger.error("Enhance error: %s", e)
        await query.edit_message_text(f"❌ 𝔈𝔫𝔥𝔞𝔫𝔠𝔢𝔪𝔢𝔫𝔱 𝔣𝔞𝔦𝔩𝔢𝔡: {str(e)[:180]}")
    finally:
        for p in (in_path, out_path):
            if os.path.exists(p):
                os.remove(p)


def main():
    start_background_port_server(PORT)
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("get", get_cmd))
    app.add_handler(CommandHandler("audio", audio_cmd))
    app.add_handler(CommandHandler("enhance", enhance_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("about", about_cmd))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, handle_video))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menu\|"))
    app.add_handler(CallbackQueryHandler(button_callback, pattern=r"^enh\|"))

    print("Pixup bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
                                     
