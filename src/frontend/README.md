# frontend

React + Vite web app for the agent API (`agent-api` in `docker-compose.yml`).
It sends `POST /ask` with `{question, session_id}` and renders the `AgentResponse`
by `behavior` (see `src/agent/agent/contracts.py`):

| behavior | UI |
|---|---|
| `answer` / `partial` | answer card + result table (if any); evidence panel with definition, data window, SQL (toggle) and sources |
| `clarify` | the agent's question; the user replies in the question box and the `session_id` keeps the conversation |
| `refuse` | why the data can't answer |
| `error` | user-facing message, with `error` details behind a toggle |

"New chat" calls `DELETE /sessions/{id}`.

## Run

With Docker (from the repo root):

```bash
docker compose up agent-api frontend    # http://localhost:3000
```

For development (hot reload), start the agent API in fake mode, then the dev server:

```bash
# terminal 1, repo root
uv run --project src/agent python -m agent fake-db
export FOMO_DB_PATH=data/fake.duckdb FOMO_LLM=fake FOMO_RETRIEVER=fake PYTHONPATH=src/agent
uv run --project src/agent python -m agent serve

# terminal 2
cd src/frontend && npm install && npm run dev   # http://localhost:3000
```

## Files

| File | Purpose |
|---|---|
| `src/App.jsx` | page layout, state, which card to show |
| `src/theme.js`, `src/logo.js` | the light / dark theme; the logo read from `public/logo/` as shapes |
| `src/domains.json`, `public/trends.html` | generated: the tracked areas with the data they were counted from; the question-trends page |
| `src/api.js` | calls to the agent API |
| `src/components/` | one component per block of the page (question box, answer card, evidence, areas, logo, ...) |
| `src/styles.css` | theme (CSS variables) and layout |
| `Dockerfile` | build with Node, serve the static files with nginx |

## Design

"Escape the hype. Find the signal." One accent, signal cyan `#22E4F0` (blue `#2F5FEF` in the light theme, where
cyan fails contrast on white): it marks the primary action, a selection, focus and a positive change, and nothing
else is coloured. Few boxes: spacing and 1px hairlines separate things, at most two surface levels, no bordered box
inside another, no gradient, one soft glow and one shadow (both at the question field). Monospace for numbers,
dates, the data window, SQL, small uppercase labels and repository names. Radii: containers 16, the question field
14, buttons and inputs 10, chips 8. `src/styles.css` holds the tokens once for each theme (a test pins them); the
trends page's template repeats them. The logo's own colours (`public/logo/`, drawn by Jacky: ground `#080A10`, ink
`#F3F5FA`, cyan `#27D9EE`) stay as drawn.

- **Theme.** `<html data-theme="dark|light">`: the system's setting until the visitor uses the switch in the
  header. The choice is kept in `localStorage` (`fomo-theme`), applied by a small script in `index.html` before
  the first paint, and shared with `trends.html` (the same key; in its frame it is told about a change).
- **Logo.** `src/logo.js` reads `public/logo/fomosavior_logo_pill_eyes.svg` at build time and the page draws it
  inline (`components/Logo.jsx`), so the two square eyes can move. Nothing of the drawing is restated in code and
  only plain shapes are taken over. The logo is light on dark, so the header, the mascot and the foot's copy keep
  the logo's ground in both themes. `Mascot` is the logo's face: the two "O"s and the M between them; it sits on
  the left inside the question field. The eyes blink now and then and look around only while a question is on its
  way (`loading` in `App.jsx`); `prefers-reduced-motion` switches both off. There is no step-by-step progress on
  the page: it knows that it waits, not which step runs.
- **Header.** The logo, then Areas, Trends, the theme switch and New chat at one height. On a phone Areas and
  Trends sit behind a menu button (four finger-sized targets and the logo do not fit at 320 px otherwise).
- **Hero.** The slogan, one supporting line, the question field, the example chips and the data strip, over a
  static pixel field (`components/PixelField.jsx`: violet noise at 5-30% at both edges, five accent pixels of
  signal, the middle 60% clear, drawn inline and hidden from assistive technology). At 1440x900 the headline,
  the field and the chips are on the first screen; on a 390x844 phone the field is.
- **Icons.** `public/favicon.svg` is the logo's first pill and eye on the logo's ground; `favicon.ico` and
  `apple-touch-icon.png` are renderings of it. Draw them again when the logo changes.
- **Layout.** Content at most 1240 px wide (`--page-w`), the question field, its chips and the data strip at
  most 960 px, 104 px between sections (64 px on a phone), each section an H2 and one line: header / hero /
  "Every answer shows its work." (before the first question; after it, the answer with its evidence beside it,
  below it under 1000 px) / Browse areas / Question trends at the same width / the foot. Nothing may be wider
  than the window from 320 px up; a wide table or SQL scrolls inside its own frame.
