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

BRAND_CREDIT = "⚡ Powered by Regent tech"
COMING_SOON_TIERS = {"2k", "4k", "8k"}

RESOLUTIONS = {
    "360": ("360p", 360),
    "480": ("480p", 480),
    "1080": ("1080p", 1080),
    "2k": ("2K (1440p)", 1440),
    "4k": ("4K (2160p)", 2160),
    "8k": ("8K (4320p)", 4320),
}

IMG_STYLES = {
    "anime": (
        "Anime",
        "authentic 2D Japanese anime screencap, hand-drawn cel shading, crisp dark outlines, vibrant anime colors, expressive anime eyes, no 3D render, no CGI, no photorealistic",
    ),
    "manga": (
        "Manga",
        "authentic Japanese manga page art, 2D black and white ink lineart, screentone shading, sharp anime character design, no 3D, no photorealistic",
    ),
    "cinematic": (
        "Cinematic",
        "cinematic film still, dramatic rim lighting, shallow depth of field, rich color grading, 85mm lens",
    ),
    "cyberpunk": (
        "Cyberpunk",
        "2D anime cyberpunk aesthetic, neon night glow, futuristic city details, crisp anime lineart, no 3D plastic look",
    ),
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


def g(text: str) -> str:
    return text.translate(GOTHIC_MAP)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(g("Pixup bot is alive").encode("utf-8"))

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
            await msg.edit_text(f"{g(label)}  {dots[i % len(dots)]}")
        except Exception:
            pass
        i += 1
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=0.5)
        except asyncio.TimeoutError:
            continue


def main_menu_text(first_name: str) -> str:
    return (
        "╔══════════════════════════════╗\n"
        f"        ✦  {g('PIXUP STUDIO')}  ✦\n"
        "╚══════════════════════════════╝\n\n"
        f"{g(f'Welcome, {first_name} — ready to create.')}\n"
        f"{g('Media Fetcher · 2D Anime AI · Name Tags · 360p–1080p Upscale')}\n\n"
        f"▸ /get <link> — {g('Download video cleanly')}\n"
        f"▸ /audio <link> — {g('Extract high-clarity MP3')}\n"
        f"▸ /enhance — {g('Upscale an uploaded video')}\n"
        f"▸ /img <prompt> — {g('Generate artwork (or: generate img of ...)')}\n"
        f"▸ /tag <name> — {g('Craft custom name tags')}\n"
        f"▸ /status — {g('Live uptime & system health')}\n"
        f"▸ /help & /about — {g('Quick guide & info')}\n\n"
        f"{BRAND_CREDIT}"
    )


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"📥 {g('Fetch')}", callback_data="menu|get"),
            InlineKeyboardButton(f"🎧 {g('MP3')}", callback_data="menu|audio"),
            InlineKeyboardButton(f"✨ {g('Enhance')}", callback_data="menu|enhance"),
        ],
        [
            InlineKeyboardButton(f"🎨 {g('AI Image')}", callback_data="menu|img"),
            InlineKeyboardButton(f"🏷️ {g('Tag Gen')}", callback_data="menu|tag"),
            InlineKeyboardButton(f"📡 {g('Status')}", callback_data="menu|status"),
        ],
        [
            InlineKeyboardButton(f"📖 {g('Help')}", callback_data="menu|help"),
            InlineKeyboardButton(f"⚙️ {g('About')}", callback_data="menu|about"),
        ],
    ])


async def post_init(application: Application):
    commands = [
        BotCommand("start", g("Open Pixup dashboard")),
        BotCommand("get", g("Fetch video from link")),
        BotCommand("audio", g("Extract MP3 from link")),
        BotCommand("enhance", g("Upscale uploaded video")),
        BotCommand("img", g("Generate AI image")),
        BotCommand("tag", g("Generate stylish name tags")),
        BotCommand("status", g("Check bot uptime & status")),
        BotCommand("help", g("Show help guide")),
        BotCommand("about", g("About Pixup")),
    ]
    try:
        await application.bot.set_my_commands(commands)
    except Exception as e:
        logger.warning("Command sync warning: %s", e)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    first_name = update.effective_user.first_name or "Creator"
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
        f"📖 {g('PIXUP QUICK GUIDE')}\n\n"
        f"• /get <link> — {g('Download video from supported links')}\n"
        f"• /audio <link> — {g('Extract MP3 audio track')}\n"
        f"• {g('Upload video + /enhance — Upscale up to 1080p (2K–8K coming soon)')}\n"
        f"• /img Tanjiro  {g('or')}  generate img of Tanjiro\n"
        f"• /tag Kira  {g('or')}  make tag for Kira\n\n"
        f"{BRAND_CREDIT}"
    )


