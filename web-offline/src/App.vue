<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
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

const NO_CODE_MSG = "Abre esta página desde el botón que te dio el bot en Telegram.";
const DEFAULT_ERROR = "El archivo no se pudo leer o no es un justificante válido.";
const MAX_BYTES = 15 * 1024 * 1024;
const OK_MSG = "Al bot solo le llegarán la huella y el código de autenticación, nunca el PDF ni tus datos.";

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
  not_pdf: "El archivo no es un PDF.",
  too_big: "El archivo es demasiado grande (máximo 15 MB).",
};

const HELP_DEFAULT =
  "Descarga el justificante de nuevo desde ips.redsara.es (Mis inscripciones, botón «Justificante de Registro») y súbelo sin modificarlo.";
const HELP = {
  no_signature: "Usa el PDF original de ips.redsara.es, no una captura ni una copia impresa.",
  byterange_incomplete: "No abras ni guardes el PDF con otro programa: descárgalo otra vez de ips.redsara.es.",
  wrong_year: "Comprueba que descargas el justificante de la inscripción correcta en Mis inscripciones.",
  wrong_body: "Comprueba que descargas el justificante de la inscripción correcta en Mis inscripciones.",
  wrong_access: "Comprueba que descargas el justificante de la inscripción correcta en Mis inscripciones.",
  not_pdf: "Elige el archivo PDF que descargaste de ips.redsara.es.",
  too_big: "Un justificante de ips.redsara.es pesa unos pocos KB. Comprueba que has elegido el archivo correcto.",
};

// issue: "missing" (no code in the URL) | "invalid" (code present but malformed).
function readCodeFromHash() {
  const match = location.hash.match(/c=([^&]+)/);
  if (!match) {
    return { code: null, issue: "missing" };
  }
  try {
    const parsed = normalizeCode(decodeURIComponent(match[1]));
    return { code: parsed, issue: parsed ? null : "invalid" };
  } catch {
    return { code: null, issue: "invalid" };
  }
}

const { code, issue: codeIssue } = readCodeFromHash();

const NO_CODE =
  codeIssue === "invalid"
    ? {
        title: "El enlace está incompleto o no es válido.",
        help: "Vuelve al bot en Telegram y pide uno nuevo con /start.",
      }
    : {
        title: NO_CODE_MSG,
        help: "Sin el código de un solo uso del enlace no se puede enlazar el resultado con tu chat.",
      };

const CHECK_MIN_MS = 2200;
// A retry already knows the drill: keep a brief beat, not the full scan.
const RETRY_MIN_MS = 700;
let checks = 0;
const STEPS = ["Leyendo PDF…", "Comprobando firma…", "Extrayendo campos…", "Calculando huella…"];

const fileInput = ref(null);
const fileName = ref("");
const previewCanvas = ref(null);
const statusMsg = ref("");
const errorKey = ref("");
const hasPreview = ref(false);
const previewFailed = ref(false);
// True once page 1 is painted on the canvas; the scan effect needs it.
const previewReady = ref(false);
const dragging = ref(false);
// nocode | idle | checking | error | ok
const phase = ref(code ? "idle" : "nocode");
const telegramHref = ref("");
const stepMsg = ref("");
const handedOff = ref(false);
const telegramBtn = ref(null);
// Mobile tab: "info" (instructions) | "pdf" (upload + preview). Desktop shows both.
const tab = ref("info");
let stepTimer = null;

const tabOn = "bg-surface text-ink shadow-sm ring-1 ring-brand";
const tabOff = "text-ink-soft hover:text-ink";
const btnOn = "cursor-pointer border border-transparent bg-brand text-brand-fg hover:bg-brand-hover";

const showPreview = computed(() => hasPreview.value && ["checking", "ok", "error"].includes(phase.value));
const errorMsg = computed(() => REASONS[errorKey.value] ?? DEFAULT_ERROR);
const errorHelp = computed(() => HELP[errorKey.value] ?? HELP_DEFAULT);
const busy = computed(() => phase.value === "checking");
const tabBadge = computed(() => {
  if (phase.value === "checking") return { cls: "bg-brand animate-pulse motion-reduce:animate-none", label: "verificando" };
  if (phase.value === "ok") return { cls: "bg-ok-icon", label: "verificado" };
  if (phase.value === "error") return { cls: "bg-err-icon", label: "con error" };
  return null;
});
const previewRing = computed(() => {
  if (phase.value === "ok") {
    return "ring-ok-icon";
  }
  if (phase.value === "error") {
    return "ring-err-icon";
  }
  return "ring-line-strong";
});

