import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import re
import shutil
import subprocess
import tempfile
import threading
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

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
PORT = int(os.environ.get("PORT", "8080"))
WHATSAPP_BRIDGE_URL = os.environ.get("WHATSAPP_BRIDGE_URL", "").strip().rstrip("/")
MAX_VIDEO_BYTES = 60 * 1024 * 1024  # 60 MB max video size cap
BOT_API_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # Standard Bot API getFile limit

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


def g(text: str) -> str:
    return text.translate(GOTHIC_MAP)


def footer() -> str:
    return "brought to u by REGENT_TECH"


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        # Keep response tiny (< 64 KB) so cron-job.org never aborts with "output too large"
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


def query_whatsapp_bridge(payload: dict[str, str]) -> dict | None:
    if not WHATSAPP_BRIDGE_URL:
        return None
    try:
        res = requests.post(
            f"{WHATSAPP_BRIDGE_URL}/group-info",
            json=payload,
            timeout=12,
        )
        if res.status_code != 200:
            return None
        data = res.json()
        return data if data.get("ok") else None
    except Exception:
        return None


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        f"{g('Pixup Studio')}\n"
        f"{g('Send a video up to 60 MB to enhance')}\n"
        f"{g('Commands')}: /pair <phone> | /tools <wa_link> | /img <anime prompt>\n"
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

    def request_pair():
        res = requests.post(
            f"{WHATSAPP_BRIDGE_URL}/pair",
            json={"user_id": user_id, "phone": phone},
            timeout=20,
        )
        return res.json()

    try:
        data = await asyncio.to_thread(request_pair)
        if not data.get("ok"):
            await status.edit_text(
                f"{g('Pairing failed')}: {data.get('error', 'Unknown error')}\n{footer()}"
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
    except Exception:
        await status.edit_text(
            f"{g('Could not reach WhatsApp bridge')}.\n{footer()}"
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

    info = await asyncio.to_thread(query_whatsapp_bridge, parsed)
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
        size_mb = file_size / (1024 * 1024)
        await msg.reply_text(
            f"{g('File Too Large')} ({size_mb:.1f} MB)\n"
            f"{g('Max video size is 60 MB')} — {g('trim or compress the clip and try again')}.\n"
            f"{footer()}"
        )
        return

    if file_size > BOT_API_DOWNLOAD_LIMIT:
        size_mb = file_size / (1024 * 1024)
        await msg.reply_text(
            f"{g('Video Accepted')} ({size_mb:.1f} MB)\n"
            f"{g('Standard Telegram Bot API blocks bot downloads above 20 MB unless a Local Bot API server or MTProto client is connected')}.\n"
            f"{footer()}"
        )
        return

    context.user_data["pending_video_file_id"] = media.file_id
    size_mb = file_size / (1024 * 1024)
    await msg.reply_text(
        f"{g('Video Ready')} ({size_mb:.1f} MB)\n"
        f"{g('Choose output quality')}:\n{footer()}",
        reply_markup=quality_keyboard(),
    )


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

    file_id = context.user_data.get("pending_video_file_id")
    if not file_id:
        await query.message.reply_text(
            f"{g('No video queued')}. {g('Send a video first')}.\n{footer()}"
        )
        return

    width, height, bitrate = QUALITY_PRESETS[preset_key]
    status = await query.message.reply_text(
        f"{g('Enhancing to')} {g(preset_key)}...\n{footer()}"
    )

    tmp_dir = tempfile.mkdtemp(prefix="pixup_")
    in_path = os.path.join(tmp_dir, "input.mp4")
    out_path = os.path.join(tmp_dir, f"out_{preset_key}.mp4")

    try:
        tg_file = await context.bot.get_file(file_id)
        await tg_file.download_to_drive(custom_path=in_path)
        await asyncio.to_thread(run_ffmpeg_enhance, in_path, out_path, width, height, bitrate)

        with open(out_path, "rb") as video_stream:
            await query.message.reply_video(
                video=video_stream,
                caption=f"{g('Enhanced')} ({g(preset_key)})\n{footer()}",
            )
        await status.delete()
    except subprocess.CalledProcessError:
        await status.edit_text(
            f"{g('FFmpeg processing failed')}. {g('Try a shorter clip or lower preset')}.\n{footer()}"
        )
    except TelegramError:
        await status.edit_text(
            f"{g('Telegram download or upload error')}. {g('Make sure the file is under 20 MB on standard Bot API')}.\n{footer()}"
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("Missing BOT_TOKEN environment variable.")

    start_health_server()

    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("pair", pair_cmd))
    app.add_handler(CommandHandler("tools", tools_cmd))
    app.add_handler(CommandHandler("img", img_cmd))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, handle_video))
    app.add_handler(CallbackQueryHandler(quality_callback, pattern=r"^q:"))

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
        
