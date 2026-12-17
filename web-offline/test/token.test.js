import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import {
  normalizeCode,
  offlineHash,
  offlineMac,
  telegramLink,
} from "../src/token.js";

const here = dirname(fileURLToPath(import.meta.url));
const vectors = JSON.parse(
  readFileSync(
    join(here, "../../tests/fixtures/offline_vectors.json"),
    "utf8",
  ),
);

for (const v of vectors) {
  test(`hash y mac coinciden con vectores: ${v.name}`, async () => {
    assert.equal(await offlineHash(v.key), v.h);
    assert.equal(await offlineMac(v.code_key, v.code, v.h), v.mac);
  });

  test(`payload de enlace de 48 chars: ${v.name}`, async () => {
    const link = telegramLink("bot", v.h, v.mac);
    assert.equal(link, `https://t.me/bot?start=off_${v.h}${v.mac}`);
    assert.equal(`off_${v.h}${v.mac}`.length, 48);
  });
}

test("normalizeCode acepta guion, minusculas y espacios", () => {
  assert.equal(normalizeCode("54vg-extw"), "54VGEXTW");
  assert.equal(normalizeCode(" 54VG EXTW "), "54VGEXTW");
});

test("normalizeCode rechaza codigos invalidos", () => {
  assert.equal(normalizeCode("54VGEXT"), null);
  assert.equal(normalizeCode("54VGEXTW9"), null);
  assert.equal(normalizeCode("54VG0XTW"), null);
  assert.equal(normalizeCode("54VG1XTW"), null);
  assert.equal(normalizeCode(""), null);
});

test("telegramLink formato", () => {
  assert.equal(
    telegramLink("MiBot", "abc", "def"),
    "https://t.me/MiBot?start=off_abcdef",
  );
});
