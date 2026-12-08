// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
// A QR drawn in the browser as SVG: the text (a TOTP secret) goes nowhere else.
import { html } from "/static/js/lib.js";
import { qrcode } from "/static/vendor/qrcode-generator.js";

const QUIET = 4;  // blank modules around the code; scanners need them

export function QrCode({ text, label }) {
  const qr = qrcode(0, "M");  // 0 = smallest size that fits
  qr.addData(text);
  qr.make();
  const n = qr.getModuleCount(), side = n + 2 * QUIET;
  let path = "";
  for (let r = 0; r < n; r++)
    for (let c = 0; c < n; c++)
      if (qr.isDark(r, c)) path += `M${c + QUIET} ${r + QUIET}h1v1h-1z`;
  // Always black on white, night mode included: many scanners cannot read it inverted.
  return html`<svg class="qr" viewBox=${`0 0 ${side} ${side}`} role="img" aria-label=${label} shape-rendering="crispEdges">
    <rect width=${side} height=${side} fill="#fff" /><path d=${path} fill="#000" /></svg>`;
}
