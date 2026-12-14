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

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
PORT = int(os.environ.get("PORT", "8080"))
WHATSAPP_BRIDGE_URL = os.environ.get("WHATSAPP_BRIDGE_URL", "").strip().rstrip("/")

MAX_VIDEO_BYTES = 60 * 1024 * 1024  # 60 MB max video size cap
BOT_API_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # Standard Telegram Bot API getFile ceiling
START_TIME = time.time()

GOTHIC_MAP = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ"
    "𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷",
)

QUALITY_PRESETS = {
    "480p": ("854", "480", "1200k"),
    "720p": ("1280", "720", "2500k"),
    "1080p": ("1920", "1080", "4500k"),
}

URL_PATTERN = re.compile(r"https?://[^\s<>()]+", re.IGNORECASE)


def g(text: str) -> str:
    return text.translate(GOTHIC_MAP)


def footer() -> str:
    return "brought to u by REGENT_TECH"


def format_mb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        # Keep payload tiny (< 64 KB) so cron-job.org never aborts with "output too large"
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


def quality_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(g("480p"), callback_data="q:480p"),
                InlineKeyboardButton(g("720p"), callback_data="q:720p"),
                InlineKeyboardButton(g("1080p"), callback_data="q:1080p"),
            ],
            [
                InlineKeyboardButton(g("2K / 4K / 8K (Coming soon)"), callback_data="q:locked"),
            ],
        ]
    )


def parse_whatsapp_target(raw_input: str) -> dict[str, str] | None:
    text = raw_input.strip()

    jid_match = re.search(r"(\d+(?:-\d+)?@g\.us)", text)
    if jid_match:
        return {"jid": jid_match.group(1)}

    invite_match = re.search(r"(?:https?://)?chat\.whatsapp\.com/([A-Za-z0-9]{10,})", text)
    if invite_match:
        return {"invite_code": invite_match.group(1)}

    return None


def query_whatsapp_bridge(endpoint: str, payload: dict) -> dict | None:
    if not WHATSAPP_BRIDGE_URL:
        return None
    try:
        res = requests.post(
            f"{WHATSAPP_BRIDGE_URL}{endpoint}",
            json=payload,
            timeout=20,
        )
        if res.status_code != 200:
            return None
        data = res.json()
        return data if data.get("ok") else None
    except Exception:
        return None


def extract_video_url(text: str) -> str | None:
    match = URL_PATTERN.search(text or "")
    if not match:
        return None
    url = match.group(0).rstrip(".,!?;:")
    # Ignore WhatsApp invite links so /tools or link checks don't treat invite URLs as videos
    if "chat.whatsapp.com/" in url.lower():
        return None
    return url


def probe_video_url(url: str) -> dict | None:
    """Inspect a video URL using yt-dlp without downloading full media yet."""
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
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
    """Download a video URL to disk using yt-dlp while enforcing MAX_VIDEO_BYTES."""
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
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


def run_ffmpeg_enhance(input_path: str, output_path: str, width: str, height: str, bitrate: str) -> None:
    vf_chain = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
        "hqdn3d=1.5:1.5:6:6,eq=contrast=1.06:saturation=1.12,unsharp=5:5:0.8:3:3:0.4"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        input_path,
        "-vf",
        vf_chain,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-b:v",
        bitrate,
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        output_path,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        f"{g('Pixup Studio')}\n"
        f"{g('Send a video file or video link (up to 60 MB) to enhance')}\n"
        f"{g('Commands')}: /help | /status | /pair <phone> | /tools <wa_link> | /img <anime prompt>\n"
        f"{footer()}"
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        f"{g('Pixup Help Menu')}\n"
        f"• {g('Video File or Link')}: {g('Send an MP4/video or paste a video URL (max 60 MB)')}\n"
        f"• /pair <phone>: {g('Request an 8-digit WhatsApp pairing code')}\n"
        f"• /tools <wa_link_or_jid>: {g('Get WhatsApp group name, JID, and member count')}\n"
        f"• /img <prompt>: {g('Fetch anime art from Pinterest (with anime fallback)')}\n"
        f"• /status: {g('Check bot uptime, bridge status, and size limits')}\n"
        f"{footer()}"
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    uptime_sec = int(time.time() - START_TIME)
    mins, secs = divmod(uptime_sec, 60)
    hrs, mins = divmod(mins, 60)
    bridge_state = g("Configured") if WHATSAPP_BRIDGE_URL else g("Not Set")
    ffmpeg_ok = g("Available") if shutil.which("ffmpeg") else g("Missing")

    await update.message.reply_text(
        f"{g('Pixup System Status')}\n"
        f"{g('Uptime')}: {hrs}h {mins}m {secs}s\n"
        f"{g('Max Video Cap')}: {g('60 MB')}\n"
        f"{g('Standard Bot API File Limit')}: {g('20 MB')}\n"
        f"{g('FFmpeg')}: {ffmpeg_ok}\n"
        f"{g('WhatsApp Bridge')}: {bridge_state}\n"
        f"{footer()}"
    )


