import asyncio
import os
import re
import requests
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

WHATSAPP_BRIDGE_URL = os.environ.get("WHATSAPP_BRIDGE_URL", "").strip().rstrip("/")

GOTHIC_MAP = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ"
    "𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷",
)


def g(text: str) -> str:
    return text.translate(GOTHIC_MAP)


def footer() -> str:
    return "brought to u by REGENT_TECH"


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


def parse_whatsapp_target(raw_input: str) -> dict[str, str] | None:
    text = raw_input.strip()
    if not text:
        return None

    jid_match = re.search(r"(\d+(?:-\d+)?@g\.us)", text)
    if jid_match:
        return {"mode": "info", "jid": jid_match.group(1)}

    invite_match = re.search(
        r"(?:https?://)?chat\.whatsapp\.com/([A-Za-z0-9]{10,})", text
    )
    if invite_match:
        return {"mode": "info", "invite_code": invite_match.group(1)}

    return {"mode": "search", "query": text}


def tools_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(g("Group Search (/wafind)"), callback_data="wt:wafind"),
                InlineKeyboardButton(g("JID / Link (/jid)"), callback_data="wt:jid"),
            ],
            [
                InlineKeyboardButton(g("Num / LID (/wanum)"), callback_data="wt:wanum"),
                InlineKeyboardButton(g("Pair Bot (/pair)"), callback_data="wt:pair"),
            ],
        ]
    )


async def tools_menu_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (
        f"✦ {g('REGENT_TECH WhatsApp Tools')} ✦\n"
        f"{g('Select a tool below or run its command directly')}:\n\n"
        f"• /wafind <group_name> — {g('Find all matching groups across sessions')}\n"
        f"• /jid <link_or_jid> — {g('Extract group JID, name & member count')}\n"
        f"• /wanum <lid|user|phone> — {g('Resolve LID, username or phone number')}\n"
        f"• /pair <phone> — {g('Link WhatsApp via 8-digit code')}\n\n"
        f"{footer()}"
    )
    await update.message.reply_text(text, reply_markup=tools_menu_keyboard())


async def tools_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    action = (query.data or "").split(":", 1)[-1]

    if action == "wafind":
        context.user_data["wa_awaiting"] = "wafind"
        await query.message.reply_text(
            f"◈ {g('Send the WhatsApp group name to search')}:\n{footer()}"
        )
    elif action == "jid":
        context.user_data["wa_awaiting"] = "jid"
        await query.message.reply_text(
            f"◈ {g('Send a WhatsApp invite link (chat.whatsapp.com/...) or group JID')}:\n{footer()}"
        )
    elif action == "wanum":
        context.user_data["wa_awaiting"] = "wanum"
        await query.message.reply_text(
            f"◈ {g('Send a LID, @username, or phone number (with country code)')}:\n{footer()}"
        )
    elif action == "pair":
        await query.message.reply_text(
            f"◈ {g('Usage')}: /pair <phone_with_country_code>\n"
            f"◈ {g('Example')}: /pair 2347012345678\n"
            f"{footer()}"
        )


async def execute_group_search(update: Update, raw_query: str) -> None:
    status = await update.message.reply_text(
        f"⏳ {g('Searching WhatsApp groups')}...\n{footer()}"
    )
    data, err = await asyncio.to_thread(
        call_bridge, "/search-group", {"query": raw_query.strip()}
    )
    if not data:
        await status.edit_text(
            f"✖ {g('Bridge error')}: {g(str(err or 'Group search failed'))}.\n{footer()}"
        )
        return

    matches = data.get("matches") or []
    if not matches:
        await status.edit_text(
            f"✖ {g('No matches for')} \"{g(raw_query.strip())}\".\n{footer()}"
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


async def execute_jid_lookup(update: Update, raw_query: str) -> None:
    parsed = parse_whatsapp_target(raw_query)
    if not parsed or parsed["mode"] != "info":
        await update.message.reply_text(
            f"✖ {g('Send a valid invite link (https://chat.whatsapp.com/...) or @g.us JID')}.\n{footer()}"
        )
        return

    status = await update.message.reply_text(
        f"⏳ {g('Fetching group JID & metadata')}...\n{footer()}"
    )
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


async def execute_wanum_lookup(update: Update, raw_input: str) -> None:
    status = await update.message.reply_text(
        f"⏳ {g('Checking WhatsApp lookup')}...\n{footer()}"
    )
    data, err = await asyncio.to_thread(
        call_bridge,
        "/check-number",
        {"user_id": str(update.effective_user.id), "query": raw_input.strip()},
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


async def wafind_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip()
    if not query:
        context.user_data["wa_awaiting"] = "wafind"
        await update.message.reply_text(
            f"◈ {g('Send the WhatsApp group name to search')}:\n{footer()}"
        )
        return
    await execute_group_search(update, query)


async def jid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip()
    if not query:
        context.user_data["wa_awaiting"] = "jid"
        await update.message.reply_text(
            f"◈ {g('Send a WhatsApp invite link or @g.us JID')}:\n{footer()}"
        )
        return
    await execute_jid_lookup(update, query)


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
    await execute_wanum_lookup(update, raw_input)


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
            f"✖ {g('Bridge connection failed')}: {g(str(err or 'Check WHATSAPP_BRIDGE_URL'))}.\n{footer()}"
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


async def handle_wa_pending_text(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> bool:
    """Returns True if the text message was consumed by a pending WhatsApp tool."""
    mode = context.user_data.pop("wa_awaiting", None)
    if not mode:
        return False

    text = update.effective_message.text.strip()
    if mode == "wafind":
        await execute_group_search(update, text)
    elif mode == "jid":
        await execute_jid_lookup(update, text)
    elif mode == "wanum":
        await execute_wanum_lookup(update, text)
    return True


def register_wa_tools(app: Application) -> None:
    app.add_handler(CommandHandler("tools", tools_menu_cmd))
    app.add_handler(CommandHandler("wafind", wafind_cmd))
    app.add_handler(CommandHandler("jid", jid_cmd))
    app.add_handler(CommandHandler("wanum", wanum_cmd))
    app.add_handler(CommandHandler("pair", pair_cmd))
    app.add_handler(CallbackQueryHandler(tools_callback, pattern=r"^wt:"))
  
