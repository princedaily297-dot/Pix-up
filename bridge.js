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
const MAP_FILE = process.env.LID_MAP_FILE || "./lid_map.json";

fs.mkdirSync(SESSIONS_ROOT, { recursive: true });

const app = express();
app.use(express.json());

const sessions = new Map();

// In-memory + disk-backed maps for LID <-> JID/Phone and username/name lookups
const lidToPhone = new Map();
const phoneToLid = new Map();
const nameToRecord = new Map();

function loadPersistedMap() {
  try {
    if (!fs.existsSync(MAP_FILE)) return;
    const raw = JSON.parse(fs.readFileSync(MAP_FILE, "utf8"));
    for (const [lid, phone] of Object.entries(raw.lidToPhone || {})) {
      lidToPhone.set(String(lid), String(phone));
      phoneToLid.set(String(phone), String(lid));
    }
    for (const [k, rec] of Object.entries(raw.nameToRecord || {})) {
      nameToRecord.set(String(k), rec);
    }
  } catch (err) {
    console.error("Failed loading LID map:", err?.message || err);
  }
}

function savePersistedMap() {
  try {
    const payload = {
      lidToPhone: Object.fromEntries(lidToPhone.entries()),
      nameToRecord: Object.fromEntries(nameToRecord.entries()),
    };
    fs.writeFileSync(MAP_FILE, JSON.stringify(payload, null, 2));
  } catch (err) {
    console.error("Failed saving LID map:", err?.message || err);
  }
}

function recordIdentity({ lid, phone, jid, username, pushName }) {
  const cleanLid = lid ? String(lid).replace(/@lid$/i, "").replace(/\D/g, "") : "";
  const cleanPhone = phone
    ? String(phone).replace(/@s\.whatsapp\.net$/i, "").replace(/\D/g, "")
    : jid && String(jid).endsWith("@s.whatsapp.net")
      ? String(jid).replace(/@s\.whatsapp\.net$/i, "").replace(/\D/g, "")
      : "";

  let changed = false;
  if (cleanLid && cleanPhone) {
    if (lidToPhone.get(cleanLid) !== cleanPhone) {
      lidToPhone.set(cleanLid, cleanPhone);
      phoneToLid.set(cleanPhone, cleanLid);
      changed = true;
    }
  }

  const resolvedJid =
    jid ||
    (cleanPhone ? `${cleanPhone}@s.whatsapp.net` : cleanLid ? `${cleanLid}@lid` : null);

  const candidates = [username, pushName].filter(Boolean);
  for (const rawName of candidates) {
    const key = String(rawName).trim().toLowerCase().replace(/^@+/, "");
    if (!key) continue;
    const existing = nameToRecord.get(key) || {};
    const next = {
      phone: cleanPhone || existing.phone || null,
      lid: cleanLid || existing.lid || null,
      jid: resolvedJid || existing.jid || null,
      label: rawName,
    };
    if (JSON.stringify(existing) !== JSON.stringify(next)) {
      nameToRecord.set(key, next);
      changed = true;
    }
  }

  if (changed) {
    savePersistedMap();
  }
}

