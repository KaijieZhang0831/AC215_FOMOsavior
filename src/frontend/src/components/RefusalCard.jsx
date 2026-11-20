// Refusal card: the agent explains (in `answer`) why the data can't answer this
export default function RefusalCard({ result }) {
  return (
    <div className="card refusal">
      <div className="label">Can&apos;t answer this one</div>
      <p>{result.answer}</p>
      <p className="muted small">We only track the repos listed on the left, using GitHub, Hacker News and PyPI data.</p>
    </div>
  );
}
