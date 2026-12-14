import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse

from bs4 import BeautifulSoup
import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
import yt_dlp

from wa_tools import g, handle_wa_pending_text, register_wa_tools

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
PORT = int(os.environ.get("PORT", "8080"))
WHATSAPP_BRIDGE_URL = os.environ.get("WHATSAPP_BRIDGE_URL", "").strip().rstrip("/")
START_BANNER_URL = os.environ.get("START_BANNER_URL", "").strip()

MAX_VIDEO_BYTES = 60 * 1024 * 1024
BOT_API_DOWNLOAD_LIMIT = 20 * 1024 * 1024
START_TIME = time.time()

QUALITY_PRESETS = {
    "480p": ("854", "480", "1100k"),
    "720p": ("1280", "720", "2200k"),
    "1080p": ("1920", "1080", "3800k"),
}

URL_PATTERN = re.compile(r"https?://[^\s<>()]+", re.IGNORECASE)


def footer() -> str:
    return f"✦ {g('by')} ℜ𝔈𝔊𝔈𝔑𝔗 ✦"


def format_mb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"OK"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


def start_health_server() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", PORT), HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()


def add_to_gc_keyboard(bot_username: str | None) -> InlineKeyboardMarkup | None:
    if not bot_username:
        return None
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    g("Add to GC"),
                    url=f"https://t.me/{bot_username}?startgroup=true",
                )
            ]
        ]
    )


def quality_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(g("480p"), callback_data="q:480p"),
                InlineKeyboardButton(g("720p"), callback_data="q:720p"),
                InlineKeyboardButton(g("1080p"), callback_data="q:1080p"),
            ],
            [
                InlineKeyboardButton(
                    g("2K / 4K / 8K (Coming soon)"), callback_data="q:locked"
                ),
            ],
        ]
    )


def extract_video_url(text: str) -> str | None:
    match = URL_PATTERN.search(text or "")
    if not match:
        return None
    url = match.group(0).rstrip(".,!?;:")
    if "chat.whatsapp.com/" in url.lower():
        return None
    return url


def probe_video_url(url: str) -> dict | None:
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": 15,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                return None
            if "entries" in info and info["entries"]:
                info = next((e for e in info["entries"] if e), None)
            if not info:
                return None
            title = info.get("title") or "Video Link"
            size = info.get("filesize") or info.get("filesize_approx") or 0
            return {
                "url": url,
                "title": str(title)[:80],
                "size": int(size or 0),
            }
    except Exception:
        return None


def download_video_url(url: str, target_base: str) -> str:
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "format": "best[ext=mp4]/best",
        "outtmpl": f"{target_base}.%(ext)s",
        "merge_output_format": "mp4",
        "max_filesize": MAX_VIDEO_BYTES,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        downloaded = ydl.prepare_filename(info)
        if not os.path.exists(downloaded) and os.path.exists(f"{target_base}.mp4"):
            downloaded = f"{target_base}.mp4"
        if not os.path.exists(downloaded):
            raise FileNotFoundError("Downloaded video file not found.")
        if os.path.getsize(downloaded) > MAX_VIDEO_BYTES:
            raise ValueError("Downloaded video exceeded 60 MB limit.")
        return downloaded


