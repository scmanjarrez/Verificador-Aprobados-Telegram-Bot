import * as pdfjs from "pdfjs-dist/legacy/build/pdf.mjs";
import { sharedWorker } from "./pdf-worker.js";

const MAX_DPR = 2;

/**
 * Renders page 1 of a PDF into a canvas, scaled to maxWidth CSS pixels
 * times devicePixelRatio (capped at 2). The CSS scales it (w-full h-auto).
 * @param {Uint8Array|ArrayBuffer} bytes PDF content (copied, not transferred)
 * @param {HTMLCanvasElement} canvas target canvas
 * @param {{workerSrc?: string, maxWidth?: number}} [opts] worker URL and max CSS width
 * @returns {Promise<void>}
 */
export async function renderFirstPage(bytes, canvas, { workerSrc, maxWidth = 640 } = {}) {
  const doc = await pdfjs.getDocument({
    data: new Uint8Array(bytes),
    worker: sharedWorker(workerSrc),
  }).promise;
  try {
    const page = await doc.getPage(1);
    const base = page.getViewport({ scale: 1 });
    const dpr = Math.min(globalThis.devicePixelRatio || 1, MAX_DPR);
    const viewport = page.getViewport({ scale: (maxWidth / base.width) * dpr });
    canvas.width = Math.floor(viewport.width);
    canvas.height = Math.floor(viewport.height);
    const canvasContext = canvas.getContext("2d");
    await page.render({ canvasContext, viewport }).promise;
  } finally {
    await doc.destroy();
  }
}
