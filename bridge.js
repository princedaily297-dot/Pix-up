import { Boom } from "@hapi/boom";
import makeWASocket, {
  DisconnectReason,
  fetchLatestBaileysVersion,
  useMultiFileAuthState,
} from "@whiskeysockets/baileys";
import express from "express";
import pino from "pino";

const PORT = Number(process.env.PORT || process.env.BRIDGE_PORT || 3001);
const PAIR_PHONE = (process.env.PAIR_PHONE || "").replace(/\D/g, "");
const AUTH_DIR = process.env.AUTH_DIR || "./auth_session";

const app = express();
app.use(express.json());

let sock = null;
let isConnected = false;

async function startWhatsApp() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();

  sock = makeWASocket({
    version,
    logger: pino({ level: "silent" }),
    auth: state,
    browser: ["Ubuntu", "Chrome", "20.0.04"],
  });

  sock.ev.on("creds.update", saveCreds);

  if (!state.creds.registered && PAIR_PHONE) {
    setTimeout(async () => {
      try {
        const code = await sock.requestPairingCode(PAIR_PHONE);
        console.log("8-DIGIT PAIRING CODE:", code);
      } catch (err) {
        console.error("Failed to request pairing code:", err?.message || err);
      }
    }, 3000);
  }

  sock.ev.on("connection.update", ({ connection, lastDisconnect }) => {
    if (connection === "open") {
      isConnected = true;
      console.log("WhatsApp bridge connected.");
    } else if (connection === "close") {
      isConnected = false;
      const statusCode =
        lastDisconnect?.error instanceof Boom
          ? lastDisconnect.error.output?.statusCode
          : lastDisconnect?.error?.output?.statusCode;
      const shouldReconnect = statusCode !== DisconnectReason.loggedOut;
      console.log("WhatsApp connection closed. Reconnecting:", shouldReconnect);
      if (shouldReconnect) {
        startWhatsApp();
      }
    }
  });
}

app.get("/", (_req, res) => {
  res.status(200).send("OK");
});

app.post("/group-info", async (req, res) => {
  const { invite_code, jid } = req.body || {};

  if (!sock || !isConnected) {
    return res.status(503).json({
      ok: false,
      error: "WhatsApp socket not connected yet",
    });
  }

  try {
    if (jid) {
      const meta = await sock.groupMetadata(jid);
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
      const info = await sock.groupGetInviteInfo(invite_code);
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

    return res.status(400).json({
      ok: false,
      error: "Provide invite_code or jid",
    });
  } catch (err) {
    return res.status(500).json({
      ok: false,
      error: err?.message || "Group lookup failed",
    });
  }
});

app.listen(PORT, () => {
  console.log(`WhatsApp bridge running on port ${PORT}`);
  startWhatsApp();
});
      