function attachIdentityListeners(sock) {
  sock.ev.on("messages.upsert", ({ messages }) => {
    for (const m of messages || []) {
      const k = m.key || {};
      const participant = k.participant || "";
      const remoteJid = k.remoteJid || "";
      const sender = participant || (!remoteJid.endsWith("@g.us") ? remoteJid : "");
      if (sender.endsWith("@lid")) {
        recordIdentity({
          lid: sender,
          phone: k.participantPn || k.senderPn || null,
          pushName: m.pushName || null,
        });
      } else if (sender.endsWith("@s.whatsapp.net")) {
        recordIdentity({
          phone: sender,
          jid: sender,
          pushName: m.pushName || null,
        });
      }
    }
  });

  sock.ev.on("group-participants.update", ({ participants }) => {
    for (const p of participants || []) {
      if (typeof p === "string") {
        if (p.endsWith("@lid")) recordIdentity({ lid: p });
        if (p.endsWith("@s.whatsapp.net")) recordIdentity({ phone: p, jid: p });
      } else if (p && typeof p === "object") {
        recordIdentity({
          lid: p.id?.endsWith?.("@lid") ? p.id : p.lid,
          phone: p.phoneNumber || (p.id?.endsWith?.("@s.whatsapp.net") ? p.id : null),
          jid: p.id || null,
        });
      }
    }
  });

  sock.ev.on("contacts.upsert", (contacts) => {
    for (const c of contacts || []) {
      recordIdentity({
        lid: c.lid || (c.id?.endsWith?.("@lid") ? c.id : null),
        phone: c.phoneNumber || (c.id?.endsWith?.("@s.whatsapp.net") ? c.id : null),
        jid: c.id || null,
        username: c.username || null,
        pushName: c.notify || c.name || null,
      });
    }
  });
}

async function harvestGroupParticipants(sock) {
  try {
    const groupsObj = await sock.groupFetchAllParticipating();
    for (const gr of Object.values(groupsObj || {})) {
      for (const part of gr.participants || []) {
        recordIdentity({
          lid: part.lid || (part.id?.endsWith?.("@lid") ? part.id : null),
          phone:
            part.phoneNumber ||
            (part.id?.endsWith?.("@s.whatsapp.net") ? part.id : null),
          jid: part.id || null,
        });
      }
    }
  } catch {
    // Ignore transient harvest failures
  }
}

function getAllConnectedSessions() {
  return [...sessions.values()].filter((s) => s.connected);
}

