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
START_BANNER_URL = os.environ.get("START_BANNER_URL", "").strip()

MAX_VIDEO_BYTES = 60 * 1024 * 1024
BOT_API_DOWNLOAD_LIMIT = 20 * 1024 * 1024
START_TIME = time.time()

GOTHIC_MAP = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ"
    "𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷",
)

QUALITY_PRESETS = {
    "480p": ("854", "480", "1100k"),
    "720p": ("1280", "720", "2200k"),
    "1080p": ("1920", "1080", "3800k"),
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
                InlineKeyboardButton(g("2K / 4K / 8K (Coming soon)"), callback_data="q:locked"),
            ],
        ]
    )


def parse_whatsapp_target(raw_input: str) -> dict[str, str] | None:
    text = raw_input.strip()
    if not text:
        return None

    jid_match = re.search(r"(\d+(?:-\d+)?@g\.us)", text)
    if jid_match:
        return {"mode": "info", "jid": jid_match.group(1)}

    invite_match = re.search(r"(?:https?://)?chat\.whatsapp\.com/([A-Za-z0-9]{10,})", text)
    if invite_match:
        return {"mode": "info", "invite_code": invite_match.group(1)}

    return {"mode": "search", "query": text}


def call_bridge(endpoint: str, payload: dict) -> tuple[dict | None, str | None]:
    if not WHATSAPP_BRIDGE_URL:
        return None, "WHATSAPP_BRIDGE_URL is not set on bot service"
    try:
        res = requests.post(
            f"{WHATSAPP_BRIDGE_URL}{endpoint}",
            json=payload,
            timeout=25,
        )
        data = res.json() if res.content else {}
        if res.status_code != 200 or not data.get("ok"):
            return None, data.get("error") or f"Bridge HTTP {res.status_code}"
        return data, None
    except Exception as exc:
        return None, str(exc)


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


def run_ffmpeg_enhance(input_path: str, output_path: str, width: str, height: str, bitrate: str) -> None:
    # Fast preset + threads keeps Render CPU usage predictable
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


async def queue_video_from_url(update: Update, context: ContextTypes.DEFAULT_TYPE, url: str) -> None:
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