async def pair_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text(
            f"{g('Usage')}: /pair <phone_with_country_code>\n"
            f"{g('Example')}: /pair 2347012345678\n"
            f"{footer()}"
        )
        return

    if not WHATSAPP_BRIDGE_URL:
        await update.message.reply_text(
            f"{g('WhatsApp bridge not configured')}.\n{footer()}"
        )
        return

    phone = re.sub(r"\D", "", context.args[0])
    user_id = update.effective_user.id
    status = await update.message.reply_text(
        f"{g('Requesting 8-digit pairing code')}...\n{footer()}"
    )

    data = await asyncio.to_thread(
        query_whatsapp_bridge, "/pair", {"user_id": user_id, "phone": phone}
    )
    if not data:
        await status.edit_text(
            f"{g('Could not complete pairing request')}. {g('Check bridge logs or phone format')}.\n{footer()}"
        )
        return

    if data.get("already_connected"):
        await status.edit_text(
            f"{g('Your WhatsApp is already paired and connected')}.\n{footer()}"
        )
        return

    code = data.get("code", "")
    await status.edit_text(
        f"{g('Your Pairing Code')}: `{code}`\n\n"
        f"{g('Open WhatsApp - Linked Devices - Link a Device - Link with phone number instead and enter this code')}.\n"
        f"{footer()}",
        parse_mode="Markdown",
    )


async def tools_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text(
            f"{g('REGENT_TECH Tools')}\n"
            f"{g('Usage')}: /tools <https://chat.whatsapp.com/CODE or JID@g.us>\n"
            f"{footer()}"
        )
        return

    raw_link = " ".join(context.args).strip()
    parsed = parse_whatsapp_target(raw_link)
    if not parsed:
        await update.message.reply_text(
            f"{g('Invalid WhatsApp group link or JID')}.\n"
            f"{g('Send a https://chat.whatsapp.com/... link or ...@g.us JID')}.\n"
            f"{footer()}"
        )
        return

    if not WHATSAPP_BRIDGE_URL:
        await update.message.reply_text(
            f"{g('WhatsApp bridge not configured')}.\n"
            f"{g('Set WHATSAPP_BRIDGE_URL to connect a WhatsApp session for group JID, name, and member count')}.\n"
            f"{footer()}"
        )
        return

    parsed["user_id"] = str(update.effective_user.id)

    status = await update.message.reply_text(
        f"{g('Fetching WhatsApp group info')}...\n{footer()}"
    )

    info = await asyncio.to_thread(query_whatsapp_bridge, "/group-info", parsed)
    if not info:
        await status.edit_text(
            f"{g('Could not fetch WhatsApp group info')}.\n"
            f"{g('Ensure the WhatsApp bridge is online and paired via /pair')}.\n"
            f"{footer()}"
        )
        return

    group_name = str(info.get("name") or info.get("subject") or "Unknown Group")
    group_jid = str(info.get("jid") or info.get("id") or "Unknown")
    member_count = info.get("member_count")
    members_display = str(member_count) if member_count is not None else "Unknown"

    await status.edit_text(
        f"{g('Group Name')}: {g(group_name)}\n"
        f"{g('Group JID')}: `{group_jid}`\n"
        f"{g('Members')}: {g(members_display)}\n"
        f"{footer()}",
        parse_mode="Markdown",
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
            f"{g('Usage')}: /img <anime prompt>\n{footer()}"
        )
        return

    status_msg = await update.message.reply_text(
        f"{g('Searching Pinterest for anime art')}...\n{footer()}"
    )

    pin_url = await asyncio.to_thread(fetch_pinterest_anime_image, prompt)
    if pin_url:
        try:
            await update.message.reply_photo(
                photo=pin_url,
                caption=f"{g('Pinterest Anime')}: {g(prompt)}\n{footer()}",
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
            caption=f"{g('Anime Fallback')}: {g(prompt)}\n{footer()}",
        )
        await status_msg.delete()
    except TelegramError:
        await status_msg.edit_text(
            f"{g('Could not fetch an anime image right now')}. {g('Try another prompt')}.\n{footer()}"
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
            f"{g('File Too Large')} ({format_mb(file_size)})\n"
            f"{g('Max video size is 60 MB')} — {g('trim or compress the clip and try again')}.\n"
            f"{footer()}"
        )
        return

    if file_size > BOT_API_DOWNLOAD_LIMIT:
        await msg.reply_text(
            f"{g('Video Within 60 MB Cap')} ({format_mb(file_size)})\n"
            f"{g('Standard Telegram Bot API blocks direct file downloads above 20 MB unless a Local Bot API server or MTProto client is used')}.\n"
            f"{footer()}"
        )
        return

    context.user_data["pending_video"] = {
        "source": "telegram",
        "file_id": media.file_id,
        "size": file_size,
    }
    await msg.reply_text(
        f"{g('Video Ready')} ({format_mb(file_size)})\n"
        f"{g('Choose output quality')}:\n{footer()}",
        reply_markup=quality_keyboard(),
    )