def run_ffmpeg_enhance(
    input_path: str, output_path: str, width: str, height: str, bitrate: str
) -> None:
    vf_chain = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
        "eq=contrast=1.06:saturation=1.12,unsharp=3:3:0.6:3:3:0.3"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-threads",
        "2",
        "-i",
        input_path,
        "-vf",
        vf_chain,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-b:v",
        bitrate,
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        output_path,
    ]
    subprocess.run(
        cmd,
        check=True,
        timeout=180,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


async def queue_video_from_url(
    update: Update, context: ContextTypes.DEFAULT_TYPE, url: str
) -> None:
    status = await update.message.reply_text(
        f"⏳ {g('Fetching video info')}...\n{footer()}"
    )
    meta = await asyncio.to_thread(probe_video_url, url)
    if not meta:
        await status.edit_text(
            f"✖ {g('Could not read a playable video from that link')}.\n{footer()}"
        )
        return

    est_size = meta.get("size", 0)
    if est_size and est_size > MAX_VIDEO_BYTES:
        await status.edit_text(
            f"✖ {g('Link Video Too Large')} ({format_mb(est_size)})\n"
            f"{g('Max video size is 60 MB')}.\n{footer()}"
        )
        return

    context.user_data["pending_video"] = {
        "source": "url",
        "url": url,
        "title": meta.get("title", "Video Link"),
        "size": est_size,
    }

    size_line = f"◈ {g('Estimated Size')}: {format_mb(est_size)}\n" if est_size else ""
    await status.edit_text(
        f"✔ {g('Link Ready')}: {g(meta.get('title', 'Video Link'))}\n"
        f"{size_line}"
        f"{g('Choose output quality')}:\n{footer()}",
        reply_markup=quality_keyboard(),
    )


async def fetch_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = " ".join(context.args).strip()
    url = extract_video_url(raw) if raw else None
    if not url:
        await update.message.reply_text(
            f"◈ {g('Usage')}: /fetch <video_url>\n{footer()}"
        )
        return
    await queue_video_from_url(update, context, url)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    caption = (
        f"✦ {g('Pixup Studio')} ✦\n"
        f"{g('Send a video file or video link (up to 60 MB) to enhance')}\n\n"
        f"◈ {g('Commands')}\n"
        f"• /fetch <url> — {g('Fetch video link to enhance')}\n"
        f"• /tools — {g('Open WhatsApp tools (wafind, jid, wanum, pair)')}\n"
        f"• /img <prompt> — {g('Anime art search')}\n"
        f"• /help & /status — {g('Menu & system info')}\n\n"
        f"{footer()}"
    )
    markup = add_to_gc_keyboard(context.bot.username)

    if START_BANNER_URL:
        try:
            await update.message.reply_photo(
                photo=START_BANNER_URL,
                caption=caption,
                reply_markup=markup,
            )
            return
        except TelegramError:
            pass

    await update.message.reply_text(caption, reply_markup=markup)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        f"✦ {g('Pixup Help Menu')} ✦\n"
        f"• /fetch <url>: {g('Load a video URL for enhancement')}\n"
        f"• {g('Video File or Link')}: {g('Send a video or video URL (max 60 MB)')}\n"
        f"• /tools: {g('Open WhatsApp tools (/wafind, /jid, /wanum, /pair)')}\n"
        f"• /img <prompt>: {g('Fetch anime art from Pinterest (with anime fallback)')}\n"
        f"• /status: {g('Check bot status and limits')}\n"
        f"{footer()}"
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uptime_sec = int(time.time() - START_TIME)
    mins, secs = divmod(uptime_sec, 60)
    hrs, mins = divmod(mins, 60)
    bridge_state = g("Configured") if WHATSAPP_BRIDGE_URL else g("Not Set")
    ffmpeg_ok = g("Available") if shutil.which("ffmpeg") else g("Missing")

    await update.message.reply_text(
        f"✦ {g('Pixup System Status')} ✦\n"
        f"◈ {g('Uptime')}: {hrs}h {mins}m {secs}s\n"
        f"◈ {g('Max Video Cap')}: {g('60 MB')}\n"
        f"◈ {g('Standard Bot API File Limit')}: {g('20 MB')}\n"
        f"◈ {g('FFmpeg')}: {ffmpeg_ok}\n"
        f"◈ {g('WhatsApp Bridge')}: {bridge_state}\n"
        f"{footer()}"
    )


def fetch_pinterest_anime_image(prompt: str) -> str | None:
    clean_query = f"anime {prompt}".strip()
    search_url = f"https://www.pinterest.com/search/pins/?q={urllib.parse.quote(clean_query)}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 13; Mobile) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }

    try:
        res = requests.get(search_url, headers=headers, timeout=10)
        if res.status_code != 200:
            return None

        soup = BeautifulSoup(res.text, "html.parser")
        candidates: list[tuple[int, str]] = []
        keywords = [w for w in clean_query.lower().split() if len(w) > 1]

        for img in soup.find_all("img"):
            src = (img.get("src") or img.get("data-src") or "").strip()
            alt = (img.get("alt") or "").lower()
            if "pinimg.com" in src and any(k in src for k in ("/originals/", "/736x/", "/564x/")):
                score = 1
                if "anime" in alt or "anime" in src.lower():
                    score += 2
                if any(word in alt for word in keywords):
                    score += 2
                candidates.append((score, src))

        if not candidates:
            return None

        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]
    except Exception:
        return None


async def img_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    prompt = " ".join(context.args).strip()
    if not prompt:
        await update.message.reply_text(
            f"◈ {g('Usage')}: /img <anime prompt>\n{footer()}"
        )
        return

    status_msg = await update.message.reply_text(
        f"⏳ {g('Searching Pinterest for anime art')}...\n{footer()}"
    )

    pin_url = await asyncio.to_thread(fetch_pinterest_anime_image, prompt)
    if pin_url:
        try:
            await update.message.reply_photo(
                photo=pin_url,
                caption=f"✦ {g('Pinterest Anime')}: {g(prompt)}\n{footer()}",
            )
            await status_msg.delete()
            return
        except TelegramError:
            pass

    encoded = urllib.parse.quote(
        f"anime style illustration, {prompt}, clean anime lineart, vibrant colors, 2d anime art"
    )
    fallback_url = f"https://image.pollinations.ai/prompt/{encoded}?nologo=true"
    try:
        await update.message.reply_photo(
            photo=fallback_url,
            caption=f"✦ {g('Anime Fallback')}: {g(prompt)}\n{footer()}",
        )
        await status_msg.delete()
    except TelegramError:
        await status_msg.edit_text(
            f"✖ {g('Could not fetch an anime image right now')}. {g('Try another prompt')}.\n{footer()}"
        )


