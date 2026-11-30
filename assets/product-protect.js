/**
 * SportWear product page: light deterrents against copying the product photos and the description.
 *
 * They slow down casual copying; they are not a lock (the photos are on the CDN and in the page source),
 * so they must never cost a customer anything. What they do and don't do:
 *
 * - Photos: inside [data-protect-media] (the product gallery tiles and the zoom dialog) a right click or a
 *   long press opens no context menu, and an image can't be dragged out of the page. The iOS "Save image"
 *   sheet is turned off in CSS (-webkit-touch-callout: none, snippets/product-media.liquid). Only a context
 *   menu that follows a pointer press on the photo is blocked: the keyboard's context-menu key, keyboard
 *   use of the zoom button, pinch zoom, scrolling and swiping all work as before. Text selection is never
 *   blocked anywhere.
 * - Description: copying more than MIN_CHARS characters of a [data-copy-guard] element (the product
 *   description) adds a blank line and "<label> <url>" to the copied text, in the shopper's language
 *   (data-copy-label, data-copy-url: products.copy_source and the page's canonical URL). Short copies (a
 *   size, a fabric name) are left alone.
 */

const MEDIA_SCOPE = '[data-protect-media]';
const COPY_SCOPE = '[data-copy-guard]';
const MIN_CHARS = 80;
/** A context menu this soon after a press on a photo comes from that press (right button or long press). */
const POINTER_WINDOW_MS = 1500;

/** @param {EventTarget | null} target */
const inScope = (target, selector) => (target instanceof Element ? target.closest(selector) : null);

let lastMediaPress = -Infinity;

document.addEventListener(
  'pointerdown',
  (event) => {
    if (inScope(event.target, MEDIA_SCOPE)) lastMediaPress = event.timeStamp;
  },
  { capture: true, passive: true },
);

document.addEventListener('contextmenu', (event) => {
  if (!inScope(event.target, MEDIA_SCOPE)) return;
  if (event.timeStamp - lastMediaPress > POINTER_WINDOW_MS) return;
  event.preventDefault();
});

document.addEventListener('dragstart', (event) => {
  if (event.target instanceof HTMLImageElement && inScope(event.target, MEDIA_SCOPE)) event.preventDefault();
});

/** @param {string} value */
const escapeHTML = (value) =>
  value.replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);

document.addEventListener('copy', (event) => {
  const selection = document.getSelection();
  if (!event.clipboardData || !selection || selection.isCollapsed || selection.rangeCount === 0) return;

  const guard = [...document.querySelectorAll(COPY_SCOPE)].find((element) => selection.containsNode(element, true));
  if (!guard) return;

  const text = selection.toString();
  if (text.trim().length <= MIN_CHARS) return;

  const label = guard.getAttribute('data-copy-label') || '';
  const url = guard.getAttribute('data-copy-url') || window.location.href;
  const source = `${label} ${url}`.trim();

  const holder = document.createElement('div');
  for (let index = 0; index < selection.rangeCount; index += 1) {
    holder.append(selection.getRangeAt(index).cloneContents());
  }

  event.clipboardData.setData('text/plain', `${text}\n\n${source}`);
  event.clipboardData.setData(
    'text/html',
    `${holder.innerHTML}<p>${escapeHTML(label)} <a href="${escapeHTML(url)}">${escapeHTML(url)}</a></p>`,
  );
  event.preventDefault();
});