function startSteps(totalMs) {
  let i = 0;
  stepMsg.value = STEPS[0];
  stepTimer = setInterval(() => {
    i = Math.min(i + 1, STEPS.length - 1);
    stepMsg.value = STEPS[i];
  }, totalMs / STEPS.length);
}

function stopSteps() {
  clearInterval(stepTimer);
  stepTimer = null;
  stepMsg.value = "";
}

// A PDF dropped outside the drop area would make the browser open it and
// leave this page, losing the one-time code in the URL.
function blockStrayDrop(event) {
  event.preventDefault();
}

onMounted(() => {
  window.addEventListener("dragover", blockStrayDrop);
  window.addEventListener("drop", blockStrayDrop);
});

onBeforeUnmount(() => {
  stopSteps();
  window.removeEventListener("dragover", blockStrayDrop);
  window.removeEventListener("drop", blockStrayDrop);
});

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
  handedOff.value = false;
}

function fail(reason) {
  errorKey.value = reason;
  statusMsg.value = "";
  phase.value = "error";
}

function isPdf(file) {
  return file.type === "application/pdf" || /\.pdf$/i.test(file.name);
}

async function processFile(file) {
  if (!file || !code || busy.value) {
    return;
  }

  fileName.value = file.name;
  tab.value = "pdf";
  hideResult();
  errorKey.value = "";
  if (!isPdf(file)) {
    hasPreview.value = false;
    fail("not_pdf");
    return;
  }
  if (file.size > MAX_BYTES) {
    hasPreview.value = false;
    fail("too_big");
    return;
  }
  hasPreview.value = true;
  previewFailed.value = false;
  previewReady.value = false;
  phase.value = "checking";
  statusMsg.value = "Verificando el PDF…";
  stepMsg.value = STEPS[0];

  try {
    const bytes = new Uint8Array(await readBytes(file));
    // The check runs right away; the preview is best effort and must not block it.
    const check = checkFile(bytes);
    check.catch(() => {}); // handled below through Promise.all
    await renderFirstPage(bytes.slice(), previewCanvas.value, { workerSrc: workerUrl }).then(
      () => {
        previewReady.value = true;
      },
      () => {
        previewFailed.value = true;
      },
    );

    // Scan effect and its minimum duration start once the PDF is on screen.
    const minMs = checks++ === 0 ? CHECK_MIN_MS : RETRY_MIN_MS;
    startSteps(minMs);
    const [outcome] = await Promise.all([
      check,
      new Promise((resolve) => setTimeout(resolve, minMs)),
    ]);
    stopSteps();
    if (!outcome.ok) {
      fail(outcome.reason);
      return;
    }

    statusMsg.value = "Justificante verificado. Ya puedes volver a Telegram.";
    telegramHref.value = telegramLink(cfg.botUsername, outcome.h, outcome.mac);
    phase.value = "ok";
    // Keyboard and screen-reader users land on the next action.
    await nextTick();
    telegramBtn.value?.focus();
  } catch {
    stopSteps();
    fail("");
  }
}

function onFileChange(event) {
  const file = event.target.files?.[0];
  // Reset so choosing the same file again still fires a change event.
  event.target.value = "";
  processFile(file);
}

function onDragLeave(event) {
  if (!event.currentTarget.contains(event.relatedTarget)) {
    dragging.value = false;
  }
}

function onDrop(event) {
  dragging.value = false;
  processFile(event.dataTransfer?.files?.[0]);
}

// Opens the picker straight away; the current result stays if the dialog is cancelled.
function pickAnother() {
  fileInput.value?.click();
}

function onTabKey(event) {
  const order = ["info", "pdf"];
  let i = order.indexOf(tab.value);
  if (event.key === "ArrowRight") i = (i + 1) % 2;
  else if (event.key === "ArrowLeft") i = (i + 1) % 2;
  else if (event.key === "Home") i = 0;
  else if (event.key === "End") i = 1;
  else return;
  event.preventDefault();
  tab.value = order[i];
  nextTick(() => document.getElementById(`tab-${order[i]}`)?.focus());
}
</script>

