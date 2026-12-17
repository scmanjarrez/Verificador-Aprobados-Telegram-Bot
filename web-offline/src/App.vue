<script setup>
import { ref } from "vue";
import cfg from "../public/config.json";
import raiz from "../public/certs/ac-raiz-fnmt-rcm.cer";
import acrep from "../public/certs/ac-representacion.cer";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { canonicalKey } from "./canonical.js";
import { extractItems, parseFields } from "./pdf-fields.js";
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

const fileInput = ref(null);
const statusMsg = ref(code ? "" : NO_CODE_MSG);
// nocode | idle | checking | error | ok
const phase = ref(code ? "idle" : "nocode");
const telegramHref = ref("");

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
 * @param {File} file
 * @returns {Promise<{ok: true, h: string, mac: string} | {ok: false, reason: string}>}
 */
async function checkFile(file) {
  const bytes = new Uint8Array(await readBytes(file));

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

  hideResult();
  phase.value = "checking";
  statusMsg.value = "Verificando el PDF...";

  try {
    const outcome = await checkFile(file);
    if (!outcome.ok) {
      fail(REASONS[outcome.reason] ?? DEFAULT_ERROR);
      return;
    }

    statusMsg.value = "";
    telegramHref.value = telegramLink(cfg.botUsername, outcome.h, outcome.mac);
    phase.value = "ok";
  } catch {
    fail(DEFAULT_ERROR);
  }
}

function onRetry() {
  if (fileInput.value) {
    fileInput.value.value = "";
    fileInput.value.focus();
  }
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
      class="w-full max-w-md rounded-xl bg-white p-6 shadow-sm ring-1 ring-slate-200 sm:p-8 dark:bg-slate-900 dark:ring-slate-800"
      aria-labelledby="app-title"
    >
      <h1 id="app-title" class="text-xl font-semibold">Verificador offline</h1>

      <p class="mt-3 text-slate-700 dark:text-slate-300">
        Selecciona tu justificante en PDF. El PDF no sale de tu navegador: se procesa aquí mismo y no se envía a ningún servidor.
      </p>
      <p class="mt-2 text-sm text-slate-600 dark:text-slate-400">
        Abre esta página desde el botón que te dio el bot (necesita el código en la URL).
      </p>

      <div class="mt-6">
        <label for="file" class="block text-sm font-medium text-slate-800 dark:text-slate-200">
          Justificante (PDF)
        </label>
        <input
          id="file"
          ref="fileInput"
          type="file"
          accept="application/pdf"
          :disabled="!code"
          class="mt-2 block w-full text-sm text-slate-700 file:mr-4 file:rounded-md file:border file:border-slate-400 file:bg-slate-100 file:px-4 file:py-2 file:font-medium file:text-slate-900 hover:file:bg-slate-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-700 disabled:opacity-50 dark:text-slate-300 dark:file:border-slate-600 dark:file:bg-slate-800 dark:file:text-slate-100 dark:hover:file:bg-slate-700 dark:focus-visible:outline-blue-400"
          @change="onFileChange"
        />
      </div>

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

      <p class="mt-6 text-xs text-slate-600 dark:text-slate-400">
        El PDF no sale de tu navegador.
      </p>
    </section>
  </main>
</template>
