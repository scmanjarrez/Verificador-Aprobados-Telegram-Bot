import { test } from "node:test";
import assert from "node:assert/strict";
import { parseFields } from "../src/pdf-fields.js";

const CFG = { year: "2025", body: "GESTIÓN DE SISTEMAS E INFORMÁTICA", access: "L" };

/**
 * Builds synthetic items imitating the form layout: labels and values in different rows.
 * Fictitious data only.
 * @param {{nif?: string, ap1?: string, ap2?: string, nombre?: string, year?: string, body?: string, access?: string, skip?: string}} [o]
 */
function buildItems(o = {}) {
  const v = {
    nif: "12345678Z",
    ap1: "GARCIA",
    ap2: "LOPEZ",
    nombre: "ANA",
    year: "2025",
    body: CFG.body,
    access: "L",
    ...o,
  };
  const items = [
    { str: "1.NIF/NIE", x: 100, y: 722 },
    { str: "2. Primer apellido", x: 202, y: 722 },
    { str: "3. Segundo apellido", x: 322, y: 722 },
    { str: "4. Nombre", x: 409, y: 722 },
    { str: v.nif, x: 100, y: 713 },
    { str: v.ap1, x: 202, y: 713 },
    { str: v.ap2, x: 322, y: 713 },
    { str: v.nombre, x: 409, y: 713 },
    { str: "AÑO DE LA CONVOCATORIA", x: 371, y: 744 },
    { str: "15. Cuerpo, Escala, Grupo Profesional o Categoría", x: 99, y: 617 },
    { str: v.body, x: 100, y: 609 },
    { str: "17. Forma de Acceso", x: 443, y: 619 },
    { str: v.access, x: 483, y: 607 },
  ];
  [...v.year].forEach((d, i) => items.push({ str: d, x: 468 + i * 19, y: 744 }));
  if (o.skip) {
    return items.filter((it) => !it.str.startsWith(o.skip));
  }
  return items;
}

test("OK with DNI", () => {
  const r = parseFields(buildItems(), CFG);
  assert.deepEqual(r, {
    ok: true,
    nif: "12345678Z",
    apellido1: "GARCIA",
    apellido2: "LOPEZ",
    nombre: "ANA",
    name: "GARCIA LOPEZ, ANA",
    digits: "4567",
  });
});

test("OK with NIE", () => {
  const r = parseFields(buildItems({ nif: "X1234567L" }), CFG);
  assert.equal(r.ok, true);
  assert.equal(r.nif, "X1234567L");
  assert.equal(r.digits, "4567");
});

test("wrong_year", () => {
  assert.deepEqual(parseFields(buildItems({ year: "2024" }), CFG), {
    ok: false,
    reason: "wrong_year",
  });
});

test("wrong_body", () => {
  assert.deepEqual(parseFields(buildItems({ body: "OTRO CUERPO" }), CFG), {
    ok: false,
    reason: "wrong_body",
  });
});

test("wrong_access", () => {
  assert.deepEqual(parseFields(buildItems({ access: "T" }), CFG), {
    ok: false,
    reason: "wrong_access",
  });
});

test("bad_nif", () => {
  assert.deepEqual(parseFields(buildItems({ nif: "ABC" }), CFG), {
    ok: false,
    reason: "bad_nif",
  });
});

test("missing_field when a label is absent", () => {
  assert.deepEqual(parseFields(buildItems({ skip: "1.NIF" }), CFG), {
    ok: false,
    reason: "missing_field",
  });
});
