import * as pdfjs from "pdfjs-dist/legacy/build/pdf.mjs";

let worker = null;

/**
 * One pdf.js worker shared by every document in the page. Without it each
 * getDocument() spawns (and fetches the script for) its own worker, and the
 * preview and the field extraction run at the same time.
 * Returns undefined in Node (no workerSrc), where pdf.js uses its fake worker.
 * @param {string} [workerSrc] worker URL (browser only)
 * @returns {pdfjs.PDFWorker | undefined}
 */
export function sharedWorker(workerSrc) {
  if (!workerSrc) {
    return undefined;
  }
  pdfjs.GlobalWorkerOptions.workerSrc = workerSrc;
  if (!worker || worker.destroyed) {
    worker = new pdfjs.PDFWorker();
  }
  return worker;
}
