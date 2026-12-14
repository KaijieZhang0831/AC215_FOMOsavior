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

Dark tech with a cyan accent, taken from the logo. Three colours are the logo's own (`public/logo/`, drawn by
Jacky): the ground `#080A10`, the ink `#F3F5FA` and the cyan `#27D9EE`. `src/styles.css` builds the rest around
them as CSS variables, once for the dark theme and once for the light one.

- **Theme.** `<html data-theme="dark|light">`: the system's setting until the visitor uses the switch in the
  header. The choice is kept in `localStorage` (`fomo-theme`), applied by a small script in `index.html` before
  the first paint, and shared with `trends.html` (the same key; in its frame it is told about a change).
- **Logo.** `src/logo.js` reads `public/logo/fomosavior_logo_pill_eyes.svg` at build time and the page draws it
  inline (`components/Logo.jsx`), so the two square eyes can move. Nothing of the drawing is restated in code and
  only plain shapes are taken over. The logo is light on dark, so the header keeps the logo's ground in both
  themes. `Mascot` is the logo's face: the two "O"s and the M between them. The eyes blink now and then and look
  around only while a question is on its way (`loading` in `App.jsx`); `prefers-reduced-motion` switches both
  off. There is no step-by-step progress on the page: it knows that it waits, not which step runs.
- **Icons.** `public/favicon.svg` is the logo's first pill and eye on the logo's ground; `favicon.ico` and
  `apple-touch-icon.png` are renderings of it. Draw them again when the logo changes.
- **Layout.** Content at most 1240 px wide (`--page-w`), the question box, its examples and the data tiles at
  most 960 px: header / question box / the answer with its evidence beside it (below it under 1000 px) / the
  tracked areas, a panel that folds (folded on a phone; open, the whole list is on the page, without a scrollbar
  of its own) / question trends at the same width / which data the page shows. Nothing may be wider than the
  window from 320 px up; a wide table or SQL scrolls inside its own frame.
- **Question box.** A text area that grows with the question, so a long one is never cut off (past 40% of the
  window it scrolls). Enter asks, Shift+Enter starts a new line, and the Enter that ends an input-method
  composition (e.g. typing Chinese) does neither.
- **Answers.** The answer text is laid out by `components/Markdown.jsx` (lists, bold, code, line breaks) as
  React elements built from plain text, so markup or a link inside an answer stays text. Links are made only
  for sources with a plain http(s) address (`links.js`) and for repo names in the result table (to github.com).
- **Example questions** are four cards, two by two (one column on a phone), each with an icon and the kind of
  question; a click only fills the question box, and the visitor sends it. The agent's tests read the list in
  `QuestionBox.jsx` and require an answer for each.
- **Data on the page.** Areas, repo counts, dates and the data release come from `src/domains.json`; the trends
  page is `public/trends.html`. Both are generated (below), and a test fails when they were written from
  different snapshots. Metrics and documents can be of different days: the foot of the page says both. The
  repos tile counts every repo ranked in an area once; an area's own count includes a repo that is also in
  another area, so the areas' counts add up to more.

### Generated files

```bash
# from the repo root; fomo.duckdb, hot.json and docs.manifest.json are those of the data release that is served
uv run --project src/training python -m training.domains --db fomo.duckdb --docs-manifest docs.manifest.json
uv run --project src/training python -m training.demand sample sample.jsonl     # a made-up log, marked as one
uv run --project src/training python -m training.demand report sample.jsonl --since 7d \
    --db fomo.duckdb --hot hot.json --html src/frontend/public/trends.html
```

The look of `trends.html` is the template in `src/training/training/demand.py`: change it there and write the
page again, never the generated file.

## Tests

```bash
npm run lint && npm test && npm run build       # ESLint, Vitest (components, the page, the logo), a production build
npm run test:e2e                                # Playwright against a running app with the fake LLM (see e2e/)
```

`e2e/app.spec.js` holds the user flows, `e2e/layout.spec.js` the layout: phone widths from 320 to 430 px, desktop
windows from 1366 to 1920 px at 100% zoom (content width, headline and box sizes, the example cards two by two,
no scrollbar in the areas list), a long question in the box, the theme switch, the logo and icons, the waiting
state, one request per question, one width for the answer, the areas and the trends page, and one data release
on both pages.
