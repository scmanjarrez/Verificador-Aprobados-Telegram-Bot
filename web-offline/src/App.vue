<script setup>
import { computed, onBeforeUnmount, ref } from "vue";
import cfg from "../public/config.json";
import raiz from "../public/certs/ac-raiz-fnmt-rcm.cer";
import acrep from "../public/certs/ac-representacion.cer";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { canonicalKey } from "./canonical.js";
import { extractItems, parseFields } from "./pdf-fields.js";
import { renderFirstPage } from "./pdf-preview.js";
import { verifySignedPdf } from "./pdf-signature.js";
import { normalizeCode, offlineHash, offlineMac, telegramLink } from "./token.js";

// __CODE_KEY__ is replaced at build time by Vite `define`.
const CODE_KEY = __CODE_KEY__;

const NO_CODE_MSG = "Abre esta página desde el botón del bot.";
const DEFAULT_ERROR = "No se pudo verificar el PDF.";
const OK_MSG = "Justificante verificado. Pulsa el botón para volver a Telegram.";

const REASONS = {
  no_signature: "El PDF no tiene firma electrónica.",
  multiple_signatures: "El PDF tiene más de una firma y no se puede verificar.",
  byterange_incomplete: "El PDF se modificó después de firmarlo.",
  bad_cms: "La firma del PDF no es válida.",
  bad_chain: "El certificado de la firma no es de confianza.",
  bad_signature: "La firma del PDF no coincide con su contenido.",
  wrong_signer: "El PDF no está firmado por la entidad esperada.",
  missing_field: "No se encuentran todos los datos en el PDF.",
  bad_nif: "El NIF/NIE del PDF no es válido.",
  wrong_year: "El justificante no corresponde a la convocatoria.",
  wrong_body: "El justificante no corresponde al cuerpo indicado.",
  wrong_access: "El justificante no corresponde a la forma de acceso indicada.",
};

function readCodeFromHash() {
  const match = location.hash.match(/c=([^&]+)/);
  if (!match) {
    return null;
  }
  try {
    return normalizeCode(decodeURIComponent(match[1]));
  } catch {
    return null;
  }
}

const code = readCodeFromHash();

const CHECK_MIN_MS = 2200;
const STEPS = ["Leyendo PDF…", "Comprobando firma…", "Extrayendo campos…", "Calculando huella…"];

const fileInput = ref(null);
const fileName = ref("");
const previewCanvas = ref(null);
const statusMsg = ref(code ? "" : NO_CODE_MSG);
// nocode | idle | checking | error | ok
const phase = ref(code ? "idle" : "nocode");
const telegramHref = ref("");
const stepMsg = ref("");
let stepTimer = null;

const showPreview = computed(() => ["checking", "ok", "error"].includes(phase.value));
const previewRing = computed(() => {
  if (phase.value === "ok") {
    return "ring-green-600";
  }
  if (phase.value === "error") {
    return "ring-red-600";
  }
  return "ring-slate-300 dark:ring-slate-700";
});

function startSteps() {
  let i = 0;
  stepMsg.value = STEPS[0];
  stepTimer = setInterval(() => {
    i = Math.min(i + 1, STEPS.length - 1);
    stepMsg.value = STEPS[i];
  }, CHECK_MIN_MS / STEPS.length);
}

function stopSteps() {
  clearInterval(stepTimer);
  stepTimer = null;
  stepMsg.value = "";
}

onBeforeUnmount(stopSteps);

function readBytes(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(file);
  });
}

/**
 * Runs the full offline check on one PDF.
 * Only returns the link parameters; name and NIF never leave this function.
 * @param {Uint8Array} bytes
 * @returns {Promise<{ok: true, h: string, mac: string} | {ok: false, reason: string}>}
 */
async function checkFile(bytes) {
  const signature = await verifySignedPdf(bytes, {
    roots: [raiz],
    intermediates: [acrep],
  });
  if (!signature.ok) {
    return signature;
  }

  const items = await extractItems(bytes.slice(), { workerSrc: workerUrl });
  const fields = parseFields(items, cfg);
  if (!fields.ok) {
    return fields;
  }

  const key = canonicalKey(fields.name, fields.digits);
  const h = await offlineHash(key);
  const mac = await offlineMac(CODE_KEY, code, h);
  return { ok: true, h, mac };
}