function getSession(userId) {
  let active = userId ? sessions.get(String(userId)) : null;
  if (!active || !active.connected) {
    active = getAllConnectedSessions()[0] || null;
  }
  return active && active.connected ? active : null;
}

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
  attachIdentityListeners(sock);

  sock.ev.on("creds.update", saveCreds);

  sock.ev.on("connection.update", ({ connection, lastDisconnect }) => {
    if (connection === "open") {
      entry.connected = true;
      console.log(`[${key}] WhatsApp connected`);
      harvestGroupParticipants(sock);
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

loadPersistedMap();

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

app.post("/group-info", async (req, res) => {
  const { user_id, invite_code, jid } = req.body || {};
  const active = getSession(user_id);

  if (!active) {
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

app.post("/search-group", async (req, res) => {
  const { query } = req.body || {};
  const connected = getAllConnectedSessions();

  if (connected.length === 0) {
    return res.status(503).json({
      ok: false,
      error: "Bridge has no active WhatsApp session yet",
    });
  }

  const needle = String(query || "").trim().toLowerCase();
  if (!needle) {
    return res.status(400).json({ ok: false, error: "Group name query required" });
  }

  try {
    const byJid = new Map();

    for (const entry of connected) {
      try {
        const groupsObj = await entry.sock.groupFetchAllParticipating();
        for (const gr of Object.values(groupsObj || {})) {
          const subject = String(gr.subject || "");
          if (subject.toLowerCase().includes(needle) && gr.id && !byJid.has(gr.id)) {
            let inviteLink = null;
            try {
              const code = await entry.sock.groupInviteCode(gr.id);
              if (code) inviteLink = `https://chat.whatsapp.com/${code}`;
            } catch {
              inviteLink = null;
            }

            byJid.set(gr.id, {
              name: subject || "Unknown Group",
              jid: gr.id,
              member_count:
                gr.size ??
                (Array.isArray(gr.participants) ? gr.participants.length : null),
              invite_link: inviteLink,
            });
          }
        }
      } catch (err) {
        console.error("Session group scan failed:", err?.message || err);
      }
    }

    const matches = [...byJid.values()].slice(0, 20);
    return res.json({ ok: true, matches });
  } catch (err) {
    return res.status(500).json({ ok: false, error: err?.message || "Group search failed" });
  }
});

// Resolve LID, @lid, username/@username, or phone number
app.post("/check-number", async (req, res) => {
  const { user_id, phone, query } = req.body || {};
  const active = getSession(user_id);

  if (!active) {
    return res.status(503).json({
      ok: false,
      error: "No connected WhatsApp session. Pair first with /pair <phone>.",
    });
  }

  await harvestGroupParticipants(active.sock);

  const rawInput = String(query ?? phone ?? "").trim();
  if (!rawInput) {
    return res.status(400).json({ ok: false, error: "Provide a LID, username, or phone number" });
  }

  const isExplicitLid = /@lid$/i.test(rawInput);
  const cleanDigits = rawInput.replace(/\D/g, "");
  const cleanNameKey = rawInput.toLowerCase().replace(/^@+/, "");

  // 1. Check learned LID mapping first if explicitly @lid or digits matching a known LID
  if (isExplicitLid || (cleanDigits && lidToPhone.has(cleanDigits))) {
    const lidDigits = cleanDigits;
    const mappedPhone = lidToPhone.get(lidDigits);
    if (mappedPhone) {
      const waId = `${mappedPhone}@s.whatsapp.net`;
      let statusText = null;
      try {
        const st = await active.sock.fetchStatus(waId);
        statusText = st?.status || null;
      } catch {
        statusText = null;
      }
      return res.json({
        ok: true,
        kind: "lid",
        found: true,
        exists: true,
        lid: `${lidDigits}@lid`,
        phone: mappedPhone,
        jid: waId,
        status: statusText,
      });
    }

    return res.json({
      ok: true,
      kind: "lid",
      found: false,
      exists: false,
      lid: lidDigits || rawInput,
      not_in_map: true,
    });
  }

  // 2. Check learned username / contact map if input contains letters
  if (/[a-zA-Z_]/.test(rawInput)) {
    const rec =
      nameToRecord.get(cleanNameKey) ||
      [...nameToRecord.entries()].find(([k]) => k.includes(cleanNameKey))?.[1];

    if (rec && (rec.phone || rec.jid || rec.lid)) {
      return res.json({
        ok: true,
        kind: "username",
        found: true,
        exists: Boolean(rec.phone || rec.jid),
        query: rawInput,
        phone: rec.phone || null,
        lid: rec.lid ? `${rec.lid}@lid` : null,
        jid: rec.jid || null,
      });
    }

    return res.json({
      ok: true,
      kind: "username",
      found: false,
      exists: false,
      query: rawInput,
      not_in_map: true,
    });
  }

  // 3. Otherwise treat digits as a phone number and query WhatsApp directly
  if (cleanDigits.length < 7) {
    return res.status(400).json({ ok: false, error: "Valid LID, username, or phone required" });
  }

  try {
    const waId = `${cleanDigits}@s.whatsapp.net`;
    const results = await active.sock.onWhatsApp(waId);
    const hit = Array.isArray(results) && results.length > 0 ? results[0] : null;

    if (!hit || !hit.exists) {
      return res.json({ ok: true, kind: "phone", exists: false, phone: cleanDigits });
    }

    const knownLid = phoneToLid.get(cleanDigits) || null;
    recordIdentity({ phone: cleanDigits, jid: hit.jid, lid: knownLid });

    let statusText = null;
    try {
      const st = await active.sock.fetchStatus(hit.jid);
      statusText = st?.status || null;
    } catch {
      statusText = null;
    }

    return res.json({
      ok: true,
      kind: "phone",
      exists: true,
      phone: cleanDigits,
      jid: hit.jid,
      lid: knownLid ? `${knownLid}@lid` : null,
      status: statusText,
    });
  } catch (err) {
    return res.status(500).json({ ok: false, error: err?.message || "Number check failed" });
  }
});

app.listen(PORT, () => {
  console.log(`Multi-user WhatsApp bridge listening on port ${PORT}`);
});
    