async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    media = msg.video or msg.document
    if not media:
        return

    mime = getattr(media, "mime_type", "") or ""
    if msg.document and not mime.startswith("video/"):
        return

    file_size = getattr(media, "file_size", 0) or 0
    if file_size > MAX_VIDEO_BYTES:
        await msg.reply_text(
            f"✖ {g('File Too Large')} ({format_mb(file_size)})\n"
            f"{g('Max video size is 60 MB')} — {g('trim or compress the clip and try again')}.\n"
            f"{footer()}"
        )
        return

    if file_size > BOT_API_DOWNLOAD_LIMIT:
        await msg.reply_text(
            f"◈ {g('Video Within 60 MB Cap')} ({format_mb(file_size)})\n"
            f"{g('Standard Bot API caps direct downloads at 20 MB without a Local Bot API server')}.\n"
            f"{footer()}"
        )
        return

    context.user_data["pending_video"] = {
        "source": "telegram",
        "file_id": media.file_id,
        "size": file_size,
    }
    await msg.reply_text(
        f"✔ {g('Video Ready')} ({format_mb(file_size)})\n"
        f"{g('Choose output quality')}:\n{footer()}",
        reply_markup=quality_keyboard(),
    )


async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg or not msg.text:
        return

    if await handle_wa_pending_text(update, context):
        return

    url = extract_video_url(msg.text)
    if not url:
        return

    await queue_video_from_url(update, context, url)


async def quality_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    if data == "q:locked":
        await query.message.reply_text(
            f"◈ {g('2K / 4K / 8K Tiers')}: {g('Coming soon')}.\n{footer()}"
        )
        return

    preset_key = data.split(":", 1)[1]
    if preset_key not in QUALITY_PRESETS:
        return

    queued = context.user_data.get("pending_video")
    if not queued:
        await query.message.reply_text(
            f"✖ {g('No video or video link queued')}. {g('Send a video or link first')}.\n{footer()}"
        )
        return

    width, height, bitrate = QUALITY_PRESETS[preset_key]
    status = await query.message.reply_text(
        f"⏳ {g('Fetching & enhancing to')} {g(preset_key)}...\n{footer()}"
    )

    tmp_dir = tempfile.mkdtemp(prefix="pixup_")
    out_path = os.path.join(tmp_dir, f"out_{preset_key}.mp4")

    try:
        if queued.get("source") == "telegram":
            in_path = os.path.join(tmp_dir, "input.mp4")
            tg_file = await context.bot.get_file(queued["file_id"])
            await tg_file.download_to_drive(custom_path=in_path)
        else:
            dl_base = os.path.join(tmp_dir, "source_video")
            in_path = await asyncio.to_thread(download_video_url, queued["url"], dl_base)

        await asyncio.to_thread(run_ffmpeg_enhance, in_path, out_path, width, height, bitrate)

        with open(out_path, "rb") as video_stream:
            await query.message.reply_video(
                video=video_stream,
                caption=f"✔ {g('Enhanced')} ({g(preset_key)})\n{footer()}",
            )
        await status.delete()
    except subprocess.TimeoutExpired:
        await status.edit_text(
            f"✖ {g('Video processing timed out')}. {g('Try a shorter clip or 480p/720p')}.\n{footer()}"
        )
    except ValueError as err:
        await status.edit_text(
            f"✖ {g('Video Exceeded 60 MB Limit')}: {g(str(err))}\n{footer()}"
        )
    except subprocess.CalledProcessError:
        await status.edit_text(
            f"✖ {g('FFmpeg processing failed')}. {g('Try a shorter clip or lower preset')}.\n{footer()}"
        )
    except Exception:
        await status.edit_text(
            f"✖ {g('Could not download or enhance video')}. {g('Check link/file size (max 60 MB)')}.\n{footer()}"
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("Missing BOT_TOKEN environment variable.")

    start_health_server()

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("fetch", fetch_cmd))
    app.add_handler(CommandHandler("img", img_cmd))

    register_wa_tools(app)

    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, handle_video))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_message))
    app.add_handler(CallbackQueryHandler(quality_callback, pattern=r"^q:"))

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