function hideResult() {
  telegramHref.value = "";
}

function fail(message) {
  statusMsg.value = message;
  phase.value = "error";
}

async function onFileChange(event) {
  const file = event.target.files?.[0];
  if (!file || !code) {
    return;
  }

  fileName.value = file.name;
  hideResult();
  phase.value = "checking";
  statusMsg.value = "Verificando el PDF...";
  startSteps();

  try {
    const bytes = new Uint8Array(await readBytes(file));
    // Preview is best effort: a render failure must not block verification.
    renderFirstPage(bytes.slice(), previewCanvas.value, { workerSrc: workerUrl }).catch(() => {});

    const [outcome] = await Promise.all([
      checkFile(bytes),
      new Promise((resolve) => setTimeout(resolve, CHECK_MIN_MS)),
    ]);
    stopSteps();
    if (!outcome.ok) {
      fail(REASONS[outcome.reason] ?? DEFAULT_ERROR);
      return;
    }

    statusMsg.value = "";
    telegramHref.value = telegramLink(cfg.botUsername, outcome.h, outcome.mac);
    phase.value = "ok";
  } catch {
    stopSteps();
    fail(DEFAULT_ERROR);
  }
}

function onRetry() {
  stopSteps();
  if (previewCanvas.value) {
    previewCanvas.value.width = 0;
  }
  if (fileInput.value) {
    fileInput.value.value = "";
    fileInput.value.focus();
  }
  fileName.value = "";
  hideResult();
  statusMsg.value = "";
  phase.value = "idle";
}
</script>

