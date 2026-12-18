import * as pdfjs from "pdfjs-dist/legacy/build/pdf.mjs";
import { sharedWorker } from "./pdf-worker.js";
import { digitsFromNif } from "./canonical.js";

const LABEL_X_TOL = 60;
const MAX_ROW_GAP = 20;
const ROW_TOL = 3;
const YEAR_SPAN = 250;

const LABELS = {
  nif: "1.NIF/NIE",
  apellido1: "2.PRIMERAPELLIDO",
  apellido2: "3.SEGUNDOAPELLIDO",
  nombre: "4.NOMBRE",
  body: "15.CUERPO",
  access: "17.FORMADEACCESO",
  year: "ANODELACONVOCATORIA",
};

/**
 * Uppercase, accent-free, whitespace-collapsed copy of a string.
 * @param {string} text
 * @returns {string}
 */
function normalizeText(text) {
  return text
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/\s+/g, " ")
    .trim()
    .toUpperCase();
}

/**
 * Same as normalizeText but without spaces, to match labels regardless of spacing.
 * @param {string} text
 * @returns {string}
 */
function labelKey(text) {
  return normalizeText(text).replace(/ /g, "");
}

/**
 * Extracts the text items of page 1 of a PDF.
 * @param {Uint8Array|ArrayBuffer} bytes
 * @param {{workerSrc?: string}} [opts] worker URL for browsers; omitted in Node
 * @returns {Promise<Array<{str: string, x: number, y: number}>>}
 */
export async function extractItems(bytes, { workerSrc } = {}) {
  const doc = await pdfjs.getDocument({
    data: new Uint8Array(bytes),
    worker: sharedWorker(workerSrc),
  }).promise;
  try {
    const page = await doc.getPage(1);
    const content = await page.getTextContent();
    return content.items
      .filter((item) => typeof item.str === "string" && item.str.trim() !== "")
      .map((item) => ({ str: item.str, x: item.transform[4], y: item.transform[5] }));
  } finally {
    await doc.destroy();
  }
}

/**
 * Finds the first item whose label matches the given key.
 * @param {Array<{str: string, x: number, y: number}>} items
 * @param {string} key
 * @returns {{str: string, x: number, y: number} | undefined}
 */
function findLabel(items, key) {
  return items.find((item) => labelKey(item.str).startsWith(key));
}

/**
 * Value below a label: closest x within tolerance, then the nearest row beneath it.
 * Closest x goes first because the template has stray glyphs just above values.
 * @param {Array<{str: string, x: number, y: number}>} items
 * @param {{x: number, y: number}} label
 * @returns {string | null}
 */
function valueBelow(items, label) {
  const candidates = items.filter((item) => {
    const dy = label.y - item.y;
    return dy > 0 && dy <= MAX_ROW_GAP && Math.abs(item.x - label.x) <= LABEL_X_TOL;
  });
  if (candidates.length === 0) {
    return null;
  }
  candidates.sort(
    (a, b) =>
      Math.abs(a.x - label.x) - Math.abs(b.x - label.x) || b.y - a.y,
  );
  return candidates[0].str.trim();
}

/**
 * Year digits written on the same row as the year label, to its right.
 * @param {Array<{str: string, x: number, y: number}>} items
 * @param {{x: number, y: number}} label
 * @returns {string | null}
 */
function yearDigits(items, label) {
  const digits = items
    .filter(
      (item) =>
        Math.abs(item.y - label.y) <= ROW_TOL &&
        item.x > label.x &&
        item.x <= label.x + YEAR_SPAN &&
        /^\d+$/.test(item.str.trim()),
    )
    .sort((a, b) => a.x - b.x)
    .map((item) => item.str.trim())
    .join("");
  return digits === "" ? null : digits;
}

/**
 * Reads the applicant fields from the extracted items and checks them against the config.
 * @param {Array<{str: string, x: number, y: number}>} items
 * @param {{year: string, body: string, access: string}} cfg
 * @returns {{ok: true, nif: string, apellido1: string, apellido2: string, nombre: string, name: string, digits: string} | {ok: false, reason: string}}
 */
export function parseFields(items, cfg) {
  const values = {};
  for (const field of ["nif", "apellido1", "apellido2", "nombre", "body", "access"]) {
    const label = findLabel(items, LABELS[field]);
    const value = label ? valueBelow(items, label) : null;
    if (value === null || value === "") {
      return { ok: false, reason: "missing_field" };
    }
    values[field] = value;
  }

  const yearLabel = findLabel(items, LABELS.year);
  const year = yearLabel ? yearDigits(items, yearLabel) : null;
  if (year === null) {
    return { ok: false, reason: "missing_field" };
  }

  const nif = values.nif.toUpperCase();
  let digits;
  try {
    digits = digitsFromNif(nif);
  } catch {
    return { ok: false, reason: "bad_nif" };
  }

  if (year !== String(cfg.year)) {
    return { ok: false, reason: "wrong_year" };
  }
  if (!normalizeText(values.body).includes(normalizeText(cfg.body))) {
    return { ok: false, reason: "wrong_body" };
  }
  if (values.access.toUpperCase() !== String(cfg.access).toUpperCase()) {
    return { ok: false, reason: "wrong_access" };
  }

  const apellido1 = normalizeText(values.apellido1);
  const apellido2 = normalizeText(values.apellido2);
  const nombre = normalizeText(values.nombre);
  return {
    ok: true,
    nif,
    apellido1,
    apellido2,
    nombre,
    name: `${apellido1} ${apellido2}, ${nombre}`,
    digits,
  };
}
