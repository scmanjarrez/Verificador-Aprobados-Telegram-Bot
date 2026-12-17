const PARTICLES = new Set(["DE", "DEL", "LA", "LAS", "LOS", "Y"]);
const PUNCTUATION = /[-'’,.]/g;
const DIGITS_PATTERN = /^[0-9]{4}$/;
const DNI_PATTERN = /^[0-9]{8}[A-Z]$/;
const NIE_PATTERN = /^[XYZ][0-9]{7}[A-Z]$/;

/**
 * Canonical key for a name and its four digits.
 * Port of src/verificador_bot/normalize.py::canonical_key.
 * @param {string} name
 * @param {string} digits exactly four digits
 * @returns {string} 'TOKENS|DIGITS'
 */
export function canonicalKey(name, digits) {
  if (!DIGITS_PATTERN.test(digits)) {
    throw new Error(`digits must be exactly 4 digits, got ${JSON.stringify(digits)}`);
  }
  const upper = name.toUpperCase().replace(PUNCTUATION, " ");
  const stripped = upper.normalize("NFKD").replace(/\p{M}/gu, "");
  const tokens = stripped
    .split(/\s+/)
    .filter((token) => token !== "" && !PARTICLES.has(token))
    .sort();
  return `${tokens.join(" ")}|${digits}`;
}

/**
 * Four digits used to identify a record, taken from a DNI or NIE.
 * @param {string} nif
 * @returns {string}
 */
export function digitsFromNif(nif) {
  if (DNI_PATTERN.test(nif)) {
    return nif.slice(3, 7);
  }
  if (NIE_PATTERN.test(nif)) {
    return nif.slice(4, 8);
  }
  throw new Error(`invalid DNI/NIE: ${JSON.stringify(nif)}`);
}
