import { Boom } from "@hapi/boom";
import makeWASocket, {
  DisconnectReason,
  fetchLatestBaileysVersion,
  useMultiFileAuthState,
} from "@whiskeysockets/baileys";
import express from "express";
import fs from "fs";
import path from "path";
import pino from "pino";

const PORT = Number(process.env.PORT || 3001);
const SESSIONS_ROOT = process.env.AUTH_DIR || "./sessions";

fs.mkdirSync(SESSIONS_ROOT, { recursive: true });

const app = express();
app.use(express.json());

// Map<string, { sock: any, connected: boolean }>
const sessions = new Map();

async function getOrCreateSession(userId, phoneForPairing = null) {
  const key = String(userId);
  const existing = sessions.get(key);

  if (existing && existing.connected && !phoneForPairing) {
    return existing;
  }

  const sessionDir = path.join(SESSIONS_ROOT, key);
  fs.mkdirSync(sessionDir, { recursive: true });

  const { state, saveCreds } = await useMultiFileAuthState(sessionDir);
  const { version } = await fetchLatestBaileysVersion();

  const sock = makeWASocket({
    version,
    logger: pino({ level: "silent" }),
    auth: state,
    browser: ["Ubuntu", "Chrome", "20.0.04"],
  });

  const entry = { sock, connected: false };
  sessions.set(key, entry);

  sock.ev.on("creds.update", saveCreds);

  sock.ev.on("connection.update", ({ connection, lastDisconnect }) => {
    if (connection === "open") {
      entry.connected = true;
      console.log(`[${key}] WhatsApp connected`);
    } else if (connection === "close") {
      entry.connected = false;
      const statusCode =
        lastDisconnect?.error instanceof Boom
          ? lastDisconnect.error.output?.statusCode
          : lastDisconnect?.error?.output?.statusCode;

      if (statusCode === DisconnectReason.loggedOut) {
        sessions.delete(key);
        fs.rmSync(sessionDir, { recursive: true, force: true });
        console.log(`[${key}] Logged out, session cleared`);
      } else {
        console.log(`[${key}] Disconnected (${statusCode}), reconnecting...`);
        setTimeout(() => getOrCreateSession(key), 2000);
      }
    }
  });

  if (phoneForPairing && !state.creds.registered) {
    await new Promise((r) => setTimeout(r, 2500));
    const cleanPhone = String(phoneForPairing).replace(/\D/g, "");
    const code = await sock.requestPairingCode(cleanPhone);
    return { ...entry, pairingCode: code };
  }

  return entry;
}

// Restore any existing saved sessions on boot
for (const folder of fs.readdirSync(SESSIONS_ROOT)) {
  const fullPath = path.join(SESSIONS_ROOT, folder);
  if (fs.statSync(fullPath).isDirectory()) {
    getOrCreateSession(folder).catch((err) =>
      console.error(`Failed to restore ${folder}:`, err?.message || err)
    );
  }
}

app.get("/", (_req, res) => {
  res.status(200).send("OK");
});

// Pair a specific Telegram user's WhatsApp number
app.post("/pair", async (req, res) => {
  const { user_id, phone } = req.body || {};
  if (!user_id || !phone) {
    return res.status(400).json({ ok: false, error: "user_id and phone required" });
  }

  const cleanPhone = String(phone).replace(/\D/g, "");
  if (cleanPhone.length < 8) {
    return res.status(400).json({ ok: false, error: "Invalid phone number with country code" });
  }

  try {
    const result = await getOrCreateSession(user_id, cleanPhone);
    if (result.connected) {
      return res.json({ ok: true, already_connected: true });
    }
    return res.json({ ok: true, code: result.pairingCode });
  } catch (err) {
    return res.status(500).json({ ok: false, error: err?.message || "Pairing failed" });
  }
});

// Lookup group JID, name, and member count using the caller's session (or any active session)
app.post("/group-info", async (req, res) => {
  const { user_id, invite_code, jid } = req.body || {};

  let active = user_id ? sessions.get(String(user_id)) : null;
  if (!active || !active.connected) {
    active = [...sessions.values()].find((s) => s.connected) || null;
  }

  if (!active || !active.connected) {
    return res.status(503).json({
      ok: false,
      error: "No connected WhatsApp session. Pair first with /pair <phone>.",
    });
  }

  try {
    if (jid) {
      const meta = await active.sock.groupMetadata(jid);
      const count =
        meta.size ??
        (Array.isArray(meta.participants) ? meta.participants.length : null);

      return res.json({
        ok: true,
        name: meta.subject || "Unknown Group",
        jid: meta.id || jid,
        member_count: count,
      });
    }

    if (invite_code) {
      const info = await active.sock.groupGetInviteInfo(invite_code);
      const count =
        info.size ??
        (Array.isArray(info.participants) ? info.participants.length : null);

      return res.json({
        ok: true,
        name: info.subject || "Unknown Group",
        jid: info.id || "Unknown",
        member_count: count,
      });
    }

    return res.status(400).json({ ok: false, error: "Provide invite_code or jid" });
  } catch (err) {
    return res.status(500).json({ ok: false, error: err?.message || "Group lookup failed" });
  }
});

app.listen(PORT, () => {
  console.log(`Multi-user WhatsApp bridge listening on port ${PORT}`);
});
      