- **Question field.** One surface with the mascot on the left and the Ask button at the bottom right. A text area
  that grows with the question, so a long one is never cut off (past 40% of the window it scrolls). Enter asks,
  Shift+Enter starts a new line, and the Enter that ends an input-method composition (e.g. typing Chinese) does
  neither. On a phone the Ask button shows its arrow only (it is still named "Ask").
- **Browse areas** (`components/DomainsPanel.jsx`). Category tabs with their counts (arrow keys, Home, End), the
  first nine areas of the category (four on a phone), "Show all N" and "View all 63 areas"; rows with the count in
  monospace and a hairline between them; a search over all areas whatever is shown (matches grouped by category
  and marked; Escape or the clear button bring the view back). Nothing in the section scrolls on its own. A pick
  fills and focuses the question field and sends nothing.
- **Answers.** The answer text is laid out by `components/Markdown.jsx` (lists, bold, code, line breaks) as
  React elements built from plain text, so markup or a link inside an answer stays text. Links are made only
  for sources with a plain http(s) address (`links.js`) and for repo names in the result table (to github.com).
- **Example questions** are four chips in a row (What is uv? / vLLM vs Ollama / Rising AI agents / Rising Python
  repos). For assistive technology each is named by its label and then the whole question it fills in ("vLLM vs
  Ollama: Compare vLLM and Ollama."), so the name holds the words on the chip; a click fills and focuses the
  field, and the visitor sends it. The agent's tests read the list in `QuestionBox.jsx` and require an answer for
  each.
- **Data on the page.** Areas, repo counts, dates and the data release come from `src/domains.json`; the trends
  page is `public/trends.html`. Both are generated (below), and a test fails when they were written from
  different snapshots. Metrics and documents can be of different days: the foot of the page says both. The
  strip's 2,433 counts every repo ranked in an area once; an area's own count includes a repo that is also in
  another area, so the areas' counts add up to more (2,715), and the database holds metrics for more repos than
  the areas list (2,472).
- **Trends page** (`public/trends.html`, from `training/demand.py`). A ranked view by default (the most asked
  keywords or areas with neutral bars, what is rising) or a word cloud in neutral steps; beside it the word
  followed with its line over 30 days (each point a rolling total of the chosen window, every 6 hours) and its
  repos; the sample posts folded away; a plain "Demo data" note while the questions are simulated. Since
  2026-12-14 (built after the showcase, in response to the professor's feedback) the panel has a **Projection**
  switch, off by default: the word's rolling total carried 1, 3 or 7 days past the last question, dashed after a
  boundary, with a nominal 80% band only where the backtest supports one, the latest and the projected value, a
  rising/falling/stable label (the projected change from the latest observed total, not a detected trend), the
  method, and the notice "Illustrative forecast based on simulated question activity. Not a prediction of actual
  user demand." The numbers are computed when the page is written (`training/forecast.py`, statistics only, no
  model); the page draws them and asks no server. Hovering the past still travels in time; the projection stays at
  the last question.

### Generated files

```bash
# from the repo root; fomo.duckdb, hot.json and docs.manifest.json are those of the data release that is served
uv run --project src/training python -m training.domains --db fomo.duckdb --docs-manifest docs.manifest.json
uv run --project src/training python -m training.demand sample sample.jsonl     # a made-up log, marked as one
uv run --project src/training python -m training.demand report sample.jsonl --since 7d \
    --db fomo.duckdb --hot hot.json --html src/frontend/public/trends.html --projection
uv run --project src/training python -m training.forecast backtest sample.jsonl   # how the projection's method was chosen
```

The look of `trends.html` is the template in `src/training/training/demand.py`: change it there and write the
page again, never the generated file. Without `--projection` the page has no switch and is the page as it was.

## Tests

```bash
npm run lint && npm test && npm run build       # ESLint, Vitest (components, the page, the logo), a production build
npm run test:e2e                                # Playwright against a running app with the fake LLM (see e2e/)
```

`e2e/app.spec.js` holds the user flows, `e2e/layout.spec.js` the layout: phone widths from 320 to 430 px (the
menu, four areas, the field on the first screen), desktop windows from 1366 to 1920 px at 100% zoom (content
width, headline and field sizes, one row of chips, the data strip, the default areas at most 560 px), the first
screens, a long question in the box, every area by keyboard and a search across categories without a request,
the evidence section, the theme switch, the logo and icons, the waiting state (and, with reduced motion, nothing
moving in it), one request per question, one width for the answer, the areas and the trends page, the trends page's
views, filters, picks and colours, and one data release on both pages. `e2e/projection.spec.js` holds the trends
page's projection. `src/test/visual.test.js` pins the theme tokens, the radii and the one shadow.
