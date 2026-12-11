// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, useState } from "/static/js/lib.js";
import { t } from "/static/js/i18n.js";

// A "?" next to a field, with a bubble: on hover, on keyboard focus and on tap. The bubble is placed
// by the stylesheet under the nearest .hfield, so it never runs off a narrow screen (and the CSP
// forbids inline styles anyway). Never put one inside a <label>: a click on the label would reach it.
export function Help({ text }) {
  const [open, setOpen] = useState(false);
  const esc = e => {
    if (e.key !== "Escape") return;
    e.stopPropagation();  // closes the bubble, not the window around it
    setOpen(false); e.currentTarget.blur();
  };
  return html`<span class=${"help" + (open ? " open" : "")}>
    <button type="button" class="helpbtn" aria-label=${t("providers.help_button") + ": " + text} aria-expanded=${open ? "true" : "false"}
      onClick=${() => setOpen(!open)} onBlur=${() => setOpen(false)} onKeyDown=${esc}>?</button>
    <span class="bubble" aria-hidden="true">${text}</span>
  </span>`;
}
