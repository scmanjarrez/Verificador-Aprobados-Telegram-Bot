import { test } from "node:test";
import assert from "node:assert/strict";
import * as asn1js from "asn1js";
import * as pkijs from "pkijs";
import { verifySignedPdf } from "../src/pdf-signature.js";

const enc = new TextEncoder();
const HEX_LEN = 16384;
const EC = { name: "ECDSA", namedCurve: "P-256" };
const DAY_MS = 86400000;

function name(cn, serialNumber) {
  const subject = new pkijs.RelativeDistinguishedNames({ typesAndValues: [] });
  subject.typesAndValues.push(
    new pkijs.AttributeTypeAndValue({
      type: "2.5.4.3",
      value: new asn1js.Utf8String({ value: cn }),
    }),
  );
  if (serialNumber) {
    subject.typesAndValues.push(
      new pkijs.AttributeTypeAndValue({
        type: "2.5.4.5",
        value: new asn1js.PrintableString({ value: serialNumber }),
      }),
    );
  }
  return subject;
}

async function makeCert({ cn, serialNumber, serial, issuer, issuerKey, subjectKey, ca }) {
  const cert = new pkijs.Certificate();
  cert.version = 2;
  cert.serialNumber = new asn1js.Integer({ value: serial });
  cert.subject = name(cn, serialNumber);
  cert.issuer = issuer ? issuer.subject : cert.subject;
  const now = Date.now();
  cert.notBefore.value = new Date(now - DAY_MS);
  cert.notAfter.value = new Date(now + 3650 * DAY_MS);
  await cert.subjectPublicKeyInfo.importKey(subjectKey.publicKey);
  cert.extensions = [
    new pkijs.Extension({
      extnID: "2.5.29.19",
      critical: true,
      extnValue: new pkijs.BasicConstraints({ cA: ca }).toSchema().toBER(false),
    }),
  ];
  await cert.sign(issuerKey.privateKey, "SHA-256");
  return cert;
}

function certDer(cert) {
  return new Uint8Array(cert.toSchema(true).toBER(false));
}

async function buildCa(cn, serial) {
  const key = await crypto.subtle.generateKey(EC, true, ["sign", "verify"]);
  const cert = await makeCert({
    cn,
    serial,
    issuerKey: key,
    subjectKey: key,
    ca: true,
  });
  return { key, cert, der: certDer(cert) };
}

// Hierarchy: root -> intermediate -> leaf (serial Q2802923I).
const root = await buildCa("Test Root CA", 1);
const otherRoot = await buildCa("Other Root CA", 2);
const intermediateKey = await crypto.subtle.generateKey(EC, true, ["sign", "verify"]);
const intermediateCert = await makeCert({
  cn: "Test Intermediate CA",
  serial: 3,
  issuer: root.cert,
  issuerKey: root.key,
  subjectKey: intermediateKey,
  ca: true,
});
const intermediate = { key: intermediateKey, cert: intermediateCert, der: certDer(intermediateCert) };
const leafKey = await crypto.subtle.generateKey(EC, true, ["sign", "verify"]);
const leafCert = await makeCert({
  cn: "Test Signer",
  serialNumber: "Q2802923I",
  serial: 4,
  issuer: intermediate.cert,
  issuerKey: intermediate.key,
  subjectKey: leafKey,
  ca: false,
});

async function signCms(data) {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  const cms = new pkijs.SignedData({
    version: 1,
    encapContentInfo: new pkijs.EncapsulatedContentInfo({
      eContentType: "1.2.840.113549.1.7.1",
    }),
    certificates: [leafCert],
    signerInfos: [
      new pkijs.SignerInfo({
        version: 1,
        sid: new pkijs.IssuerAndSerialNumber({
          issuer: leafCert.issuer,
          serialNumber: leafCert.serialNumber,
        }),
        signedAttrs: new pkijs.SignedAndUnsignedAttributes({
          type: 0,
          attributes: [
            new pkijs.Attribute({
              type: "1.2.840.113549.1.9.3",
              values: [new asn1js.ObjectIdentifier({ value: "1.2.840.113549.1.7.1" })],
            }),
            new pkijs.Attribute({
              type: "1.2.840.113549.1.9.4",
              values: [new asn1js.OctetString({ valueHex: digest.buffer })],
            }),
          ],
        }),
      }),
    ],
  });
  await cms.sign(leafKey.privateKey, 0, "SHA-256", data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength));
  const ci = new pkijs.ContentInfo({
    contentType: "1.2.840.113549.1.7.2",
    content: cms.toSchema(true),
  });
  return new Uint8Array(ci.toSchema().toBER(false));
}

