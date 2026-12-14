// (3) Clarify: the agent asks one question (in `answer`); the user replies in the question box
import Markdown from "./Markdown.jsx";

export default function ClarifyRow({ message }) {
  return (
    <div className="card clarify">
      <div className="label">Needs clarification</div>
      <Markdown text={message} />
      <p className="muted small">Reply in the question box. The agent remembers this conversation.</p>
    </div>
  );
}
