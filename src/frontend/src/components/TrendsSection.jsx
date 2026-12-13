// The foot of the page: what other users ask about. public/trends.html (written by
// `python -m training.demand report --html`) in a frame; it reports its height so the frame has no scrollbar.
import { useEffect, useState } from "react";

export default function TrendsSection() {
  const [height, setHeight] = useState(900);
  useEffect(() => {
    function onMessage(e) {
      if (e.origin === window.location.origin && e.data?.type === "fomo-trends-height") setHeight(e.data.height);
    }
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);
  return (
    <section id="trends" className="trends">
      <iframe title="See what other users care about" src="/trends.html?embed" loading="lazy"
              style={{ height }} className="trends-frame" />
    </section>
  );
}
