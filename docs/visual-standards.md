# PiNAS Visual Standards

This document defines the default typography and icon conventions for future PiNAS UI development. These are **existing standards**, not a proposal to replace every current icon. Prioritise consistency, the lightweight Raspberry Pi footprint and fully offline operation.

## Typography

### Interface: Intel Clear Sans
- **Clear Sans** is the primary font for all user interface elements, including the login screen, navigation, headers, cards, labels, inputs, buttons, dialogs and settings.
- Use the existing CSS variable `var(--font-ui)`; never add a new per-component Google Fonts, CDN or `@import` declaration.
- The application includes self-hosted Clear Sans Regular (400), Medium (500–600) and Bold (700–900) files under `assets/fonts/`.

### Code, CLI-style data and logs: Adobe Source Code Pro
- **Source Code Pro** is the standard monospace font for code samples, terminal/CLI-style output, command snippets, log text, preformatted data and filesystem/configuration paths when rendered as code.
- Use the existing `var(--font-mono)` variable and semantic `<pre>`, `<code>`, `<kbd>` and `<samp>` markup when appropriate. Any custom log/CLI output widget should explicitly use this variable instead of relying on the interface font.
- The application embeds Source Code Pro Regular (400–600) and Bold (700–900) under `assets/fonts/`.

### Offline packaging and licence notices
- `src/pinas/web_ui.py` defines both `@font-face` families, and `src/pinas/http_api.py` serves fonts through a strict local allowlist.
- `tools/build_release.py` embeds the font data in the standalone `pinas.py` installer through `PINAS_FONT_ASSETS`; no separate font install or network lookup is needed.
- Preserve the existing notices: `assets/fonts/LICENSE-ClearSans.txt` (Apache 2.0) and `assets/fonts/LICENSE-SourceCodePro.md` (SIL Open Font License 1.1).
- Do not distribute font files separately when sharing a PiNAS build or patch; distribute only the installer/package through the normal release process.

## SVG icon library: andrsrxn/icons

**Preferred library for any new or replacement PiNAS control/icon:** [Andrés Raxón's andrsrxn icon set on Iconify](https://icon-sets.iconify.design/andrsrxn/).

- Iconify prefix: `andrsrxn`.
- Upstream source: https://github.com/andrsrxn/icons
- Licence: **MIT** — retain the upstream copyright/licence notice when redistributing icons; see https://github.com/andrsrxn/icons/blob/main/LICENSE.
- The user has already selected SVGs from this collection for existing PiNAS buttons. Retain their exact icons and behaviour unless an explicit replacement is requested.
- Prefer icons from this collection when implementing additional PiNAS functionality. If the user supplies a specific SVG, use that SVG rather than substituting a different pictogram.

### Implementation rules

1. Embed only the actual SVG(s) needed for the control, as inline markup/local source. **Do not** load Iconify packages, external scripts, the complete icon collection, or an icon CDN at runtime. PiNAS must remain usable on an isolated LAN without internet access.
2. Use the source icon's usual `viewBox="0 0 24 24"`, `fill="currentColor"` and/or `stroke="currentColor"` as applicable so PiNAS theme colours and hover states work automatically. Retain the original paths and any purposeful opacity.
3. Size ordinary action icons using existing shared button classes (typically **22 × 22 px**); use existing spacing, focus and hover conventions, not ad hoc styling. Maintain readable text beside action icons where the current view's design calls for it.
4. Icon-only buttons need an accessible name (`aria-label` and usually `title`); decorative inline SVGs should use `aria-hidden="true"`. Button actions must remain operable with keyboard and touch.
5. Follow existing severity semantics: standard outline actions use PiNAS accent hover styles, destructive actions retain the established red styling, and permission/password confirmations must not be removed to accommodate visual changes.
6. Keep the existing light/dark themes, responsive layout and PiNAS styling; do not introduce gradients or a second global icon or font system.

### Review checklist

Before merging icon or font changes, confirm the icon is from **andrsrxn** (or explicitly supplied by the user), font usage follows the two CSS variables, normal and hover/focus states render in light and dark themes, buttons and labels remain accessible, and the regenerated standalone `pinas.py` is reproducible when source markup changes.

This guide is a **future-work standard**. It does not automatically change or relicense icons already present in PiNAS.
