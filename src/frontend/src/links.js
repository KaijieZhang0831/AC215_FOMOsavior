// Links built from data the page does not control (sources, posts): only plain http(s) addresses become links,
// so a javascript: or data: URL in a response is shown as text, never followed.
export function safeHref(url) {
  if (typeof url !== "string" || !url) return null;
  try {
    const u = new URL(url);
    return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
  } catch {
    return null;
  }
}
