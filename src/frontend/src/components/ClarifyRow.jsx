// (3) Clarify: the agent asks one question (in `answer`); the user replies in the box above
export default function ClarifyRow({ message }) {
  return (
    <div className="card clarify">
      <div className="label">Needs clarification</div>
      <p>{message}</p>
      <p className="muted small">Reply in the box above. The agent remembers this conversation.</p>
    </div>
  );
}