async def run_group_lookup(update: Update, context: ContextTypes.DEFAULT_TYPE, raw_query: str) -> None:
    parsed = parse_whatsapp_target(raw_query)
    if not parsed:
        await update.message.reply_text(
            f"✦ {g('Send a WhatsApp group name, invite link, or JID')}.\n{footer()}"
        )
        return

    status = await update.message.reply_text(
        f"⏳ {g('Searching WhatsApp group')}...\n{footer()}"
    )

    if parsed["mode"] == "info":
        payload = {"user_id": str(update.effective_user.id)}
        if "jid" in parsed:
            payload["jid"] = parsed["jid"]
        if "invite_code" in parsed:
            payload["invite_code"] = parsed["invite_code"]

        info, err = await asyncio.to_thread(call_bridge, "/group-info", payload)
        if not info:
            await status.edit_text(
                f"✖ {g('Bridge error')}: {g(str(err or 'Could not fetch group info'))}.\n{footer()}"
            )
            return

        group_name = str(info.get("name") or info.get("subject") or "Unknown Group")
        group_jid = str(info.get("jid") or info.get("id") or "Unknown")
        member_count = info.get("member_count")
        members_display = str(member_count) if member_count is not None else "Unknown"

        await status.edit_text(
            f"◈ {g('Group Name')}: {g(group_name)}\n"
            f"◈ {g('Group JID')}: `{group_jid}`\n"
            f"◈ {g('Members')}: {g(members_display)}\n"
            f"{footer()}",
            parse_mode="Markdown",
        )
        return

    data, err = await asyncio.to_thread(
        call_bridge, "/search-group", {"query": parsed["query"]}
    )
    if not data:
        await status.edit_text(
            f"✖ {g('Bridge error')}: {g(str(err or 'Group search failed'))}.\n{footer()}"
        )
        return

    matches = data.get("matches") or []
    if not matches:
        await status.edit_text(
            f"✖ {g('No matches for')} \"{g(parsed['query'])}\".\n{footer()}"
        )
        return

    lines = [f"◈ {g('Group Matches')} ({len(matches)}):"]
    for item in matches:
        m_name = g(str(item.get("name") or "Unknown Group"))
        m_jid = str(item.get("jid") or "Unknown")
        m_count = item.get("member_count")
        m_members = g(str(m_count)) if m_count is not None else g("Unknown")
        row = f"• {m_name}\n  {g('JID')}: `{m_jid}` | {g('Members')}: {m_members}"
        if item.get("invite_link"):
            row += f"\n  {g('Link')}: {item['invite_link']}"
        lines.append(row)
    lines.append(footer())

    await status.edit_text("\n".join(lines), parse_mode="Markdown")


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    caption = (
        f"✦ {g('Pixup Studio')} ✦\n"
        f"{g('Send a video file or video link (up to 60 MB) to enhance')}\n\n"
        f"◈ {g('Commands')}\n"
        f"• /fetch <url> — {g('Fetch video link to enhance')}\n"
        f"• /pair <phone> — {g('Pair WhatsApp (Chrome / Ubuntu)')}\n"
        f"• /tools <group_name_or_link> — {g('Find WhatsApp group')}\n"
        f"• /wanum <lid|user|phone> — {g('Lookup WhatsApp account')}\n"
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
        f"• /pair <phone>: {g('Pair WhatsApp with an 8-digit code')}\n"
        f"• /tools <group_name_or_link>: {g('Find WhatsApp group by name, link, or JID')}\n"
        f"• /wanum <lid|user|phone>: {g('Check a WhatsApp LID, username, or number')}\n"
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


async def pair_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text(
            f"◈ {g('Usage')}: /pair <phone_with_country_code>\n"
            f"◈ {g('Example')}: /pair 2347012345678\n"
            f"{footer()}"
        )
        return

    phone = re.sub(r"\D", "", context.args[0])
    user_id = update.effective_user.id
    status = await update.message.reply_text(
        f"⏳ {g('Requesting 8-digit pairing code (Chrome / Ubuntu)')}...\n{footer()}"
    )

    data, err = await asyncio.to_thread(
        call_bridge, "/pair", {"user_id": user_id, "phone": phone}
    )
    if not data:
        await status.edit_text(
            f"✖ {g('Bridge connection failed')}: {g(str(err or 'Check WHATSAPP_BRIDGE_URL and bridge service'))}.\n{footer()}"
        )
        return

    if data.get("already_connected"):
        await status.edit_text(
            f"✔ {g('Your WhatsApp is already paired and connected')}.\n{footer()}"
        )
        return

    code = data.get("code", "")
    await status.edit_text(
        f"◈ {g('Your Pairing Code')}: `{code}`\n"
        f"◈ {g('Device')}: {g('Chrome / Ubuntu')}\n\n"
        f"{g('Open WhatsApp - Linked Devices - Link a Device - Link with phone number instead and enter this code')}.\n"
        f"{footer()}",
        parse_mode="Markdown",
    )


async def tools_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip()
    if not query:
        context.user_data["awaiting_group_query"] = True
        await update.message.reply_text(
            f"✦ {g('Send me a group name, invite link, or JID to search')}.\n{footer()}"
        )
        return

    await run_group_lookup(update, context, query)


async def wanum_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw_input = " ".join(context.args).strip()
    if not raw_input:
        await update.message.reply_text(
            f"◈ {g('Usage')}: /wanum <lid|username|phone>\n"
            f"◈ {g('Examples')}:\n"
            f"• {g('LID')}: `99802842968293` {g('or')} `99802842968293@lid`\n"
            f"• {g('User')}: `johndoe` {g('or')} `@johndoe`\n"
            f"• {g('Phone')}: `2347012345678`\n"
            f"{footer()}",
            parse_mode="Markdown",
        )
        return

    status = await update.message.reply_text(
        f"⏳ {g('Checking WhatsApp lookup')}...\n{footer()}"
    )

    data, err = await asyncio.to_thread(
        call_bridge,
        "/check-number",
        {"user_id": str(update.effective_user.id), "query": raw_input},
    )
    if not data:
        await status.edit_text(
            f"✖ {g('Bridge error')}: {g(str(err or 'Ensure WhatsApp is connected'))}.\n{footer()}"
        )
        return

    if data.get("not_in_map"):
        clean_id = re.sub(r"@lid$", "", raw_input, flags=re.IGNORECASE).strip()
        if data.get("kind") == "lid":
            await status.edit_text(
                f"✖ {g('LID')} `{clean_id}` {g('is not in the map yet')}.\n\n"
                f"{g('The bot learns LIDs automatically when it sees messages or group members')}.\n"
                f"{footer()}",
                parse_mode="Markdown",
            )
            return

        await status.edit_text(
            f"✖ {g('User')} `{raw_input}` {g('is not in the map yet')}.\n"
            f"{g('The bot learns users automatically when it sees messages or contacts')}.\n"
            f"{footer()}",
            parse_mode="Markdown",
        )
        return

    if not data.get("exists") and not data.get("found"):
        await status.edit_text(
            f"✖ {g('Not found on WhatsApp')}: `{raw_input}`\n{footer()}",
            parse_mode="Markdown",
        )
        return

    lines = [f"✦ {g('WhatsApp Lookup Result')}"]
    if data.get("phone"):
        lines.append(f"◈ {g('Phone')}: `{data['phone']}`")
    if data.get("lid"):
        lines.append(f"◈ {g('LID')}: `{data['lid']}`")
    if data.get("jid"):
        lines.append(f"◈ {g('JID')}: `{data['jid']}`")
    if data.get("status"):
        lines.append(f"◈ {g('About')}: {g(str(data['status']))}")
    lines.append(footer())

    await status.edit_text("\n".join(lines), parse_mode="Markdown")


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

    if context.user_data.pop("awaiting_group_query", False):
        await run_group_lookup(update, context, msg.text.strip())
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
    app.add_handler(CommandHandler("pair", pair_cmd))
    app.add_handler(CommandHandler("tools", tools_cmd))
    app.add_handler(CommandHandler("wanum", wanum_cmd))
    app.add_handler(CommandHandler("img", img_cmd))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, handle_video))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_message))
    app.add_handler(CallbackQueryHandler(quality_callback, pattern=r"^q:"))

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