<template>
  <main
    class="flex min-h-dvh items-center justify-center bg-slate-100 p-4 text-slate-900 dark:bg-slate-950 dark:text-slate-100"
  >
    <section
      class="w-full max-w-xl rounded-xl bg-white p-6 shadow-sm ring-1 ring-slate-200 sm:p-8 dark:bg-slate-900 dark:ring-slate-800"
      aria-labelledby="app-title"
    >
      <h1 id="app-title" class="text-xl font-semibold">Verificador offline</h1>

      <div class="mt-6">
        <h2 class="text-lg font-semibold">Tus datos no salen de tu navegador</h2>
        <p class="mt-1 text-sm text-slate-600 dark:text-slate-400">Así se verifica tu justificante, paso a paso:</p>

        <ol role="list" class="mt-4 list-none space-y-4 text-sm text-slate-700 dark:text-slate-300">
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-blue-700 text-sm font-semibold text-white dark:bg-blue-600">1</span>
            <p class="pt-0.5">El PDF se lee en tu navegador. <strong class="font-semibold text-slate-900 dark:text-slate-100">No se sube</strong> y la página no tiene permiso de red.</p>
          </li>
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-blue-700 text-sm font-semibold text-white dark:bg-blue-600">2</span>
            <p class="pt-0.5">Se comprueba la <strong class="font-semibold text-slate-900 dark:text-slate-100">firma electrónica de la FNMT</strong>: que el documento no fue modificado y que lo emitió la entidad esperada.</p>
          </li>
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-blue-700 text-sm font-semibold text-white dark:bg-blue-600">3</span>
            <p class="pt-0.5">Se leen localmente <strong class="font-semibold text-slate-900 dark:text-slate-100">solo los campos necesarios</strong>: NIF/NIE, nombre, cuerpo, forma de acceso y año.</p>
          </li>
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-blue-700 text-sm font-semibold text-white dark:bg-blue-600">4</span>
            <p class="pt-0.5">Con ellos se calcula una <strong class="font-semibold text-slate-900 dark:text-slate-100">huella irreversible</strong> (hash) y un código de autenticación ligado a tu código de un solo uso. Nombre y NIF no se guardan ni se envían.</p>
          </li>
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-blue-700 text-sm font-semibold text-white dark:bg-blue-600">5</span>
            <p class="pt-0.5">Al pulsar «Volver a Telegram» <strong class="font-semibold text-slate-900 dark:text-slate-100">solo viajan la huella y el código de autenticación</strong> al bot. Nunca el PDF ni tus datos.</p>
          </li>
        </ol>

        <p class="mt-5 rounded-md bg-blue-50 p-3 text-sm text-blue-950 ring-1 ring-blue-200 dark:bg-blue-950 dark:text-blue-100 dark:ring-blue-800">
          Puedes comprobarlo: <a href="https://github.com/scmanjarrez/Verificador-Aprobados-Telegram-Bot/tree/master/web-offline" target="_blank" rel="noopener noreferrer" class="font-semibold underline underline-offset-2 hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700 dark:focus-visible:outline-blue-400">el código es abierto</a> y puedes desconectarte de internet antes de elegir el PDF.
        </p>
      </div>

      <div class="mt-8 border-t border-slate-200 pt-8 dark:border-slate-800">
        <h2 class="text-lg font-semibold">Cargar tu justificante</h2>
        <p v-if="!code" class="mt-2 text-sm text-slate-600 dark:text-slate-400">
          Abre esta página desde el botón que te dio el bot (necesita el código en la URL).
        </p>

        <div class="mt-4 flex flex-wrap items-center gap-3">
          <input
            id="file"
            ref="fileInput"
            type="file"
            accept="application/pdf"
            :disabled="!code"
            class="peer sr-only"
            @change="onFileChange"
          />
          <label
            for="file"
            :aria-disabled="code ? 'false' : 'true'"
            :class="code ? 'cursor-pointer bg-blue-700 text-white hover:bg-blue-800 dark:bg-blue-600 dark:hover:bg-blue-500' : 'cursor-not-allowed bg-slate-400 text-white opacity-60 dark:bg-slate-700'"
            class="inline-flex items-center rounded-md px-5 py-3 text-base font-semibold peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-blue-700 dark:peer-focus-visible:outline-blue-400"
          >
            Cargar PDF
          </label>
          <span class="min-w-0 truncate text-sm text-slate-700 dark:text-slate-300">
            {{ fileName || "Ningún archivo seleccionado" }}
          </span>
        </div>

      <div
        v-show="showPreview"
        class="relative mt-4 overflow-hidden rounded-md bg-slate-200 ring-1 dark:bg-slate-800"
        :class="previewRing"
      >
        <canvas
          ref="previewCanvas"
          class="block w-full h-auto"
          aria-label="Vista previa del justificante (solo en tu dispositivo)"
        ></canvas>
        <div v-if="phase === 'checking'" class="absolute inset-0" aria-hidden="true">
          <div class="scan-grid absolute inset-0"></div>
          <div class="scan-bar"></div>
        </div>
      </div>
      <p
        v-if="phase === 'checking'"
        class="mt-2 text-sm text-slate-700 dark:text-slate-300"
      >
        {{ stepMsg }}
      </p>

      <p
        id="status"
        role="status"
        aria-live="polite"
        class="mt-4 min-h-6 text-sm"
        :class="phase === 'error' ? 'text-red-800 dark:text-red-300' : 'text-slate-700 dark:text-slate-300'"
      >
        {{ statusMsg }}
      </p>

      <p
        v-if="phase === 'ok'"
        class="mt-4 rounded-md bg-green-50 p-3 text-sm text-green-900 ring-1 ring-green-700/30 dark:bg-green-950 dark:text-green-200 dark:ring-green-400/30"
      >
        {{ OK_MSG }}
      </p>

      <div class="mt-4 flex flex-wrap gap-3">
        <a
          v-if="phase === 'ok'"
          :href="telegramHref"
          class="inline-block rounded-md border border-slate-700 bg-slate-800 px-4 py-2.5 font-medium text-white hover:bg-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700 dark:border-slate-300 dark:bg-slate-200 dark:text-slate-900 dark:hover:bg-white dark:focus-visible:outline-blue-400"
        >
          Volver a Telegram
        </a>
        <p
          v-if="phase === 'ok'"
          class="w-full text-sm text-slate-700 dark:text-slate-300"
        >
          Si Telegram abre el chat con el bot pero no responde, pulsa el botón INICIAR (START) de la parte inferior.
        </p>

        <button
          v-if="phase === 'ok' || phase === 'error'"
          type="button"
          class="inline-block rounded-md border border-slate-400 bg-slate-100 px-4 py-2.5 font-medium text-slate-900 hover:bg-slate-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700 dark:focus-visible:outline-blue-400"
          @click="onRetry"
        >
          Elegir otro PDF
        </button>
      </div>

      </div>
    </section>
  </main>
</template>
