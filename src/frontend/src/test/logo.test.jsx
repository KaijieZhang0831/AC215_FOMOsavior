// The logo on the page is the team's file (public/logo/, drawn by Jacky): every shape, unchanged, and nothing
// else. The page draws it inline only to move its eyes; these tests fail when the two drift apart or when the
// file gains anything a drawing does not need.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import Logo, { Mascot } from "../components/Logo.jsx";
import { LOGO, LOGO_SOURCE, parseLogo } from "../logo.js";
import darkGround from "../../public/logo/fomosavior_logo_pill_eyes_dark_bg.svg?raw";
import favicon from "../../public/favicon.svg?raw";

// the style sheet as text (Vitest hands a test an empty string for an imported .css file)
const styles = fs.readFileSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../styles.css"), "utf8");

const SHAPES = ["polyline", "circle", "rect", "polygon", "path", "ellipse"];
const parse = (text) => new DOMParser().parseFromString(text, "image/svg+xml").documentElement;
const attrs = (el) => Object.fromEntries([...el.attributes].filter((a) => a.name !== "class").map((a) => [a.name, a.value]));
const shapes = (root) => [...root.children].filter((el) => SHAPES.includes(el.tagName)).map((el) => [el.tagName, attrs(el)]);

describe("the logo", () => {
  it("is drawn from the team's file, shape for shape", () => {
    const { container } = render(<Logo />);
    const drawn = container.querySelector("svg");
    const file = parse(LOGO_SOURCE);
    expect(shapes(drawn)).toEqual(shapes(file));
    expect(shapes(drawn).length).toBeGreaterThanOrEqual(10);
    expect(drawn.getAttribute("viewBox")).toBe(file.getAttribute("viewBox"));
    expect(drawn).toHaveAttribute("aria-label", "FOMOsavior");
  });

  it("has two eyes that can move, and its face is the mascot", () => {
    expect(LOGO.shapes.filter((s) => s.eye)).toHaveLength(2);
    const { container } = render(<><Logo busy /><Mascot /></>);
    expect(container.querySelectorAll(".logo-svg.is-busy .logo-eye")).toHaveLength(2);
    const face = container.querySelector(".mascot svg");
    expect(face.querySelectorAll(".logo-eye")).toHaveLength(2);
    expect(shapes(face)).toEqual(shapes(parse(LOGO_SOURCE)).slice(3, 8));   // the two pills, their eyes, the M
    expect(container.querySelector(".mascot")).toHaveAttribute("aria-hidden", "true");
  });

  it("holds plain shapes only: no script, style, link, image, handler or outside address", () => {
    for (const text of [LOGO_SOURCE, darkGround, favicon]) {
      const root = parse(text);
      expect(root.tagName).toBe("svg");
      for (const el of root.querySelectorAll("*")) {
        expect(["title", ...SHAPES]).toContain(el.tagName);
        for (const { name, value } of el.attributes) {
          expect(name).not.toMatch(/^on|href|style/i);
          expect(value).not.toMatch(/url\(|javascript:|https?:|data:/i);
        }
      }
      expect(text.match(/https?:\/\/[^"\s]+/g)).toEqual(["http://www.w3.org/2000/svg"]);   // the namespace, nothing loaded
    }
  });

  it("leaves out what a drawing does not need, should the file ever gain it", () => {
    const logo = parseLogo(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><script>alert(1)</script>
      <image href="https://example.org/x.png"/><rect x="1" y="1" width="2" height="2" fill="url(#g)" onclick="alert(1)"/>
      <foreignObject><a href="https://example.org">x</a></foreignObject></svg>`);
    expect(logo.shapes).toEqual([{ tag: "rect", props: { x: "1", y: "1", width: "2", height: "2" }, eye: false }]);
    expect(logo.mascot).toBeNull();                                      // no face found: the page shows no mascot
  });

  it("sits on the ground the team drew it for, in the header and in the mascot's tile", () => {
    const [ground, ...rest] = shapes(parse(darkGround));
    expect(rest).toEqual(shapes(parse(LOGO_SOURCE)));                    // the dark variant: the same logo on a ground
    const colour = ground[1].fill.toLowerCase();
    expect(styles).toContain(`--brand-bg: ${colour};`);
    expect(styles).toMatch(new RegExp(`\\.mascot \\{[^}]*background: ${colour};`));
  });

  it("gives the tab an icon cut from the logo: its first pill and eye", () => {
    const [ground, pill, eye] = shapes(parse(favicon));
    const logo = shapes(parse(LOGO_SOURCE));
    expect(pill).toEqual(logo[3]);
    expect(eye).toEqual(logo[4]);
    expect(ground[1].fill).toBe(shapes(parse(darkGround))[0][1].fill);
  });
});
