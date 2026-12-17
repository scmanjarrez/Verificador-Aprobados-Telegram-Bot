const CODE_RE = /^[A-Z2-7]{8}$/;

function toBase64Url(bytes) {
  return btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

export function normalizeCode(raw) {
  const code = String(raw).replace(/[-\s]/g, "").toUpperCase();
  return CODE_RE.test(code) ? code : null;
}

export async function offlineHash(key) {
  const data = new TextEncoder().encode(key);
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  return toBase64Url(digest.slice(0, 16));
}

export async function offlineMac(codeKey, code, h) {
  const enc = new TextEncoder();
  const cryptoKey = await crypto.subtle.importKey(
    "raw",
    enc.encode(codeKey),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sig = new Uint8Array(
    await crypto.subtle.sign("HMAC", cryptoKey, enc.encode(`${code}|${h}`)),
  );
  return toBase64Url(sig.slice(0, 16));
}

export function telegramLink(botUsername, h, mac) {
  return `https://t.me/${botUsername}?start=off_${h}${mac}`;
}
