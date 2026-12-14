// The visual system as written in styles.css: the theme tokens, one accent, the monospace stack, and the rules
// against decoration (no gradients but the one glow behind the question field, no shadow but the one under it).
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// the style sheet as text (Vitest hands a test an empty string for an imported .css file)
const css = fs.readFileSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../styles.css"), "utf8")
  .replace(/\/\*[\s\S]*?\*\//g, "");                                  // comments may mention anything
const rules = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, selector, body]) => ({ selector: selector.trim(), body }));
const block = (selector) => rules.find((r) => r.selector === selector)?.body || "";   // the first rule with exactly this selector

describe("visual system", () => {
  it("uses the specified tokens in both themes", () => {
    const dark = block(":root");
    const light = block(':root[data-theme="light"]');
    const want = {
      dark: { bg: "#07080d", surface: "#0d0f16", "surface-2": "#131622", border: "#1d2130", "border-strong": "#2a2f42",
              text: "#f5f6f9", "text-2": "#b4bbcb", muted: "#8a93a8", accent: "#22e4f0", "accent-ink": "#04161a",
              "accent-soft": "rgba(34, 228, 240, 0.12)", noise: "#8b5cf6", warn: "#f5b544" },
      light: { bg: "#f5f6f9", surface: "#ffffff", "surface-2": "#eef0f4", border: "#e3e6ec", "border-strong": "#cdd2dc",
               text: "#0b0d17", "text-2": "#3a4152", muted: "#5b6478", accent: "#2f5fef", "accent-ink": "#ffffff",
               "accent-soft": "rgba(47, 95, 239, 0.12)" },
    };
    for (const [name, value] of Object.entries(want.dark)) expect(dark, name).toContain(`--${name}: ${value};`);
    for (const [name, value] of Object.entries(want.light)) expect(light, name).toContain(`--${name}: ${value};`);
    expect(dark).toContain('--mono: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;');
  });

  it("has no gradient but the glow behind the question field, and no shadow but the field's", () => {
    expect(css).not.toMatch(/linear-gradient/);
    const glows = rules.filter((r) => /radial-gradient/.test(r.body)).map((r) => r.selector);
    expect(glows).toEqual([".ask-wrap::before"]);
    expect(block(":root")).toMatch(/--field-glow: rgba\(34, 228, 240, 0\.(0\d|1[0-2])\);/);   // at most 12%
    const shadows = rules.filter((r) => /box-shadow/.test(r.body)).map((r) => r.selector);
    expect(shadows).toEqual([".ask-field", ".ask-field:focus-within"]);
  });

  it("keeps the radii: containers 16, the field 14, controls 10, chips 8", () => {
    expect(block(":root")).toMatch(/--radius: 16px;[\s\S]*--radius-field: 14px;[\s\S]*--radius-control: 10px;[\s\S]*--radius-chip: 8px;/);
    expect(block(".ask-field")).toContain("border-radius: var(--radius-field)");
    expect(block(".btn")).toContain("border-radius: var(--radius-control)");
    expect(block(".chip")).toContain("border-radius: var(--radius-chip)");
    expect(block(".card")).toContain("border-radius: var(--radius)");
  });

  it("sets numbers and repository names in monospace", () => {
    for (const selector of [".stat dd", ".area-count", "td.num, th.num", "td a", ".label", ".sql", ".data-range"]) {
      expect(block(selector), selector).toContain("font-family: var(--mono)");
    }
    expect(block("td a")).toContain("text-decoration: none");             // underlined on hover and focus only
  });
});
