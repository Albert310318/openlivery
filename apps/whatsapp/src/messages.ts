import { extractMessageContent, type WAMessage } from "@whiskeysockets/baileys";

export function incomingText(message: WAMessage): string | null {
  const content = extractMessageContent(message.message);
  if (!content) return null;
  const text =
    content.conversation ||
    content.extendedTextMessage?.text ||
    content.imageMessage?.caption ||
    content.videoMessage?.caption ||
    content.buttonsResponseMessage?.selectedDisplayText ||
    content.listResponseMessage?.title ||
    content.templateButtonReplyMessage?.selectedDisplayText;
  return text?.trim() || null;
}

export type IncomingMedia = { kind: "image" | "audio"; mimetype: string };

/**
 * Content-free classification used by the Papeleria MV QR test gate.  It must
 * not return a caption, message body, sender or media reference: the bridge
 * sends only this kind to the API and never downloads the media in that mode.
 */
export function incomingTestReceiptKind(message: WAMessage): "text" | "image" | null {
  const content = extractMessageContent(message.message);
  if (!content) return null;
  if (content.imageMessage) return "image";
  if (
    content.conversation ||
    content.extendedTextMessage ||
    content.buttonsResponseMessage ||
    content.listResponseMessage ||
    content.templateButtonReplyMessage
  ) return "text";
  return null;
}

export function incomingMedia(message: WAMessage): IncomingMedia | null {
  const content = extractMessageContent(message.message);
  if (!content) return null;
  if (content.imageMessage) return { kind: "image", mimetype: content.imageMessage.mimetype || "image/jpeg" };
  if (content.audioMessage) return { kind: "audio", mimetype: content.audioMessage.mimetype || "audio/ogg" };
  return null;
}

export function isDirectIncoming(message: WAMessage): boolean {
  const jid = message.key.remoteJid;
  return Boolean(
    jid &&
    message.key.id &&
    !message.key.fromMe &&
    !jid.endsWith("@g.us") &&
    jid !== "status@broadcast" &&
    !jid.endsWith("@newsletter"),
  );
}

export function normalizePhoneJid(jid?: string | null): string | null {
  if (!jid) return null;
  const match = /^([0-9]{7,15})(?::[0-9]+)?@s\.whatsapp\.net$/.exec(jid);
  return match ? `${match[1]}@s.whatsapp.net` : null;
}

export function trustedPhoneJid(message: WAMessage): string | null {
  const remoteJid = message.key.remoteJid;
  if (!remoteJid?.endsWith("@lid")) return null;
  return normalizePhoneJid(message.key.remoteJidAlt);
}

export function directIncomingForUpsert(type: string, messages: WAMessage[]): WAMessage[] {
  // Baileys uses append for history sync/replay. It must never trigger a new
  // AI turn or commercial activation; only live notify events enter the API.
  if (type !== "notify") return [];
  return messages.filter(isDirectIncoming);
}
