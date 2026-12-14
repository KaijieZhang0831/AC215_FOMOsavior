// "Every answer shows its work.": what sits next to every answer, said once on the start page. No example answer:
// any numbers, SQL or sources shown here would be made up, and the real ones come with each answer.
const ITEMS = [
  { title: "SQL query", text: "The exact query behind the numbers.", d: "M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14" },
  { title: "Metric definition", text: "What was measured, and how.", d: "M4 20V10M10 20V4M16 20v-7M2 20h20" },
  { title: "Data window", text: "The dates the answer covers.", d: "M4 6h16v14H4zM4 10h16M9 3v4M15 3v4" },
  { title: "Sources", text: "The READMEs, release notes and posts it drew on.", d: "M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6" },
];

export default function HowItWorks() {
  return (
    <section className="how" aria-labelledby="how-title">
      <div className="section-head">
        <div>
          <h2 id="how-title" className="section-title">Every answer shows its work.</h2>
          <p className="section-sub">
            Next to each answer: the query, what was measured, the dates and the sources, so you can check it before you trust it.
          </p>
        </div>
      </div>
      <ul className="how-list">
        {ITEMS.map((item) => (
          <li key={item.title} className="how-item">
            <svg className="how-icon" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor"
                 strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
              <path d={item.d} />
            </svg>
            <h3 className="how-title">{item.title}</h3>
            <p className="how-text">{item.text}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}
