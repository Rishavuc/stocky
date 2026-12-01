# Diagram style guide (cartoon sticker)

Every diagram in `docs/assets/` is a hand-written, self-contained animated SVG that renders on GitHub inside `<img>`.

## Hard rules (GitHub renders SVG in a sandbox)
- No `<script>`, no external fonts, images, or `@import`. Animation only via CSS `@keyframes` in an inline `<style>` or SMIL (`<animate>`, `<animateMotion>`).
- `xmlns="http://www.w3.org/2000/svg"`, explicit `viewBox`, `width="100%"`-friendly. Width 960, height as needed.
- Must parse as valid XML (`xmllint --noout file.svg`).
- Keep each file under ~60 KB.
- Respect `@media (prefers-reduced-motion: reduce) { * { animation: none !important; } }`.

## Look
- Background: rounded card `#FFF8E7` (cream paper) with `rx="28"`, 4px ink border `#1F1B2E`. Optional faint dotted grid.
- Ink: `#1F1B2E` for every outline and text. Stroke width 3 to 4, `stroke-linejoin="round"`, `stroke-linecap="round"`.
- Fills (pastel): mint `#B8F2D0`, sky `#BFE3FF`, butter `#FFE08A`, peach `#FFC4A8`, lilac `#D9C8FF`, pink `#FFB8D9`. Accent green `#22C55E` (gain) and red `#EF4444` (loss).
- Sticker shadow: duplicate each box shape offset by (6, 6) filled solid `#1F1B2E`, drawn behind the box.
- Boxes: `rx="18"`, a small emoji or simple drawn icon on the left, bold title, one short subtitle in smaller text.
- Font: `font-family="'Comic Sans MS','Chalkboard SE','Comic Neue','Marker Felt',ui-rounded,system-ui,sans-serif"`. Titles 20 to 22px bold, labels 13 to 15px.
- Diagram title at top in a butter-coloured "tape" label slightly rotated (-2deg).

## Motion (playful but calm)
- Nodes: gentle bob, `translateY` 0 to -4px, 3s ease-in-out infinite, staggered `animation-delay`. Use `transform-box: fill-box; transform-origin: center`.
- Arrows: dashed ink paths (`stroke-dasharray: 8 8`) with `stroke-dashoffset` animation so dashes march along the flow direction; arrowheads as `<marker>`.
- Packets: small coloured circles or emoji riding along key paths with `<animateMotion>` (dur 3 to 5s, repeatCount indefinite).
- Optional little "wiggle" (rotate -2deg to 2deg) on the title tape.
- Never flash or strobe.

## Content rules
- Only show components that exist in the code. Read the files before drawing.
- Labels short (2 to 4 words). Use real names (`ws_gateway`, `alert_engine`, `/v1/estimates`).
- No em dashes in any text.
