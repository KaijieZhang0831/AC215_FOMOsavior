// Feedback under an answer or a refusal: "Was this helpful?" Yes, or No and then a box for what was missing.
// Sent with POST /feedback (api.js); training.demand counts it next to the question's keywords and areas.
import { useState } from "react";
import { sendFeedback } from "../api.js";

const MAX = 500; // the API's limit (src/agent/agent/contracts.py)

export default function Feedback({ sessionId }) {
  const [state, setState] = useState("ask"); // ask | comment | sending | done | failed
  const [text, setText] = useState("");

  async function send(helpful, comment = "") {
    setState("sending");
    try {
      await sendFeedback(sessionId, helpful, comment);
      setState("done");
    } catch {
      setState("failed");
    }
  }

  if (!sessionId) return null;
  if (state === "done") return <div className="feedback muted small">Thanks for the feedback.</div>;
  if (state === "failed") return <div className="feedback muted small">Could not send the feedback. Please try again later.</div>;

  return (
    <div className="feedback">
      {state !== "comment" ? (
        <div className="feedback-row">
          <span className="small">Was this answer helpful?</span>
          <button className="btn small" disabled={state === "sending"} onClick={() => send(true)}>Yes</button>
          <button className="btn small" disabled={state === "sending"} onClick={() => setState("comment")}>No</button>
        </div>
      ) : (
        <form className="feedback-box" onSubmit={(e) => { e.preventDefault(); send(false, text.trim()); }}>
          <label className="small" htmlFor="feedback-text">What was missing or wrong? (optional)</label>
          <textarea id="feedback-text" rows={3} maxLength={MAX} value={text} onChange={(e) => setText(e.target.value)}
                    placeholder="e.g. the repo I asked about is not tracked, the numbers look off..." />
          <div className="feedback-row">
            <span className="muted small">{text.length}/{MAX} · please leave out personal details</span>
            <button type="submit" className="btn small primary">Send</button>
          </div>
        </form>
      )}
    </div>
  );
}
