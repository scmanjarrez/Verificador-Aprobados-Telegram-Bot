import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { canonicalKey, digitsFromNif } from "../src/canonical.js";

const vectorsPath = fileURLToPath(
  new URL("../../tests/fixtures/offline_vectors.json", import.meta.url),
);
const vectors = JSON.parse(readFileSync(vectorsPath, "utf8"));

test("canonicalKey matches every shared vector", () => {
  for (const v of vectors) {
    assert.equal(canonicalKey(v.input, v.digits), v.key, `vector ${v.name}`);
  }
});

test("canonicalKey rejects invalid digits", () => {
  assert.throws(() => canonicalKey("GARCIA", "123"), Error);
  assert.throws(() => canonicalKey("GARCIA", "12345"), Error);
  assert.throws(() => canonicalKey("GARCIA", "12a4"), Error);
});

test("digitsFromNif handles DNI", () => {
  assert.equal(digitsFromNif("12345678Z"), "4567");
});

test("digitsFromNif handles NIE", () => {
  assert.equal(digitsFromNif("X1234567L"), "4567");
});

test("digitsFromNif rejects invalid documents", () => {
  assert.throws(() => digitsFromNif("1234567Z"), Error);
  assert.throws(() => digitsFromNif("A1234567L"), Error);
  assert.throws(() => digitsFromNif("12345678"), Error);
});
