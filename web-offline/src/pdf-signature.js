import * as asn1js from "asn1js";
import * as pkijs from "pkijs";

const BYTE_RANGE_RE = /\/ByteRange\s*\[\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*\]/g;
const CONTENTS_GAP_RE = /^<([0-9A-Fa-f]*)>$/;
const OID_SIGNED_DATA = "1.2.840.113549.1.7.2";
const OID_SERIAL_NUMBER = "2.5.4.5";
const SIGNED_DATA_CODES_BAD_CMS = new Set([1, 2, 3, 8, 9, 10]);

function fail(reason) {
  return { ok: false, reason };
}

function toArrayBuffer(bytes) {
  return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
}

function latin1String(bytes) {
  const CHUNK = 0x8000;
  let out = "";
  for (let i = 0; i < bytes.length; i += CHUNK) {
    out += String.fromCharCode(...bytes.subarray(i, i + CHUNK));
  }
  return out;
}

function hexToBytes(hex) {
  if (hex.length % 2 !== 0) {
    throw new Error("odd hex length");
  }
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) {
    out[i] = parseInt(hex.substr(i * 2, 2), 16);
  }
  return out;
}

function concatBytes(a, b) {
  const out = new Uint8Array(a.length + b.length);
  out.set(a, 0);
  out.set(b, a.length);
  return out;
}

function certDer(cert) {
  return new Uint8Array(cert.toSchema(true).toBER(false));
}

function serialOf(cert) {
  const attr = cert.subject.typesAndValues.find(
    (tv) => tv.type === OID_SERIAL_NUMBER,
  );
  return attr?.value?.valueBlock?.value;
}

/**
 * Verifica una firma PAdES/CMS detached de un PDF completo.
 *
 * @param {Uint8Array} bytes Contenido del PDF.
 * @param {object} options
 * @param {Uint8Array[]} options.roots Certificados raiz (DER) de confianza.
 * @param {Uint8Array[]} [options.intermediates=[]] Certificados intermedios (DER).
 * @param {string} [options.expectedSerial="Q2802923I"] Serial esperado (2.5.4.5).
 * @param {Date} [options.now=new Date()] Fecha de validacion de la cadena.
 * @returns {Promise<{ok: true} | {ok: false, reason: string}>}
 */
export async function verifySignedPdf(
  bytes,
  {
    roots = [],
    intermediates = [],
    expectedSerial = "Q2802923I",
    now = new Date(),
  } = {},
) {
  try {
    return await verifyInner(bytes, {
      roots,
      intermediates,
      expectedSerial,
      now,
    });
  } catch {
    return fail("bad_cms");
  }
}

async function verifyInner(bytes, { roots, intermediates, expectedSerial, now }) {
  // 1. Exactamente una /ByteRange.
  const text = latin1String(bytes);
  const matches = [...text.matchAll(BYTE_RANGE_RE)];
  if (matches.length === 0) return fail("no_signature");
  if (matches.length > 1) return fail("multiple_signatures");

  const [a, b, c, d] = matches[0].slice(1).map(Number);

  // 2. El rango debe cubrir hasta el final (sin actualizaciones incrementales).
  if (
    a !== 0 ||
    c + d !== bytes.length ||
    b > c ||
    c > bytes.length
  ) {
    return fail("byterange_incomplete");
  }

  // 3. El hueco <hex> entre b y c contiene el CMS.
  const gap = latin1String(bytes.subarray(b, c));
  const gapMatch = CONTENTS_GAP_RE.exec(gap);
  if (!gapMatch) return fail("bad_cms");

  // El padding de ceros al final se ignora al parsear: asn1js no exige
  // consumir todo el buffer y no quitarlo evita truncar un CMS que acabe en 0x00.
  const cmsBytes = hexToBytes(gapMatch[1]);
  const contentInfo = pkijs.ContentInfo.fromBER(toArrayBuffer(cmsBytes));
  if (contentInfo.contentType !== OID_SIGNED_DATA) return fail("bad_cms");
  const signedData = new pkijs.SignedData({ schema: contentInfo.content });

  const trustedCerts = roots.map((der) =>
    pkijs.Certificate.fromBER(toArrayBuffer(der)),
  );
  const intermediateCerts = intermediates.map((der) =>
    pkijs.Certificate.fromBER(toArrayBuffer(der)),
  );

  // Los intermedios deben poder resolverse aunque no vengan embebidos.
  signedData.certificates = signedData.certificates ?? [];
  const embeddedDer = new Set(
    signedData.certificates.map((cert) => latin1String(certDer(cert))),
  );
  for (const cert of intermediateCerts) {
    const key = latin1String(certDer(cert));
    if (!embeddedDer.has(key)) {
      signedData.certificates.push(cert);
      embeddedDer.add(key);
    }
  }

  // 4. Datos firmados = bytes[0..b) ++ bytes[c..c+d).
  const data = concatBytes(bytes.subarray(0, b), bytes.subarray(c, c + d));

  let result;
  try {
    result = await signedData.verify({
      signer: 0,
      data: toArrayBuffer(data),
      trustedCerts,
      checkChain: true,
      checkDate: now,
      extendedMode: true,
    });
  } catch (err) {
    const code = err?.code;
    if (code === 5) return fail("bad_chain");
    if (SIGNED_DATA_CODES_BAD_CMS.has(code)) return fail("bad_cms");
    return fail("bad_signature");
  }
  if (result.signatureVerified !== true) return fail("bad_signature");

  // 5. Firmante: serial esperado y emisor directo entre los intermedios.
  const signer = result.signerCertificate;
  if (serialOf(signer) !== expectedSerial) return fail("wrong_signer");
  const issuedByIntermediate = intermediateCerts.some((cert) =>
    signer.issuer.isEqual(cert.subject),
  );
  if (!issuedByIntermediate) return fail("wrong_signer");

  return { ok: true };
}
