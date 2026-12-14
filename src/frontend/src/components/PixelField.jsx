// The hero's pixel field: noise and signal. Small violet squares at the left and right edges of the hero (the
// noise), thinning out before the text column, and a few accent squares among them (the signal), after the pixel
// pupils of the team's logo. Static: no animation. Decorative only (aria-hidden, no pointer events), drawn inline,
// so it loads nothing.
//
// The squares are 8 px on a 16 px grid and keep their size at every width: each side is a fixed drawing anchored
// to its outer edge, inside a box 20% of the hero's width (styles.css), so the middle 60% stays clear.

const CELL = 16;
const SIZE = 8;
const COLS = 26;            // 416 px from the outer edge
const ROWS = 48;            // 768 px down
const SIGNAL = { left: [[10, 13], [13, 30]], right: [[9, 18], [12, 33], [14, 9]] };   // [column, row]

// a small seeded generator, so the field is the same on every load (and in every screenshot)
function random(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// noise: dense at the outer edge, none at the inner one; opacity 5% to 30%
function noise(seed) {
  const next = random(seed);
  const out = [];
  for (let c = 0; c < COLS; c += 1) {
    const edge = 1 - c / COLS;                       // 1 at the outer edge, 0 at the inner one
    for (let r = 0; r < ROWS; r += 1) {
      const fade = r > ROWS - 10 ? (ROWS - r) / 10 : 1;   // thinner towards the foot of the hero
      if (next() < 0.5 * edge ** 1.7 * fade) {
        out.push({ c, r, o: +(0.05 + 0.25 * edge ** 1.2 * (0.45 + 0.55 * next())).toFixed(3) });
      }
    }
  }
  return out;
}

const SIDES = { left: noise(7), right: noise(19) };
const WIDTH = COLS * CELL;
const HEIGHT = ROWS * CELL;

function Side({ side }) {
  // x is counted from the outer edge: the left side draws left to right, the right side right to left
  const x = (c) => (side === "left" ? c * CELL + (CELL - SIZE) / 2 : WIDTH - c * CELL - (CELL + SIZE) / 2);
  const y = (r) => r * CELL + (CELL - SIZE) / 2;
  return (
    <div className={`pixel-side pixel-${side}`}>
      <svg width={WIDTH} height={HEIGHT} viewBox={`0 0 ${WIDTH} ${HEIGHT}`} focusable="false">
        <g className="pixel-noise">
          {SIDES[side].map(({ c, r, o }) => <rect key={`${c}-${r}`} x={x(c)} y={y(r)} width={SIZE} height={SIZE} opacity={o} />)}
        </g>
        <g className="pixel-signal">
          {SIGNAL[side].map(([c, r]) => <rect key={`${c}-${r}`} x={x(c)} y={y(r)} width={SIZE} height={SIZE} />)}
        </g>
      </svg>
    </div>
  );
}

export default function PixelField() {
  return (
    <div className="pixel-field" aria-hidden="true">
      <Side side="left" />
      <Side side="right" />
    </div>
  );
}

// for the tests: how many squares of each kind, and the opacity range of the noise
export const PIXELS = {
  noise: SIDES.left.length + SIDES.right.length,
  signal: SIGNAL.left.length + SIGNAL.right.length,
  opacity: [Math.min(...[...SIDES.left, ...SIDES.right].map((p) => p.o)), Math.max(...[...SIDES.left, ...SIDES.right].map((p) => p.o))],
};
