// The foot of the page: question trends. public/trends.html (written by
// `python -m training.demand report --html`) in a frame; it reports its height so the frame has no scrollbar,
// and it is told the page's theme so both change together. The page in the frame says itself whether its
// questions are real or a simulated sample.
import { useEffect, useRef, useState } from "react";

export default function TrendsSection({ theme }) {
  const [height, setHeight] = useState(900);
  const frame = useRef(null);

  useEffect(() => {
    function onMessage(e) {
      if (e.origin === window.location.origin && e.data?.type === "fomo-trends-height") setHeight(e.data.height);
    }
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  // the frame reads the stored theme when it loads; this covers a change made while it is open
  useEffect(() => {
    if (!theme) return;
    try {
      frame.current?.contentWindow?.postMessage({ type: "fomo-theme", theme }, window.location.origin);
    } catch {
      // the frame is not ready yet: it picks the theme up when it loads
    }
  }, [theme]);

  return (
    <section id="trends" className="trends" aria-label="Question trends">
      <iframe ref={frame} title="Question trends" src="/trends.html?embed" loading="lazy"
              style={{ height }} className="trends-frame" />
    </section>
  );
}