// Builds a minimal PDF with a detached CMS in /Contents and a fixed-width ByteRange.
async function buildSignedPdf() {
  const pad = (n) => String(n).padStart(10, "0");
  const prefixFor = (b, c, d) =>
    `%PDF-1.4\n1 0 obj\n<< /Type /Sig /Filter /Adobe.PPKLite /SubFilter /adbe.pkcs7.detached /ByteRange [0 ${pad(b)} ${pad(c)} ${pad(d)}] /Contents `;
  const suffix = "\nendobj\n%%EOF\n";
  const b = prefixFor(0, 0, 0).length;
  const c = b + HEX_LEN + 2;
  const d = suffix.length;
  const prefix = prefixFor(b, c, d);
  const signedBytes = enc.encode(prefix + suffix);
  const cms = await signCms(signedBytes);
  const hex = Array.from(cms, (x) => x.toString(16).padStart(2, "0")).join("");
  if (hex.length > HEX_LEN) throw new Error("CMS does not fit the placeholder");
  const pdf = `${prefix}<${hex.padEnd(HEX_LEN, "0")}>${suffix}`;
  assert.equal(pdf.length, c + d);
  return enc.encode(pdf);
}

const pdfBytes = await buildSignedPdf();
const baseOptions = {
  roots: [root.der],
  intermediates: [intermediate.der],
};

test("PDF firmado valido -> ok", async () => {
  assert.deepEqual(await verifySignedPdf(pdfBytes, baseOptions), { ok: true });
});

test("byte alterado dentro del rango firmado -> bad_signature", async () => {
  const tampered = pdfBytes.slice();
  const idx = latin1Index(tampered, "/Type /Sig") + "/Type /".length;
  tampered[idx] = "X".charCodeAt(0);
  assert.deepEqual(await verifySignedPdf(tampered, baseOptions), {
    ok: false,
    reason: "bad_signature",
  });
});

test("bytes anadidos al final -> byterange_incomplete", async () => {
  const appended = concat(pdfBytes, enc.encode("\n%extra\n"));
  assert.deepEqual(await verifySignedPdf(appended, baseOptions), {
    ok: false,
    reason: "byterange_incomplete",
  });
});

test("serial distinto -> wrong_signer", async () => {
  assert.deepEqual(
    await verifySignedPdf(pdfBytes, { ...baseOptions, expectedSerial: "OTRO" }),
    { ok: false, reason: "wrong_signer" },
  );
});

test("raiz no confiable -> bad_chain", async () => {
  assert.deepEqual(
    await verifySignedPdf(pdfBytes, {
      roots: [otherRoot.der],
      intermediates: [intermediate.der],
    }),
    { ok: false, reason: "bad_chain" },
  );
});

test("PDF sin firma -> no_signature", async () => {
  assert.deepEqual(await verifySignedPdf(enc.encode("%PDF-1.4\n%%EOF\n"), baseOptions), {
    ok: false,
    reason: "no_signature",
  });
});

test("dos /ByteRange -> multiple_signatures", async () => {
  const text = "/ByteRange [0 1 2 3] /ByteRange [0 1 2 3]";
  assert.deepEqual(await verifySignedPdf(enc.encode(text), baseOptions), {
    ok: false,
    reason: "multiple_signatures",
  });
});

test("entrada malformada no lanza", async () => {
  const garbage = enc.encode("/ByteRange [0 5 6 2] /Contents <zz>");
  const result = await verifySignedPdf(garbage, baseOptions);
  assert.equal(result.ok, false);
  assert.equal(typeof result.reason, "string");
});

function latin1Index(bytes, needle) {
  return Buffer.from(bytes).indexOf(needle);
}

function concat(a, b) {
  const out = new Uint8Array(a.length + b.length);
  out.set(a, 0);
  out.set(b, a.length);
  return out;
}