<template>
  <main
    class="page-pad flex min-h-dvh items-start justify-center bg-canvas text-ink lg:items-center"
  >
    <section
      class="w-full max-w-xl rounded-xl sm:max-w-2xl bg-surface p-4 shadow-sm ring-1 ring-line sm:p-8 lg:max-w-6xl"
      aria-labelledby="app-title"
    >
      <h1 id="app-title" class="flex items-center gap-3 text-2xl font-semibold tracking-tight">
        <svg aria-hidden="true" viewBox="0 0 32 32" class="h-8 w-8 shrink-0" fill="none" stroke-linecap="round" stroke-linejoin="round"><circle cx="16" cy="16" r="14" class="stroke-brand" stroke-width="2"/><circle cx="16" cy="16" r="10" class="stroke-gold" stroke-width="1.5" stroke-dasharray="2 2.4"/><path d="m11.5 16.5 3 3 6-6.5" class="stroke-brand" stroke-width="2.2"/></svg>
        Verifica tu justificante
      </h1>

      <div
        role="tablist"
        aria-label="Secciones"
        class="mt-4 grid grid-cols-2 gap-1 rounded-lg bg-sunken p-1 lg:hidden"
        @keydown="onTabKey"
      >
        <button
          id="tab-info"
          type="button"
          role="tab"
          aria-controls="panel-info"
          :aria-selected="tab === 'info'"
          :tabindex="tab === 'info' ? 0 : -1"
          :class="tab === 'info' ? tabOn : tabOff"
          class="min-h-11 rounded-md px-3 py-2 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
          @click="tab = 'info'"
        >
          Cómo funciona
        </button>
        <button
          id="tab-pdf"
          type="button"
          role="tab"
          aria-controls="panel-pdf"
          :aria-selected="tab === 'pdf'"
          :tabindex="tab === 'pdf' ? 0 : -1"
          :class="tab === 'pdf' ? tabOn : tabOff"
          class="inline-flex items-center justify-center gap-2 min-h-11 rounded-md px-3 py-2 text-sm font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
          @click="tab = 'pdf'"
        >
          Verificar PDF
          <template v-if="tabBadge">
            <span aria-hidden="true" class="h-2 w-2 rounded-full" :class="tabBadge.cls"></span>
            <span class="sr-only">{{ tabBadge.label }}</span>
          </template>
        </button>
      </div>

      <div class="mt-5 lg:mt-6 lg:grid lg:grid-cols-2 lg:items-start lg:gap-10">
        <div
          id="panel-info"
          role="tabpanel"
          aria-labelledby="tab-info"
          :class="tab === 'info' ? 'block' : 'hidden lg:block'"
        >
          <h2 class="text-base font-semibold">Tus datos no salen de tu navegador</h2>
          <p class="mt-1 text-sm text-ink-soft text-pretty">Así se verifica tu justificante, paso a paso:</p>

          <ol role="list" class="mt-4 list-none space-y-4 text-base text-ink">
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand text-sm font-semibold text-brand-fg">1</span>
            <p class="pt-0.5">Descarga tu justificante en <a href="https://ips.redsara.es" target="_blank" rel="noopener noreferrer" class="font-semibold underline underline-offset-2 hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand">ips.redsara.es<span class="sr-only"> (se abre en una pestaña nueva)</span></a>: entra en <strong class="font-semibold text-ink">Mis inscripciones</strong> y pulsa el botón <strong class="font-semibold text-ink">«Justificante de Registro»</strong>.</p>
          </li>
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand text-sm font-semibold text-brand-fg">2</span>
            <p class="pt-0.5">El PDF se lee en tu navegador. <strong class="font-semibold text-ink">No se sube</strong> y la página no tiene permiso de red.</p>
          </li>
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand text-sm font-semibold text-brand-fg">3</span>
            <p class="pt-0.5">Se comprueba la <strong class="font-semibold text-ink">firma electrónica de la FNMT</strong> (Fábrica Nacional de Moneda y Timbre): que el documento no fue modificado y que lo emitió la entidad esperada.</p>
          </li>
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand text-sm font-semibold text-brand-fg">4</span>
            <p class="pt-0.5">Se leen localmente <strong class="font-semibold text-ink">solo los campos necesarios</strong>: NIF/NIE, nombre, cuerpo, forma de acceso y año.</p>
          </li>
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand text-sm font-semibold text-brand-fg">5</span>
            <p class="pt-0.5">Con ellos se calcula una <strong class="font-semibold text-ink">huella irreversible</strong>, un código que no permite recuperar tus datos, y un código de autenticación ligado a tu enlace de un solo uso. Nombre y NIF no se guardan ni se envían.</p>
          </li>
          <li class="flex gap-3">
            <span aria-hidden="true" class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-brand text-sm font-semibold text-brand-fg">6</span>
            <p class="pt-0.5">Al pulsar «Volver a Telegram» <strong class="font-semibold text-ink">solo viajan la huella y el código de autenticación</strong> al bot. Nunca el PDF ni tus datos.</p>
          </li>
          </ol>

          <p class="mt-5 rounded-md bg-brand-tint p-3 text-base text-ink ring-1 ring-brand-line">
            Puedes comprobarlo: <a href="https://github.com/scmanjarrez/Verificador-Aprobados-Telegram-Bot/tree/master/web-offline" target="_blank" rel="noopener noreferrer" class="font-semibold underline underline-offset-2 hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand">el código es abierto<span class="sr-only"> (se abre en una pestaña nueva)</span></a> y puedes desconectarte de internet antes de elegir el PDF.
          </p>

          <div class="sticky bottom-0 -mx-4 mt-6 border-t border-line bg-surface px-4 pt-3 pb-[max(0.25rem,env(safe-area-inset-bottom))] sm:-mx-8 sm:px-8 lg:hidden">
            <p v-if="!code" class="rounded-md bg-warn-bg p-3 text-base text-warn-fg ring-1 ring-warn-line">
              {{ NO_CODE.title }} {{ NO_CODE.help }}
            </p>
            <button
              v-else-if="phase === 'idle'"
              type="button"
              :class="btnOn"
              class="flex w-full items-center justify-center rounded-md px-5 py-3 text-base font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              @click="pickAnother"
            >
              Cargar PDF
            </button>
            <button
              v-else
              type="button"
              :class="btnOn"
              class="flex w-full items-center justify-center rounded-md px-5 py-3 text-base font-semibold"
              @click="tab = 'pdf'"
            >
              Ver resultado
            </button>
          </div>
        </div>

        <div
          id="panel-pdf"
          role="tabpanel"
          aria-labelledby="tab-pdf"
          :class="tab === 'pdf' ? 'flex' : 'hidden lg:flex'"
          class="flex-col gap-3 lg:sticky lg:top-8 lg:border-l lg:border-line lg:pl-10"
        >
          <h2 class="text-xl font-semibold">Cargar tu justificante</h2>
          <p v-if="code && phase === 'idle'" class="-mt-1 text-sm text-ink-soft text-pretty">
            Se descarga en ips.redsara.es: Mis inscripciones, botón «Justificante de Registro».
          </p>

          <input
            id="file"
            ref="fileInput"
            type="file"
            accept="application/pdf"
            :disabled="!code || busy"
            tabindex="-1"
            class="sr-only"
            @change="onFileChange"
          />

          <p id="status" role="status" aria-live="polite" class="sr-only">{{ statusMsg }}</p>
          <p v-if="busy" aria-hidden="true" class="text-sm text-ink-soft">{{ stepMsg }}</p>

          <div
            v-if="phase === 'error'"
            role="alert"
            class="flex gap-3 rounded-md bg-err-bg p-3 text-base text-err-fg ring-1 ring-err-line"
          >
            <svg aria-hidden="true" viewBox="0 0 24 24" class="h-6 w-6 shrink-0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 7.5v5.5M12 16.5v.01"/></svg>
            <div>
              <p class="font-semibold">No se pudo verificar</p>
              <p class="mt-0.5">{{ errorMsg }}</p>
              <p class="mt-1 text-err-fg">{{ errorHelp }}</p>
              <p class="mt-2 text-err-fg">
                <strong class="font-semibold">¿Sigue fallando?</strong>
                Vuelve al bot en Telegram (@{{ cfg.botUsername }}) y pide un enlace nuevo con /start.
              </p>
              <button
                type="button"
                class="mt-3 inline-flex min-h-11 cursor-pointer items-center rounded-md border border-err-line px-4 text-base font-semibold hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                @click="pickAnother"
              >
                Elegir otro PDF
              </button>
            </div>
          </div>

          <div
            v-if="phase === 'ok'"
            class="rounded-md bg-ok-bg p-3 text-base text-ok-fg ring-1 ring-ok-line"
          >
            <div class="flex gap-3">
              <svg aria-hidden="true" viewBox="0 0 24 24" class="seal h-8 w-8 shrink-0" fill="none" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10.5" stroke="currentColor" stroke-width="1.8"/><circle cx="12" cy="12" r="7.6" class="stroke-gold" stroke-width="1.3" stroke-dasharray="1.6 1.9"/><path class="seal-tick" pathLength="1" d="m8.2 12.4 2.6 2.6 5-5.4" stroke="currentColor" stroke-width="2"/></svg>
              <div>
                <p class="text-lg font-semibold">Justificante verificado</p>
                <p class="mt-0.5">{{ OK_MSG }}</p>
              </div>
            </div>
            <p class="mt-3 text-ok-fg">
              Pulsa el botón para volver al bot.
              <strong class="font-semibold">Si Telegram muestra INICIAR (START), púlsalo</strong>
              para que el bot reciba el resultado.
            </p>
            <a
              ref="telegramBtn"
              :href="telegramHref"
              :class="btnOn"
              class="mt-3 block w-full rounded-md px-4 py-3 text-center text-base font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              @click="handedOff = true"
            >
              Volver a Telegram
            </a>
            <p v-if="handedOff" role="status" class="mt-3 text-ok-fg">
              Listo. Cuando el bot responda en Telegram puedes cerrar esta pestaña. Si no se abrió Telegram, pulsa el botón otra vez.
            </p>
            <button
              type="button"
              class="mt-2 inline-flex min-h-11 cursor-pointer items-center rounded-md px-1 text-base font-semibold underline underline-offset-2 hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              @click="pickAnother"
            >
              Elegir otro PDF
            </button>
          </div>

          <div
            v-show="!showPreview"
            class="flex min-h-72 w-full flex-col items-center justify-center gap-4 rounded-lg border-2 border-dashed p-6 text-center transition-colors lg:aspect-[3/4] lg:max-h-[min(34rem,calc(100dvh-16rem))]"
            :class="dragging ? 'border-brand bg-brand-tint' : code ? 'border-brand-line bg-sunken' : 'border-line-strong bg-sunken'"
            @dragover.prevent="code && !busy && (dragging = true)"
            @dragleave="onDragLeave"
            @drop.prevent="onDrop"
          >
            <template v-if="code">
              <svg aria-hidden="true" viewBox="0 0 24 24" class="h-14 w-14 text-brand" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/></svg>
              <button
                type="button"
                :class="btnOn"
                class="inline-flex items-center rounded-md px-6 py-3 text-base font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                @click="pickAnother"
              >
                Cargar PDF
              </button>
              <p class="max-w-xs text-base text-ink-soft text-pretty">
                Elige el PDF que descargaste de ips.redsara.es.<span class="hidden pointer-fine:inline"> También puedes arrastrarlo aquí.</span>
              </p>
            </template>
            <template v-else>
              <svg aria-hidden="true" viewBox="0 0 24 24" class="h-10 w-10 text-warn-icon shrink-0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 7.5v5.5M12 16.5v.01"/></svg>
              <p class="max-w-xs text-base font-semibold text-pretty">{{ NO_CODE.title }}</p>
              <p class="max-w-xs text-sm text-ink-soft text-pretty">{{ NO_CODE.help }}</p>
            </template>
          </div>

          <div
            v-show="showPreview"
            class="relative overflow-hidden rounded-md bg-sunken ring-1"
            :class="previewRing"
          >
            <canvas
              ref="previewCanvas"
              v-show="previewReady"
              class="preview-canvas mx-auto block max-w-full max-h-[min(28rem,65dvh)] lg:max-h-[min(30rem,calc(100dvh-24rem))]"
              aria-label="Vista previa del justificante (solo en tu dispositivo)"
            ></canvas>
            <p v-if="!previewReady && !previewFailed" class="flex aspect-[3/4] max-h-72 items-center justify-center p-4 text-center text-sm text-ink-soft">
              Cargando vista previa…
            </p>
            <p v-if="previewFailed" class="flex aspect-[3/4] max-h-72 items-center justify-center p-4 text-center text-sm text-ink-soft">
              No se pudo mostrar la vista previa. La verificación continúa igualmente.
            </p>
            <div v-if="phase === 'checking' && previewReady" class="absolute inset-0" aria-hidden="true">
              <div class="scan-grid absolute inset-0"></div>
              <div class="scan-bar"></div>
            </div>
          </div>
          <p v-if="fileName && showPreview" :title="fileName" class="truncate text-sm text-ink">{{ fileName }}</p>
        </div>
      </div>
    </section>
  </main>
</template>