async def handle_text_link(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg or not msg.text:
        return

    url = extract_video_url(msg.text)
    if not url:
        return

    status = await msg.reply_text(
        f"{g('Checking video link')}...\n{footer()}"
    )
    meta = await asyncio.to_thread(probe_video_url, url)

    if not meta:
        await status.edit_text(
            f"{g('Could not read a playable video from that link')}.\n{footer()}"
        )
        return

    est_size = meta.get("size", 0)
    if est_size and est_size > MAX_VIDEO_BYTES:
        await status.edit_text(
            f"{g('Link Video Too Large')} ({format_mb(est_size)})\n"
            f"{g('Max video size is 60 MB')}.\n{footer()}"
        )
        return

    context.user_data["pending_video"] = {
        "source": "url",
        "url": url,
        "title": meta.get("title", "Video Link"),
        "size": est_size,
    }

    size_line = f"{g('Estimated Size')}: {format_mb(est_size)}\n" if est_size else ""
    await status.edit_text(
        f"{g('Link Detected')}: {g(meta.get('title', 'Video Link'))}\n"
        f"{size_line}"
        f"{g('Choose output quality')}:\n{footer()}",
        reply_markup=quality_keyboard(),
    )


async def quality_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    if data == "q:locked":
        await query.message.reply_text(
            f"{g('2K / 4K / 8K Tiers')}: {g('Coming soon')}.\n{footer()}"
        )
        return

    preset_key = data.split(":", 1)[1]
    if preset_key not in QUALITY_PRESETS:
        return

    queued = context.user_data.get("pending_video")
    if not queued:
        await query.message.reply_text(
            f"{g('No video or video link queued')}. {g('Send a video or link first')}.\n{footer()}"
        )
        return

    width, height, bitrate = QUALITY_PRESETS[preset_key]
    status = await query.message.reply_text(
        f"{g('Fetching & enhancing to')} {g(preset_key)}...\n{footer()}"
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
                caption=f"{g('Enhanced')} ({g(preset_key)})\n{footer()}",
            )
        await status.delete()
    except ValueError as err:
        await status.edit_text(
            f"{g('Video Exceeded 60 MB Limit')}: {g(str(err))}\n{footer()}"
        )
    except subprocess.CalledProcessError:
        await status.edit_text(
            f"{g('FFmpeg processing failed')}. {g('Try a shorter clip or lower preset')}.\n{footer()}"
        )
    except Exception:
        await status.edit_text(
            f"{g('Could not download or enhance video')}. {g('Check link/file size (max 60 MB)')}.\n{footer()}"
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
    app.add_handler(CommandHandler("pair", pair_cmd))
    app.add_handler(CommandHandler("tools", tools_cmd))
    app.add_handler(CommandHandler("img", img_cmd))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, handle_video))
  
