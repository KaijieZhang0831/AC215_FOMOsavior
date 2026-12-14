// The FOMOsavior logo as shapes, read from the file the site also serves (public/logo/, drawn by Jacky), so the
// page can draw it inline and move its two eyes. Nothing of the drawing is restated here: when that file changes,
// the page follows.
//
// Only plain shapes with plain attributes are taken over (the two lists below), and a paint is a hex colour or
// "none". A script, a style sheet, a link, an image, an event handler or a url() in the file is left out, and
// src/test/logo.test.jsx fails on any of them.
import source from "../public/logo/fomosavior_logo_pill_eyes.svg?raw";

const SHAPES = new Set(["polyline", "circle", "rect", "polygon", "path", "ellipse"]);
const ATTRS = {
  points: "points", cx: "cx", cy: "cy", r: "r", x: "x", y: "y", width: "width", height: "height", rx: "rx", ry: "ry",
  d: "d", transform: "transform", fill: "fill", stroke: "stroke",
  "stroke-width": "strokeWidth", "stroke-linejoin": "strokeLinejoin",
};
const PAINT = /^(none|#[0-9a-f]{3,8})$/i;
const VIEW_BOX = /^-?[\d.]+( -?[\d.]+){3}$/;

const num = (v) => Number.parseFloat(v);
const isPill = (s) => s.tag === "rect" && s.props.rx && s.props.fill === "none";
const inside = (eye, pill) => {
  const [ex, ey, px, py] = [num(eye.props.x), num(eye.props.y), num(pill.props.x), num(pill.props.y)];
  return ex >= px && ey >= py && ex + num(eye.props.width) <= px + num(pill.props.width)
    && ey + num(eye.props.height) <= py + num(pill.props.height);
};

// { viewBox, shapes: [{ tag, props, eye }], mascot: { viewBox, shapes } | null }
export function parseLogo(text) {
  const svg = new DOMParser().parseFromString(text, "image/svg+xml").documentElement;
  const shapes = [];
  for (const el of svg.children) {
    if (!SHAPES.has(el.tagName)) continue;          // <title>, and anything a drawing does not need
    const props = {};
    for (const { name, value } of el.attributes) {
      if (!ATTRS[name]) continue;
      if ((name === "fill" || name === "stroke") && !PAINT.test(value)) continue;
      props[ATTRS[name]] = value;
    }
    shapes.push({ tag: el.tagName, props, eye: false });
  }
  const pills = shapes.filter(isPill);
  for (const s of shapes) {
    s.eye = s.tag === "rect" && !s.props.rx && pills.some((p) => inside(s, p));   // the square in each "O"
  }
  const viewBox = VIEW_BOX.test(svg.getAttribute("viewBox") || "") ? svg.getAttribute("viewBox") : "0 0 1640 340";
  return { viewBox, shapes, mascot: mascotOf(shapes, pills) };
}

// The two "O"s with their eyes and the letter between them: the logo's face. Its frame is the two pills' outline.
function mascotOf(shapes, pills) {
  const eyes = shapes.filter((s) => s.eye);
  if (pills.length !== 2 || eyes.length !== 2) return null;
  const from = shapes.indexOf(pills[0]);
  const to = Math.max(shapes.indexOf(pills[1]), shapes.indexOf(eyes[1]));
  const half = Math.max(...pills.map((p) => num(p.props.strokeWidth) || 0)) / 2;
  const x0 = Math.min(...pills.map((p) => num(p.props.x))) - half;
  const y0 = Math.min(...pills.map((p) => num(p.props.y))) - half;
  const x1 = Math.max(...pills.map((p) => num(p.props.x) + num(p.props.width))) + half;
  const y1 = Math.max(...pills.map((p) => num(p.props.y) + num(p.props.height))) + half;
  if (![x0, y0, x1, y1].every(Number.isFinite)) return null;
  return { viewBox: `${x0} ${y0} ${x1 - x0} ${y1 - y0}`, shapes: shapes.slice(from, to + 1) };
}

export const LOGO_SOURCE = source;
export const LOGO = parseLogo(source);
