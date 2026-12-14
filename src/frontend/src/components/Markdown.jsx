// An answer's text with the light markdown a model writes: paragraphs, line breaks, bullet and numbered lists,
// short headings, **bold**, *italic*, `code` and fenced code. Built as React elements from plain text, so markup
// or a link inside an answer is shown as the characters it is: nothing is run, loaded or followed.
// (No lookbehind in the patterns: older iPhone browsers refuse a script that contains one.)
const INLINE = /\*\*([^*\n]+?)\*\*|`([^`\n]+?)`|\*([^\s*][^*\n]*?)\*/;
const BULLET = /^\s*[-*•]\s+(.*)$/;
const NUMBERED = /^\s*(\d{1,3})[.)]\s+(.*)$/;
const HEADING = /^\s{0,3}#{1,6}\s+(.*)$/;
const FENCE = /^\s*```/;

export function blocks(text) {
  const out = [];
  let para = null;
  let list = null;
  let code = null;
  for (const line of String(text ?? "").replace(/\r\n?/g, "\n").split("\n")) {
    if (code) {
      if (FENCE.test(line)) code = null;
      else code.lines.push(line);
      continue;
    }
    if (FENCE.test(line)) {
      code = { type: "code", lines: [] };
      out.push(code);
      para = list = null;
      continue;
    }
    if (!line.trim()) {
      para = list = null;
      continue;
    }
    let m;
    if ((m = HEADING.exec(line))) {
      out.push({ type: "heading", text: m[1] });
      para = list = null;
    } else if ((m = BULLET.exec(line))) {
      if (!list || list.type !== "ul") out.push((list = { type: "ul", items: [] }));
      list.items.push(m[1]);
      para = null;
    } else if ((m = NUMBERED.exec(line))) {
      if (!list || list.type !== "ol") out.push((list = { type: "ol", start: Number(m[1]), items: [] }));
      list.items.push(m[2]);
      para = null;
    } else if (list && /^\s{2,}\S/.test(line)) {
      list.items[list.items.length - 1] += ` ${line.trim()}`;        // a list item that runs on
    } else {
      list = null;
      if (!para) out.push((para = { type: "p", lines: [] }));
      para.lines.push(line);
    }
  }
  return out;
}

function inline(text, key) {
  const out = [];
  let rest = text;
  let n = 0;
  for (let m = INLINE.exec(rest); m; m = INLINE.exec(rest)) {
    if (m.index > 0) out.push(rest.slice(0, m.index));
    const k = `${key}.${n++}`;
    if (m[1] !== undefined) out.push(<strong key={k}>{m[1]}</strong>);
    else if (m[2] !== undefined) out.push(<code key={k}>{m[2]}</code>);
    else out.push(<em key={k}>{m[3]}</em>);
    rest = rest.slice(m.index + m[0].length);
  }
  if (rest) out.push(rest);
  return out;
}

export default function Markdown({ text, className = "" }) {
  return (
    <div className={`md ${className}`.trim()}>
      {blocks(text).map((b, i) => {
        if (b.type === "code") return <pre key={i} className="md-code">{b.lines.join("\n")}</pre>;
        if (b.type === "heading") return <p key={i} className="md-heading">{inline(b.text, i)}</p>;
        if (b.type === "ul") return <ul key={i}>{b.items.map((t, j) => <li key={j}>{inline(t, `${i}.${j}`)}</li>)}</ul>;
        if (b.type === "ol") {
          return <ol key={i} start={b.start}>{b.items.map((t, j) => <li key={j}>{inline(t, `${i}.${j}`)}</li>)}</ol>;
        }
        return (
          <p key={i}>
            {b.lines.map((line, j) => [j > 0 && <br key={`br${j}`} />, ...inline(line, `${i}.${j}`)])}
          </p>
        );
      })}
    </div>
  );
}
