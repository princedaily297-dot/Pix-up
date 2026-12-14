import asyncio
import logging
import os
import re
import subprocess
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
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

ORBITAL_FRAMES = [
    "🌐  [ ◉ · · · ]  PIXUP ORBITAL\nBooting media core...",
    "🌐  [ · ◉ · · ]  PIXUP ORBITAL\nSyncing link & 8K scaler...",
    "🌐  [ · · ◉ · ]  PIXUP ORBITAL\nConnecting REGENT_TECH node...",
    "🌐  [ · · · ◉ ]  PIXUP ORBITAL\nLocking session...",
]

FETCHING_FRAMES = [
    "📥  fetching video  [ ◉ · · · ]",
    "📥  fetching video  [ · ◉ · · ]",
    "📥  fetching video  [ · · ◉ · ]",
    "📥  fetching video  [ · · · ◉ ]",
]

LOADING_FRAMES = [
    "✨  Pixup loading  [ ◉ · · · ]",
    "✨  Pixup loading  [ · ◉ · · ]",
    "✨  Pixup loading  [ · · ◉ · ]",
    "✨  Pixup loading  [ · · · ◉ ]",
]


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
    msg = await update.message.reply_text(ORBITAL_FRAMES[0])

    for frame in ORBITAL_FRAMES[1:]:
        await asyncio.sleep(0.45)
        try:
            await msg.edit_text(frame)
        except Exception:
            pass

    await asyncio.sleep(0.35)
    try:
        await msg.edit_text(
            "✨ PIXUP — Video Link Fetcher & 360–8K Enhancer\n\n"
            "• /get <link> — Fetch videos from YouTube, TikTok, Snapchat, etc.\n"
            "• Upload a video, then send: enhance video quality\n"
            "  Pick 360, 480, 1080, 2K, 4K, or 8K.\n\n"
            "brought to u by REGENT_TECH"
        )
    except Exception:
        await update.message.reply_text(
            "✨ PIXUP — Video Link Fetcher & 360–8K Enhancer\n\n"
            "• /get <link> — Fetch videos from YouTube, TikTok, Snapchat, etc.\n"
            "• Upload a video, then send: enhance video quality\n"
            "  Pick 360, 480, 1080, 2K, 4K, or 8K.\n\n"
            "brought to u by REGENT_TECH"
        )


def fetch_video_from_url(url: str, uid: str) -> str:
    out_tmpl = os.path.join(WORK_DIR, f"get_{uid}_%(title).40s.%(ext)s")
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
        if not os.path.exists(path):
            base = os.path.splitext(path)[0]
            for ext in (".mp4", ".mkv", ".webm"):
                if os.path.exists(base + ext):
                    return base + ext
        return path


async def get_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw_args = " ".join(context.args) if context.args else ""
    match = URL_REGEX.search(raw_args)
    if not match:
        await update.message.reply_text("Usage: /get <video_link>")
        return

    url = match.group(0)
    status_msg = await update.message.reply_text(FETCHING_FRAMES[0])
    stop_event = asyncio.Event()
    anim_task = asyncio.create_task(animate_message(status_msg, FETCHING_FRAMES, stop_event))

    file_path = None
    try:
        loop = asyncio.get_running_loop()
        file_path = await loop.run_in_executor(
            None, fetch_video_from_url, url, str(update.message.message_id)
        )

        with open(file_path, "rb") as vid:
            await update.message.reply_video(
                video=vid,
                caption="Fetched by Pixup — brought to u by REGENT_TECH",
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
        await status_msg.edit_text(f"Video link failed: {str(e)[:180]}")
    finally:
        if file_path and os.path.exists(file_path):
            os.remove(file_path)


def build_quality_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("360", callback_data=f"enh|360|{user_id}"),
            InlineKeyboardButton("480", callback_data=f"enh|480|{user_id}"),
            InlineKeyboardButton("1080", callback_data=f"enh|1080|{user_id}"),
        ],
        [
            InlineKeyboardButton("2K", callback_data=f"enh|2k|{user_id}"),
            InlineKeyboardButton("4K", callback_data=f"enh|4k|{user_id}"),
            InlineKeyboardButton("8K", callback_data=f"enh|8k|{user_id}"),
        ],
    ]
    return InlineKeyboardMarkup(rows)


async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    video = update.message.video or update.message.document
    if not video:
        return

    user_videos[user_id] = video.file_id
    caption = (update.message.caption or "").strip().lower()

    if "enhance video quality" in caption:
        await update.message.reply_text(
            "Select target quality:",
            reply_markup=build_quality_keyboard(user_id),
        )
    else:
        await update.message.reply_text(
            "Video saved. Send: enhance video quality"
        )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip().lower()
    user_id = update.effective_user.id

    if "enhance video quality" in text:
        if update.message.reply_to_message:
            replied = (
                update.message.reply_to_message.video
                or update.message.reply_to_message.document
            )
            if replied:
                user_videos[user_id] = replied.file_id

        if user_id not in user_videos:
            await update.message.reply_text(
                "Upload a video first, then send: enhance video quality"
            )
            return

        await update.message.reply_text(
            "Select target quality:",
            reply_markup=build_quality_keyboard(user_id),
        )


def enhance_video(input_path: str, output_path: str, target_height: int):
    vf = (
        f"hqdn3d=3:2:2:3,"
        f"scale=-2:{target_height}:flags=lanczos+accurate_rnd,"
        f"cas=0.45"
    )
    crf = "19" if target_height >= 1080 else "22"

    cmd = [
        "ffmpeg",
        "-y",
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
        await query.edit_message_text("Session expired. Upload the video again.")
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

        with open(out_path, "rb") as f:
            if target_height >= 2160:
                await query.message.reply_document(
                    document=f,
                    filename=f"pixup_{res_key}.mp4",
                    caption=f"Enhanced to {label} — brought to u by REGENT_TECH",
                    read_timeout=300,
                    write_timeout=300,
                )
            else:
                await query.message.reply_video(
                    video=f,
                    caption=f"Enhanced to {label} — brought to u by REGENT_TECH",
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
        await query.edit_message_text(f"Enhancement failed: {str(e)[:180]}")
    finally:
        for p in (in_path, out_path):
            if os.path.exists(p):
                os.remove(p)


def main():
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("get", get_cmd))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, handle_video))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(button_callback, pattern=r"^enh\|"))

    print("Pixup bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
