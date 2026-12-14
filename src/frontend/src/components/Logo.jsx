// The logo, drawn inline from public/logo/fomosavior_logo_pill_eyes.svg (src/logo.js), and its face as a small
// mascot. The logo is light on dark, so both always sit on the logo's own dark ground: the header, the mascot's tile.
//
// `busy` is the page's real waiting state (App's `loading`): while a question is on its way the eyes look from
// side to side; otherwise they blink now and then. Pure CSS (styles.css), off with prefers-reduced-motion.
// It shows that the page waits, nothing more: there is no step-by-step progress to show.
import { LOGO } from "../logo.js";

function Shapes({ shapes }) {
  return shapes.map(({ tag: Tag, props, eye }, i) => (
    <Tag key={i} {...props} className={eye ? "logo-eye" : undefined} />
  ));
}

// `decorative`: a second copy (the foot's), hidden from assistive technology: the header's logo names the site.
export default function Logo({ busy = false, decorative = false }) {
  const name = decorative ? { "aria-hidden": "true", focusable: "false" } : { role: "img", "aria-label": "FOMOsavior" };
  return (
    <svg className={`logo-svg${busy ? " is-busy" : ""}`} viewBox={LOGO.viewBox} {...name}>
      {!decorative && <title>FOMOsavior</title>}
      <Shapes shapes={LOGO.shapes} />
    </svg>
  );
}

// Decorative: the text next to it says what is happening.
export function Mascot({ busy = false, size = "lg" }) {
  const face = LOGO.mascot;
  if (!face) return null;
  return (
    <span className={`mascot mascot-${size}${busy ? " is-busy" : ""}`} aria-hidden="true">
      <svg viewBox={face.viewBox} focusable="false"><Shapes shapes={face.shapes} /></svg>
    </span>
  );
}
