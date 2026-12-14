// Refusal card: the agent explains (in `answer`) why the data can't answer this
import Markdown from "./Markdown.jsx";

export default function RefusalCard({ result }) {
  return (
    <div className="card refusal">
      <div className="label">Can&apos;t answer this one</div>
      <Markdown text={result.answer} />
      <p className="muted small">
        FOMOsavior answers from the areas under &ldquo;Browse areas&rdquo;, using GitHub metrics, project documents
        and Hacker News posts.
      </p>
    </div>
  );
}