async def about_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"⚙️ {g('ABOUT PIXUP')}\n"
        f"• {g('Stack: Python · FFmpeg · yt-dlp · Anime AI · Tag Engine')}\n"
        f"• {BRAND_CREDIT}"
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    elapsed = datetime.now(timezone.utc) - BOT_START_TIME
    hrs, rem = divmod(int(elapsed.total_seconds() // 60), 60)
    await update.message.reply_text(
        f"📡 {g('PIXUP SYSTEM STATUS')}\n"
        f"• {g('State: Online & Active')}\n"
        f"• {g(f'Uptime: {hrs}h {rem}m')}\n"
        f"• {g('Banner: Configured' if START_IMAGE_URL else 'Banner: Default')}\n"
        f"• {g('AI Key: Configured' if POLLINATIONS_API_KEY else 'AI Key: Public')}\n"
        f"• {BRAND_CREDIT}"
    )


def build_name_tags(name: str, style_key: str) -> list[str]:
    clean = " ".join(name.strip().split())
    sc = clean.translate(SMALL_CAPS)
    gt = g(clean)
    pools = {
        "gothic": [f"† {gt} †", f"『{gt}』✞", f"⚔️ {gt} ✞", f"{g('Shadow')} {gt}", f"✦ {gt} ✦"],
        "crown": [f"👑 {g(clean)}", f"♛ {sc} ♛", f"『👑』{g(clean)}", f"♔ {g(clean)} ♔", f"✦ 👑 {sc} ✦"],
        "cyber": [f"⚡ {sc} // 01", f"『{sc}』⚡", f"◈ {g(clean)} ◈", f"⟦{sc}⟧", f"⚡ {g(clean)} ⚡"],
        "minimal": [f"{sc}", f"• {sc} •", f"「{sc}」", f"{g(clean)} ✦", f"『{g(clean)}』"],
    }
    items = pools.get(style_key, pools["gothic"]).copy()
    random.shuffle(items)
    return items


def build_tag_keyboard(user_id: int, style_key: str) -> InlineKeyboardMarkup:
    r1 = [
        InlineKeyboardButton(
            f"{'✓ ' if k == style_key else ''}{g(lbl)}",
            callback_data=f"tagstyle|{k}|{user_id}",
        )
        for k, lbl in list(TAG_STYLES.items())[:2]
    ]
    r2 = [
        InlineKeyboardButton(
            f"{'✓ ' if k == style_key else ''}{g(lbl)}",
            callback_data=f"tagstyle|{k}|{user_id}",
        )
        for k, lbl in list(TAG_STYLES.items())[2:]
    ]
    return InlineKeyboardMarkup([
        r1,
        r2,
        [InlineKeyboardButton(f"🎲 {g('Reroll')}", callback_data=f"tagroll|{user_id}")],
    ])


def render_tag_card(name: str, style_key: str) -> str:
    tags = "\n".join(f"• {t}" for t in build_name_tags(name, style_key))
    style_label = g(TAG_STYLES.get(style_key, "Gothic"))
    return (
        f"🏷️ {g('PIXUP TAG STUDIO')} ({style_label})\n"
        f"• {g('Name')}: {g(name)}\n\n"
        f"{tags}\n\n"
        f"{BRAND_CREDIT}"
    )


async def prompt_tag_options(update: Update, raw_name: str):
    uid = update.effective_user.id
    clean = raw_name.strip()
    if not clean:
        await update.message.reply_text(f"🏷️ {g('Usage: /tag Kira  or  make tag for Kira')}")
        return
    pending_tag_names[uid] = {"name": clean, "style": "gothic"}
    await update.message.reply_text(
        render_tag_card(clean, "gothic"),
        reply_markup=build_tag_keyboard(uid, "gothic"),
    )


async def tag_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await prompt_tag_options(update, " ".join(context.args) if context.args else "")


async def tag_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split("|")
    owner_id = int(parts[-1])
    if query.from_user.id != owner_id:
        await query.answer(g("Not your menu."), show_alert=True)
        return
    state = pending_tag_names.get(owner_id)
    if not state:
        await query.edit_message_text(f"⚠️ {g('Tag session expired. Send /tag <name>.')}")
        return
    if parts[0] == "tagstyle":
        state["style"] = parts[1]
    try:
        await query.edit_message_text(
            render_tag_card(state["name"], state["style"]),
            reply_markup=build_tag_keyboard(owner_id, state["style"]),
        )
    except Exception:
        pass


def build_img_keyboard(user_id: int, style_key: str, qual_key: str) -> InlineKeyboardMarkup:
    s_row1 = [
        InlineKeyboardButton(
            f"{'✓ ' if k == style_key else ''}{g(v[0])}",
            callback_data=f"imgstyle|{k}|{user_id}",
        )
        for k, v in list(IMG_STYLES.items())[:2]
    ]
    s_row2 = [
        InlineKeyboardButton(
            f"{'✓ ' if k == style_key else ''}{g(v[0])}",
            callback_data=f"imgstyle|{k}|{user_id}",
        )
        for k, v in list(IMG_STYLES.items())[2:]
    ]
    q_row = [
        InlineKeyboardButton(
            f"{'✓ ' if k == qual_key else ''}{g(v[0].split()[0])}",
            callback_data=f"imgqual|{k}|{user_id}",
        )
        for k, v in IMG_QUALITIES.items()
    ]
    return InlineKeyboardMarkup([
        s_row1,
        s_row2,
        q_row,
        [InlineKeyboardButton(f"🚀 {g('Generate')}", callback_data=f"imgrun|{user_id}")],
    ])


async def prompt_image_options(update: Update, prompt_text: str):
    uid = update.effective_user.id
    clean = prompt_text.strip()
    if not clean:
        await update.message.reply_text(f"🎨 {g('Usage: /img Tanjiro  or  generate img of Tanjiro')}")
        return
    pending_img_prompts[uid] = {"prompt": clean, "style": "anime", "quality": "hd"}
    await update.message.reply_text(
        f"🎨 {g('Prompt')}: {g(clean)}\n• {g('Style')}: {g('Anime')}\n• {g('Quality')}: {g('HD')}",
        reply_markup=build_img_keyboard(uid, "anime", "hd"),
    )


async def img_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await prompt_image_options(update, " ".join(context.args) if context.args else "")


def generate_image_bytes(prompt: str, style_key: str, quality_key: str) -> bytes:
    _, style_desc = IMG_STYLES.get(style_key, IMG_STYLES["anime"])
    _, width, height = IMG_QUALITIES.get(quality_key, IMG_QUALITIES["hd"])
    encoded = quote(f"{prompt}, {style_desc}")
    headers = {"Authorization": f"Bearer {POLLINATIONS_API_KEY}"} if POLLINATIONS_API_KEY else {}
    urls = [
        f"https://gen.pollinations.ai/image/{encoded}?width={width}&height={height}&nologo=true&nofeed=true",
        f"https://image.pollinations.ai/prompt/{encoded}?width={width}&height={height}&nologo=true&nofeed=true",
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
        await query.answer(g("Not your menu."), show_alert=True)
        return
    state = pending_img_prompts.get(owner_id)
    if not state:
        await query.edit_message_text(f"⚠️ {g('Prompt expired. Send /img <prompt>.')}")
        return
    if parts[0] == "imgstyle":
        state["style"] = parts[1]
    elif parts[0] == "imgqual":
        state["quality"] = parts[1]
    elif parts[0] == "imgrun":
        stop_event = asyncio.Event()
        task = asyncio.create_task(animate_msg(query.message, "🎨 Rendering artwork", stop_event))
        img_path = os.path.join(WORK_DIR, f"img_{owner_id}_{query.id}.jpg")
        try:
            loop = asyncio.get_running_loop()
            data = await loop.run_in_executor(
                None,
                generate_image_bytes,
                state["prompt"],
                state["style"],
                state["quality"],
            )
            with open(img_path, "wb") as f:
                f.write(data)
            style_name = g(IMG_STYLES[state["style"]][0])
            qual_name = g(IMG_QUALITIES[state["quality"]][0])
            with open(img_path, "rb") as pf:
                await query.message.reply_photo(
                    photo=pf,
                    caption=(
                        f"🎨 {g(state['prompt'])}\n"
                        f"• {style_name} | {qual_name}\n"
                        f"{BRAND_CREDIT}"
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
            await query.edit_message_text(f"❌ {g('Image failed')}: {g(str(e)[:180])}")
        finally:
            if os.path.exists(img_path):
                os.remove(img_path)
        return

    await query.edit_message_text(
        f"🎨 {g('Prompt')}: {g(state['prompt'])}\n"
        f"• {g('Style')}: {g(IMG_STYLES[state['style']][0])}\n"
        f"• {g('Quality')}: {g(IMG_QUALITIES[state['quality']][0])}",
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
        await update.message.reply_text(f"📥 {g('Usage: /get <video_link>')}")
        return
    msg = await update.message.reply_text(f"📥 {g('Fetching video...')}")
    stop = asyncio.Event()
    task = asyncio.create_task(animate_msg(msg, "📥 Fetching video", stop))
    fp = None
    try:
        fp = await asyncio.get_running_loop().run_in_executor(
            None,
            fetch_media,
            m.group(0),
            str(update.message.message_id),
            False,
        )
        with open(fp, "rb") as v:
            await update.message.reply_video(
                video=v,
                caption=f"📥 {g('Pixup Media')}\n{BRAND_CREDIT}",
                supports_streaming=True,
                read_timeout=300,
                write_timeout=300,
            )
        stop.set()
        await task
        await msg.delete()
    except Exception as e:
        stop.set()
        await task
        await msg.edit_text(f"❌ {g('Fetch failed')}: {g(str(e)[:180])}")
    finally:
        if fp and os.path.exists(fp):
            os.remove(fp)


async def audio_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    m = URL_REGEX.search(" ".join(context.args) if context.args else "")
    if not m:
        await update.message.reply_text(f"🎧 {g('Usage: /audio <video_link>')}")
        return
    msg = await update.message.reply_text(f"🎧 {g('Extracting audio...')}")
    stop = asyncio.Event()
    task = asyncio.create_task(animate_msg(msg, "🎧 Extracting audio", stop))
    fp = None
    try:
        fp = await asyncio.get_running_loop().run_in_executor(
            None,
            fetch_media,
            m.group(0),
            str(update.message.message_id),
            True,
        )
        with open(fp, "rb") as a:
            await update.message.reply_audio(
                audio=a,
                caption=f"🎧 {g('Pixup Audio')}\n{BRAND_CREDIT}",
                read_timeout=300,
                write_timeout=300,
            )
        stop.set()
        await task
        await msg.delete()
    except Exception as e:
        stop.set()
        await task
        await msg.edit_text(f"❌ {g('Extraction failed')}: {g(str(e)[:180])}")
    finally:
        if fp and os.path.exists(fp):
            os.remove(fp)


def quality_keyboard(user_id: int) -> InlineKeyboardMarkup:
    row1 = [
        InlineKeyboardButton(g("360p"), callback_data=f"enh|360|{user_id}"),
        InlineKeyboardButton(g("480p"), callback_data=f"enh|480|{user_id}"),
        InlineKeyboardButton(g("1080p"), callback_data=f"enh|1080|{user_id}"),
    ]
    row2 = [
        InlineKeyboardButton(g("2K · Soon"), callback_data=f"enh|2k|{user_id}"),
        InlineKeyboardButton(g("4K · Soon"), callback_data=f"enh|4k|{user_id}"),
        InlineKeyboardButton(g("8K · Soon"), callback_data=f"enh|8k|{user_id}"),
    ]
    return InlineKeyboardMarkup([row1, row2])


async def enhance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if update.message.reply_to_message:
        rep = update.message.reply_to_message.video or update.message.reply_to_message.document
        if rep:
            user_videos[uid] = rep.file_id
    if uid not in user_videos:
        await update.message.reply_text(f"📤 {g('Upload a video first, then send /enhance.')}")
        return
    await update.message.reply_text(f"✨ {g('Select target quality:')}", reply_markup=quality_keyboard(uid))


async def handle_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    vid = update.message.video or update.message.document
    if not vid:
        return
    user_videos[uid] = vid.file_id
    if "enhance" in (update.message.caption or "").lower():
        await update.message.reply_text(f"✨ {g('Select target quality:')}", reply_markup=quality_keyboard(uid))
    else:
        await update.message.reply_text(f"✅ {g('Video ready. Send /enhance to upscale.')}")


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
        "18" if target_height >= 1080 else "21",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "copy",
        output_path,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    _, act = q.data.split("|", 1)
    uid = q.from_user.id
    hints = {
        "get": f"📥 {g('Send /get <video_link>')}",
        "audio": f"🎧 {g('Send /audio <video_link>')}",
        "img": f"🎨 {g('Send /img Tanjiro  or  generate img of Tanjiro')}",
        "tag": f"🏷️ {g('Send /tag Kira  or  make tag for Kira')}",
        "help": f"📖 {g('Commands: /get, /audio, /enhance, /img, /tag, /status, /about')}",
        "about": f"⚙️ {g('Pixup Studio')}\n{BRAND_CREDIT}",
    }
    if act == "enhance":
        if uid not in user_videos:
            await q.message.reply_text(f"📤 {g('Upload a video first, then tap /enhance.')}")
        else:
            await q.message.reply_text(
                f"✨ {g('Select target quality:')}",
                reply_markup=quality_keyboard(uid),
            )
    elif act == "status":
        await status_cmd(update, context)
    else:
        await q.message.reply_text(hints.get(act, f"⚙️ {g('Pixup Studio')}\n{BRAND_CREDIT}"))


async def enhance_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    _, res_key, owner_str = q.data.split("|")
    owner_id = int(owner_str)
    if q.from_user.id != owner_id:
        await q.answer(g("Not your menu."), show_alert=True)
        return

    if res_key in COMING_SOON_TIERS:
        label = RESOLUTIONS[res_key][0]
        await q.answer(g(f"{label} upscaling — Coming soon!"), show_alert=True)
        return

    await q.answer()
    fid = user_videos.get(owner_id)
    if not fid:
        await q.edit_message_text(f"⚠️ {g('Session expired. Upload the video again.')}")
        return

    label, target_h = RESOLUTIONS[res_key]
    stop = asyncio.Event()
    task = asyncio.create_task(animate_msg(q.message, "✨ Upscaling video", stop))
    in_p = os.path.join(WORK_DIR, f"in_{owner_id}_{q.id}.mp4")
    out_p = os.path.join(WORK_DIR, f"out_{owner_id}_{q.id}_{res_key}.mp4")
    try:
        tgf = await context.bot.get_file(fid)
        await tgf.download_to_drive(in_p)
        await asyncio.get_running_loop().run_in_executor(None, enhance_video, in_p, out_p, target_h)
        orig_kb = os.path.getsize(in_p) // 1024
        new_kb = os.path.getsize(out_p) // 1024
        cap = (
            f"✨ {g(f'ENHANCED ({label})')}\n"
            f"• {g(f'Original: {orig_kb} KB → New: {new_kb} KB')}\n"
            f"{BRAND_CREDIT}"
        )
        with open(out_p, "rb") as f:
            await q.message.reply_video(
                video=f,
                caption=cap,
                supports_streaming=True,
                read_timeout=300,
                write_timeout=300,
            )
        stop.set()
        await task
        await q.delete_message()
    except Exception as e:
        stop.set()
        await task
        await q.edit_message_text(f"❌ {g('Enhance failed')}: {g(str(e)[:180])}")
    finally:
        for p in (in_p, out_p):
            if os.path.exists(p):
                os.remove(p)


def main():
    start_background_port_server(PORT)
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    for cmd, fn in [
        ("start", start),
        ("get", get_cmd),
        ("audio", audio_cmd),
        ("enhance", enhance_cmd),
        ("img", img_cmd),
        ("tag", tag_cmd),
        ("status", status_cmd),
        ("help", help_cmd),
        ("about", about_cmd),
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
