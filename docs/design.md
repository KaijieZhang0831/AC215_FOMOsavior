# FOMOsavior: Application Design (Milestone 4)

FOMOsavior answers questions about open-source projects from GitHub and Hacker News data that it collects itself,
and shows the SQL, the metric definition and the sources behind each answer. This document describes the
application as it is implemented on the `milestone4` branch: the user interface, the architecture, the data flow,
the API, and how to run and test it on one machine. It was written from the source code.

| | |
|---|---|
| Code described | branch `milestone4`: commit `b5054e8`, and the start-up fix that followed it (sample mode and the readiness check in `scripts/run_all.sh` and `scripts/run_all.ps1`) |
| Verified on | 2026-11-24: Windows 11, Docker Desktop (Engine 29.8.2, Compose v5.6.0), Node 22.12, uv 0.12 |
| Scope | Milestone 4: the application on one machine, its tests and its CI. Continuous deployment and a full cloud deployment are Milestone 5 work, described in [`deployment.md`](deployment.md). Milestone 5 also changed the application, and this document was updated for it: the agent's fixed queries and time budget, the request limits, data release `v3-20261213-d8896748`, and the trends page with its projection |
| Not covered | results of training runs and benchmark scores: see the [project history](project-history.md#milestone-3-runs-evidence-and-results) and [`benchmark/evaluation/`](../benchmark/evaluation/README.md) |

What was run for this document, and what was not:

- **Credential-free demo** (fake LLM, fake retriever): started, tested in a browser and stopped.
- **Default local stack** (`rag-api`, vector retrieval over HTTP): the serving part ran with the fake LLM, a
  synthetic metrics database and a sample index, and both start scripts were run in sample and in normal mode
  without the data steps. No Gemini call was made, and the data-collecting steps were not run.
- **Cloud Run deployment** (hybrid retrieval): not re-deployed and not probed. Google restricted Gemini access for
  the team's cloud project on 2026-11-21 and **restored it on 2026-11-24**. The cause is not known, and live
  inference has not been checked again since ([Known limitations](#known-limitations)).

## Contents

1. [Application overview](#1-application-overview)
2. [UI design and user flows](#2-ui-design-and-user-flows):
   [mock-ups](#ui-mock-ups) · [running page](#the-running-page) · [page layout](#page-layout) ·
   [user flows](#primary-user-flows) · [page states](#page-states) · [not built](#what-is-not-built)
3. [Solution architecture](#3-solution-architecture):
   [diagram](#solution-architecture-diagram) · [process, execution, state](#process-execution-and-state) ·
   [components](#responsibilities-and-dependencies) · [three run modes](#three-run-modes)
4. [Technical architecture](#4-technical-architecture):
   [technology choices](#technology-choices) · [Google Cloud](#google-cloud-components-in-use) ·
   [Cloud Run view](#cloud-run-deployment-view) · [separation of concerns](#separation-of-concerns)
5. [Data flow](#5-data-flow):
   [diagram](#data-flow-diagram) · [stages](#stages) · [storage and retrieval](#storage-and-retrieval-details)
6. [Sequence diagrams](#6-sequence-diagrams):
   [one question](#main-flow-one-question) · [clarification and a new chat](#clarification-and-a-new-chat)
7. [API contract](#7-api-contract):
   [agent API](#agent-api) · [retrieval API](#retrieval-api)
8. [Code organization](#8-code-organization)
9. [Local startup and deployment readiness](#9-local-startup-and-deployment-readiness):
   [demo](#credential-free-demo) · [default stack](#default-local-stack) · [Docker](#docker-configuration) ·
   [health checks](#readiness-and-health-checks) · [deployment readiness](#deployment-readiness)
10. [Automated testing and CI](#10-automated-testing-and-ci):
    [test levels](#test-levels) · [how to run](#how-to-run-the-tests) · [results and coverage](#results-and-coverage) ·
    [CI](#continuous-integration)
11. [Design decisions, limitations and future work](#11-design-decisions-limitations-and-future-work):
    [decisions](#why-the-demo-uses-a-fake-llm) · [failure handling](#how-failures-are-handled) ·
    [demand feedback loop](#demand-feedback-loop-milestone-5-designed-partly-built) ·
    [known limitations](#known-limitations) · [future work](#future-work)

Diagrams and pictures:

| Figure | Shows | Section |
|---|---|---|
| [Figures 1 to 3](#ui-mock-ups) | UI mock-ups: verifiable answer; clarification; refusal, partial answer and error | 2 |
| [Figure 4](#the-running-page) | screenshots of the running page | 2 |
| [Figure 5](#solution-architecture-diagram) | **solution architecture**: components and their dependencies | 3 |
| [Figure 6](#cloud-run-deployment-view) | **technical architecture**: the Cloud Run deployment view | 4 |
| [Figure 7](#data-flow-diagram) | **data flow**: sources, ingestion, preprocessing, storage, index, online inference | 5 |
| [Figure 8](#main-flow-one-question) | **sequence diagram**: one question, with the error paths | 6 |
| [Figure 9](#clarification-and-a-new-chat) | sequence diagram: clarification and a new chat | 6 |

## 1. Application overview

**What it does.** FOMOsavior answers questions about open-source projects, such as "what is hot in Rust databases",
"what changed in recent ollama releases" or "is this project still maintained", from GitHub and Hacker News data
that it collects itself. An answer is meant to be checkable: it comes with the SQL that produced the
numbers, the metric definition and time window used, and links to the documents it cites. When a question uses a
vague metric ("popular", "active"), the agent states the definition it used or asks one clarifying question. When
the data cannot answer, it says so instead of guessing.

**Who it is for.** Someone who is deciding whether to adopt or follow an open-source project and wants numbers
they can check. The project's tagline is "Know what's actually trending before you jump in".

**How the earlier milestones fit together.** Each milestone added a component, and Milestone 4 connects them into
one application.

| Milestone | Component | Role in the application |
|---|---|---|
| 1 | project proposal and UI wireframe (referred to by the repository, not stored in it) | the page layout; the mock-ups in [section 2](#ui-mock-ups) are refined from the wireframe |
| 2 | data pipeline [`src/corpus`](../src/corpus/README.md) | collects, cleans and versions the documents; exports the metrics database |
| 2 | vector index [`src/rag`](../src/rag/README.md) | chunks and embeds the documents into a Chroma store |
| 2 | agent [`src/agent`](../src/agent/README.md) and page [`src/frontend`](../src/frontend/README.md) | the workflow behind `POST /ask` and the React page that calls it |
| 3 | fine-tuning [`src/training`](../src/training/README.md), Vertex AI pipeline | an optional tuned model for the answer step; evaluation on a fixed test split |
| 3 | Cloud Run deployment, logging and monitoring | the agent API and the page as public services; one structured log entry per request |
| 3 | retrieval service (`rag serve`) | the vector store behind an HTTP API |
| 4 | integration | the retrieval service in the default local stack, hybrid retrieval for the deployed agent, a credential-free demo, frontend tests, a 50% coverage gate on the Python suites, and the CI workflow (which existed since Milestone 2 with a test job and a check of the Compose definition) extended with lint, image builds, a frontend job and two end-to-end jobs |

## 2. UI design and user flows

### UI mock-ups

Three mock-ups define the page. They were refined from the Milestone 1 wireframe and use placeholder data. In
each, a green marker is a part that was built in the Milestone 2 skeleton, and a purple dashed outline is a part
that was planned. The three images are in [`slides_n_screenshots/frontend/`](../slides_n_screenshots/README.md),
and the same three frames are one HTML page, [`slides_n_screenshots/mockup.html`](../slides_n_screenshots/mockup.html).
A second file, [`frontend/mockup.html`](../slides_n_screenshots/frontend/mockup.html), is a static copy of the
built page that switches between five sample responses: answer from SQL, answer from retrieved text, clarify,
refuse and error.

**Figure 1. Mock-up: ask a question, get a verifiable answer.** Built: the areas list, the question box with
example questions, the answer card with its result table, and the evidence panel (definition, data window, SQL,
sources). Planned: conversation history, a trend chart, time per step, feedback buttons and data freshness.

<p align="center"><img src="../slides_n_screenshots/frontend/frontend1.png" alt="Mock-up 1: ask a question, get a verifiable answer" width="860"></p>

**Figure 2. Mock-up: vague question, clarification, answer.** Built: the clarify card; the reply continues the
same session. Planned: one-click options, a conversation panel, and progress steps while the agent works.

<p align="center"><img src="../slides_n_screenshots/frontend/frontend2.png" alt="Mock-up 2: a vague question gets a clarifying question" width="860"></p>

**Figure 3. Mock-up: when the data cannot (fully) answer.** Built: the refusal card, the partial answer (shown as
an answer card) and the error card with its details toggle. Planned: a "closest we can show" suggestion, a "what
the data can't tell" box and a retry button.

<p align="center"><img src="../slides_n_screenshots/frontend/frontend3.png" alt="Mock-up 3: refusal, partial answer and error" width="860"></p>

### The running page

**Figure 4. The running page.** Left: the deployed page answering a metrics question (Milestone 3,
[`app_answer.jpg`](ms3_evidence/app_answer.jpg)). Right: the page answering from retrieved release notes with
Gemini, the sources linked (Milestone 4, [`app_hybrid_answer.png`](ms4_evidence/app_hybrid_answer.png); a cropped
screenshot with the question, the answer and the evidence panel in one column).

<table>
<tr>
<td width="50%"><img src="ms3_evidence/app_answer.jpg" alt="The web app answering a metrics question"></td>
<td width="50%"><img src="ms4_evidence/app_hybrid_answer.png" alt="The web app answering from retrieved release notes"></td>
</tr>
</table>

### Page layout

The application is one page ([`src/frontend/src/App.jsx`](../src/frontend/src/App.jsx)) with a header and three
columns. At a width of 900 px or less the columns stack.

| Area | Component | Content |
|---|---|---|
| Header | `App.jsx` | name, tagline, **New chat** button |
| Left | `DomainsPanel.jsx` | "Domains": two entries with a repository count, fixed in the code |
| Centre | `QuestionBox.jsx` | the question box, the **Ask** button and four example questions that fill the box when clicked |
| Centre, below | `AnswerCard.jsx`, `ClarifyRow.jsx`, `RefusalCard.jsx`, `ErrorCard.jsx` | the card for the `behavior` of the last response |
| Right | `EvidencePanel.jsx` | for an answer, "How this was measured": definition, data window, latency and model, the SQL behind a toggle with a **Copy** button, and the cited sources (a link when the source has a URL). Otherwise a hint text |

### Primary user flows

The last column says what the credential-free demo does, because its fake LLM follows keyword rules.

| Flow | Example | What the application returns | In the credential-free demo |
|---|---|---|---|
| Metrics question | "Which Rust database projects gained the most stars in the past 30 days?" | an answer, a result table, and an evidence panel with the definition, the data window and the SQL | the same parts; the fake LLM runs one fixed query for every metrics question |
| Question about a project | "What is uv?", "What changed in recent ollama releases?" | an answer written from retrieved README or release-note text, with the sources listed | "What is uv?" is answered from a sample chunk, with its source. The release-notes question needs the real model and index (Figure 4, right) |
| Vague question | "What's the most popular Python package manager?" | one clarifying question, and the user's reply continues the same conversation. With Gemini the agent may instead answer and state the definition it chose | always the clarifying question; the reply "GitHub stars" gets an answer |
| Unanswerable question | "Which companies use uv in production?" | a refusal that says why the data cannot answer | a refusal with one fixed sentence |
| New conversation | the **New chat** button | the page asks the server to forget the conversation, then clears itself | the same |

Every flow is the same exchange between the page and the API:

1. The user types a question and presses Enter or **Ask**, or clicks an example, which fills the box, and
   presses **Ask**.
2. The **Ask** button changes to "Thinking..." and is disabled.
3. The page sends `POST /ask` with `{question, session_id}` ([`src/frontend/src/api.js`](../src/frontend/src/api.js)).
   The API address is fixed when the page is built (`VITE_API_URL`, default `http://localhost:8000`).
4. The response is an `AgentResponse` ([section 7](#agentresponse)). The page keeps its `session_id` for the next
   question and shows the card that matches `behavior`.
5. For an answer, the evidence panel shows how the answer was measured.

The two sequence diagrams in [section 6](#6-sequence-diagrams) show what happens behind steps 3 and 4.

### Page states

| State | When | What the page shows |
|---|---|---|
| Empty | before the first question | the question box with its examples and no card below it; the right column says "Ask a question. The SQL, metric definition, data window and sources behind each answer show up here." |
| Loading | while `POST /ask` is pending | the button reads "Thinking..." and is disabled; the card of the previous response stays on screen |
| Answer | `behavior` is `answer` | the answer text; a result table when the answer came from SQL; the evidence panel |
| Partial answer | `behavior` is `partial` | the same card, labelled "Partial answer", with a note that only part of the question can be answered |
| No rows | an answer whose query returned no rows | "The query returned no matching rows." in place of the table |
| Truncated | more than 1,000 result rows | the table and "Showing the first rows only." |
| Clarification | `behavior` is `clarify` | a "Needs clarification" card with the agent's question. The question box is emptied and its placeholder asks for a reply; the reply is sent with the same `session_id` |
| Refusal | `behavior` is `refuse` | a "Can't answer this one" card with the reason |
| Agent error | `behavior` is `error` (HTTP 200) | a "Something went wrong" card with a message for the user and the technical detail behind a "Details" toggle |
| API unreachable | the request fails or returns an HTTP error | a red card: "Cannot reach the agent API: ..."; the card of the previous response, if there is one, stays below it |

With its fake LLM, the demo shows the answer, clarification and refusal states. The fake LLM never produces a
partial answer; that state, the no-rows variant and the two error states are covered by frontend tests with
hand-written responses (and the partial answer by a workflow test with a scripted model). The truncated variant
has no frontend test.

### What is not built

The mock-ups mark these parts as planned, and they are not in the application: conversation history (a History
button and a conversation panel), one-click options on the clarify card, a "closest we can show" suggestion on
refusals and a "what the data can't tell" box on partial answers.

Built in Milestone 5 (all in `src/frontend`, tested with Vitest): a time-per-step panel in the evidence panel
(from `trace.steps_ms`), the date the data reaches under each answer, a "Try again" button after an error, a
seconds counter while a question runs (it counts time; it does not know which step is running), a "Was this
answer helpful?" row with a comment box when the answer was not (`POST /feedback`), and at the foot of the page
the question trends ([demand feedback loop](#demand-feedback-loop-milestone-5-designed-partly-built)).

Redesigned for the showcase (2026-12-14, [`src/frontend/README.md`](../src/frontend/README.md#design)): the layout is
now one centred column instead of the three of the mock-ups. From the top: a header on the logo's dark ground
(the team's logo, "Trends", "New chat", a light / dark switch); the question box with example questions that
only fill the box; the answer with its evidence beside it (below it on a phone); the tracked areas as a panel
that folds (folded on a phone); the question trends; and a foot that says which data the page shows. The
logo's eyes move only while a question is on its way: the page knows that it waits, not which step runs.
A last polish for desktop windows (the same day): content up to 1240 px wide instead of 1120, a larger header,
and a question box that grows with a long question (Enter asks, Shift+Enter starts a new line). Then the final
branding (also 2026-12-14): the slogan "Escape the hype. Find the signal." over a static pixel field (violet noise,
a few cyan pixels of signal, after the pixel pupils of the logo), the logo's animated face inside the question
field, example chips, the data as one strip (63 areas; 2,433 repos, each counted once although some are in two
areas; the day of the metrics), "Every answer shows its work." in four plain items (no example answer: anything
shown there would be made up), Browse areas as category tabs with the first nine areas and a search over all 63
(the open list had been about 1,720 px tall), one visual system (one accent meaning signal, few boxes, monospace
for data), the trends page as a ranked view beside the word followed (its line labelled as a rolling total), and a
foot that states the metrics' day, the documents' older snapshot and the data release.

Two parts that the mock-ups mark as built are simpler in the application than drawn:

- The "Domains" list (Milestone 5) holds the corpus's 63 areas in the groups of `config/areas.yaml`, with a
  search box and each area's repo count. It is a file written offline (`python -m training.domains --db
  fomo.duckdb` writes `src/frontend/src/domains.json`), so the counts are those of the snapshot it was run on
  (2026-12-13 now, data release `v3-20261213-d8896748`) and change only when it runs again. The file also names that release,
  the number of repos in the areas and, with `--docs-manifest`, the day of the documents served next to the snapshot
  (2026-10-28), and the page states all of it from the file. Clicking an area fills the question box with an example
  question; the area is not sent to the API.
- The answer card has no line for the metric and the time window. The definition ("Measured as") and the metrics'
  dates are shown in the evidence panel. For a total of daily star changes on a database with unmeasured days the
  agent adds the measured days to the definition itself (`star_coverage_note` in `schema_context.py`), whatever the
  planner wrote: the planner is asked not to sum across unmeasured days, but that is guidance and no check on its SQL.

These and the other gaps in what is built are listed under [Known limitations](#known-limitations).

## 3. Solution architecture

The solution has two halves that meet in a few data files. A runtime half answers a question: the page in the
user's browser, the agent API and the retrieval API. An offline half prepares the data: the corpus pipeline, which
a daemon on the VM runs every 24 hours, and the index build, which runs when someone starts it.

### Solution architecture diagram

**Figure 5. Solution architecture.** The components that exist in the code and how they depend on each other.
Blue: containers that serve a question at runtime. Grey: batch steps that prepare the data. Yellow: the data files
that connect the two. Purple: services outside the repository. In the runtime half an arrow points from the
caller to what it calls or reads. In the offline half an arrow follows the data. A dashed arrow is a path that
only some configurations use: keyword search, and the copies in the bucket that the Cloud Run services read
(uploaded by `scripts/bucket_sync.sh` and `scripts/deploy_rag.sh`).

```mermaid
flowchart LR
    classDef runtime fill:#dbeafe,stroke:#2563eb,color:#111827
    classDef store fill:#fde68a,stroke:#d97706,color:#111827
    classDef offline fill:#e5e7eb,stroke:#6b7280,color:#111827
    classDef external fill:#ede9fe,stroke:#7c3aed,color:#111827
    classDef person fill:#d1fae5,stroke:#059669,color:#111827

    U(["User's browser<br/>runs the React page"]):::person

    subgraph RUNTIME ["Runtime: containers that serve a question"]
        FE["frontend<br/>nginx with the built page<br/>host port 3000"]:::runtime
        subgraph API ["agent-api: FastAPI, port 8000"]
            WF["agent workflow<br/>retrieve, plan,<br/>guarded SQL, answer,<br/>session memory"]:::runtime
            RET["retriever, set by FOMO_RETRIEVER<br/>http: vector search<br/>hybrid: keyword + vector, merged by rank<br/>corpus: keyword search<br/>fake: sample chunks"]:::runtime
        end
        RAG["rag-api: FastAPI, port 8001<br/>Chroma store + MiniLM embeddings"]:::runtime
    end

    subgraph SRC ["External services: data sources"]
        GH["GitHub API"]:::external
        HN["Hacker News APIs"]:::external
    end

    subgraph OFFLINE ["Offline data preparation: batch"]
        CORPUS["corpus pipeline, daily on the VM<br/>select, ingest, process,<br/>publish, verify"]:::offline
        IDX["rag index, on request<br/>chunk, embed, store"]:::offline
    end

    subgraph FILES ["Data files, under data/"]
        DB[("fomo.duckdb<br/>metrics tables and views,<br/>opened read-only")]:::store
        VDB[("vector_db<br/>Chroma collection<br/>fomo_docs")]:::store
        DOCS[("docs.jsonl<br/>cleaned documents")]:::store
    end

    subgraph GCP ["External services: Google Cloud"]
        GEM["Gemini 3.8 Flash<br/>on Vertex AI"]:::external
        GCS[("GCS bucket<br/>copies for Cloud Run:<br/>published data,<br/>index archives")]:::external
    end

    U -- "loads the page" --> FE
    U -- "POST /ask" --> WF
    WF --> RET
    WF -- "plan and answer prompts" --> GEM
    WF -- "guarded read-only SQL" --> DB
    RET -- "POST /retrieve" --> RAG
    RAG -- "vector search" --> VDB
    RET -. "keyword search:<br/>hybrid and corpus" .-> DOCS
    GH -- "repositories, texts" --> CORPUS
    HN -- "stories" --> CORPUS
    CORPUS -- "exports" --> DB
    CORPUS -- "publishes" --> DOCS
    CORPUS -- "docs.jsonl" --> IDX
    IDX -- "writes" --> VDB
    FILES -.-> GCS
```

### Process, execution and state

| Layer | In FOMOsavior |
|---|---|
| Process: who does what | A user asks questions in the browser. On the VM the corpus daemon collects and publishes the data every 24 hours without anyone starting it; on a laptop `run_all.sh` runs the same stages once. The vector index is built when someone starts it. A developer runs the benchmark and the tuning pipeline. Deployment to Cloud Run is started by hand. |
| Execution: the code that runs | Three long-running containers answer questions: `frontend` (which only serves the page; the page itself runs in the browser), `agent-api` and `rag-api`. Batch containers prepare the data: the corpus stages and `rag index`. Tools outside serving: evaluation in `agent`, fine-tuning in `training`. |
| State: where things are kept | Source code and the CI workflow in GitHub. Data files under `data/`: `corpus.duckdb`, `docs.jsonl`, `fomo.duckdb`, `vector_db`; published data versions and index archives in the GCS bucket. Models: Gemini on Vertex AI (external), the MiniLM embedding model inside the `rag` image, and an optional tuned endpoint. Conversation memory in the `agent-api` process. |

### Responsibilities and dependencies

| Component | Responsibility | Depends on |
|---|---|---|
| `frontend` | serves the built page as static files, with no proxy. The page runs in the user's browser, sends the question to `agent-api` and renders the response | the address of `agent-api`, fixed when the page is built; the browser must be able to reach it |
| `agent-api` | `POST /ask`: runs the workflow, logs one entry per request, keeps conversation memory in the process | the metrics database (required), a retriever (optional), the LLM |
| retriever (inside `agent-api`) | gets text for the question; one interface, several implementations | `rag-api` over HTTP, or `docs.jsonl`, or neither |
| `rag-api` | `POST /retrieve`: vector search over the index | the Chroma store and the embedding model, which is inside its image |
| `fomo.duckdb` | the metrics: the SQL of an answer runs on this file | written by the corpus pipeline |
| `corpus` | decides which projects to follow, fetches their README, release notes and Hacker News threads, cleans and versions them, exports the metrics database | GitHub and Hacker News APIs, a GitHub token |
| `rag index` | turns `docs.jsonl` into the vector store | the corpus's output |
| Gemini | plans the query and writes the answer | Google credentials; replaced by the fake LLM in the demo |
| GCS bucket | hands the data and the index to the Cloud Run services, which have no mounted folder | written by `scripts/bucket_sync.sh push` on the pipeline VM and by the index job |

### Three run modes

The same code runs in three configurations. They differ in the model, the retriever and where the data comes from.

| | Credential-free demo | Default local stack | Cloud Run deployment |
|---|---|---|---|
| Defined in | [`docker-compose.demo.yml`](../docker-compose.demo.yml) | [`docker-compose.yml`](../docker-compose.yml) | [`scripts/deploy_cloudrun.sh`](../scripts/deploy_cloudrun.sh), [`scripts/deploy_rag.sh`](../scripts/deploy_rag.sh) |
| Started with | `./scripts/run_all.sh --demo` | `./scripts/run_all.sh` | the two scripts, by hand |
| Services | `agent-api`, `frontend` | `rag-api`, `agent-api`, `frontend`; the corpus stages and `rag index` run as one-off containers | `fomo-frontend`, `fomo-agent-api`, `fomo-rag-api`, the job `fomo-rag-index`; the corpus daemon runs on a VM |
| Model | **fake LLM**: keyword rules, no network | Gemini 3.8 Flash on Vertex AI, or the Gemini API with a key. `run_all.sh` switches to the fake LLM when neither `GCP_PROJECT` nor `GEMINI_API_KEY` is set | Gemini 3.8 Flash on Vertex AI, through the service account |
| Retrieval | **`fake`**: keyword match over 10 sample chunks packaged with the agent | **`http`**: vector search through `rag-api` | **`hybrid`**: keyword search over the published documents plus vector search through `fomo-rag-api`. The deploy script sets it when that service exists; without it the agent falls back to keyword search alone (`corpus`) |
| Metrics database | synthetic, 7 repositories, built inside the container at every start | `data/fomo.duckdb`, exported by the corpus; `data/sample/fomo.duckdb` in sample mode | `fomo.duckdb` of the newest published version, downloaded from the bucket at startup |
| Credentials | none | a GitHub token for the corpus; Google credentials optional | service accounts, no key files |
| Verified on 2026-11-24 | yes: start, browser tests, stop | the serving part only, with the fake LLM and sample data | no |

The demo does not use Gemini and does not use vector or hybrid retrieval. It shows that the page, the API, the
SQL guard, the database and conversation memory work together. Answer quality can only be judged with a real model.

The retriever is chosen by one setting, `FOMO_RETRIEVER` ([`src/agent/agent/retrieval.py`](../src/agent/agent/retrieval.py)):

| Value | What it does | Where it is used |
|---|---|---|
| `http` | vector search: `POST /retrieve` on the retrieval service | default local stack |
| `hybrid` | keyword search over the documents plus `http`, merged per document by rank | Cloud Run, once the retrieval service is connected |
| `corpus` | keyword search over `docs.jsonl` | Cloud Run without the retrieval service |
| `fake` | keyword match over 10 packaged sample chunks | demo, tests |
| `rag` | the vector store loaded inside the agent's own process | outside the Compose stack |
| not set, or `none` | no retrieval | the default of the code; the Compose files always set a value |

## 4. Technical architecture

### Technology choices

| Technology | Where | Why |
|---|---|---|
| React 18 + Vite, served by nginx | `src/frontend` | one page with a handful of states; a static build needs no application server, so the frontend container is nginx with files |
| FastAPI + Pydantic + uvicorn | `agent-api`, `rag-api` | request and response models are Python classes that validate input and publish an OpenAPI schema at `/docs`, so the contract in the code and the documented contract cannot drift apart |
| Python 3.12 with uv lockfiles | every backend service | one language across data, retrieval, agent and training; `uv.lock` per service makes local, CI and image builds install the same versions |
| DuckDB | metrics database and the corpus's own store | questions are analytical (sums and rankings over daily rows); a single file needs no database server; it can be opened read-only and replaced atomically ([more](#why-duckdb)) |
| Chroma (embedded) + all-MiniLM-L6-v2 | `src/rag` | vector search over about 140,000 chunks without a separate database server; the embedding model is small enough (about 80 MB, per the Dockerfile) to ship inside the image and run on CPU |
| Hybrid retrieval | `HybridRetriever` in the agent | keyword search finds exact names and versions and reaches every document (by its title, repository name and first 1,500 characters); vector search finds paraphrases ([measured difference](#why-hybrid-retrieval)) |
| Gemini 3.8 Flash on Vertex AI | plan and answer steps | returns JSON on request, which the workflow parses. Vertex AI also runs the tuning job (of `gemini-3.5-flash`, because 3.8 cannot be tuned) and the benchmark's judge, so one set of credentials covers all three |
| Docker Compose | local stack, demo, CI | the Compose files describe every service and its settings, and the health checks of the three serving containers; the same definitions run on a laptop, on the VM and in CI |
| GitHub Actions | [`.github/workflows/test.yml`](../.github/workflows/test.yml) | lint, tests with a coverage gate, image builds and two end-to-end jobs ([section 10](#continuous-integration)) |
| Weights & Biases | training and evaluation runs | one place to compare tuning runs and benchmark scores |

### Google Cloud components in use

These exist in the repository as scripts and configuration. Their status in the cloud is as the
[project history](project-history.md#cloud-run-deployment-and-gemini-access-milestones-3-and-4) and
[`deployment.md`](deployment.md#13-the-old-cloud-run-services) report it; none of them was changed or probed while
writing this document.

| Component | Used for | Defined in |
|---|---|---|
| Cloud Run services | `fomo-agent-api`, `fomo-frontend`, `fomo-rag-api` | `scripts/deploy_cloudrun.sh`, `scripts/deploy_rag.sh` |
| Cloud Run job | `fomo-rag-index`: builds the vector index from the published corpus | `scripts/deploy_rag.sh index-job`, [`src/rag/rag/publish_index.py`](../src/rag/rag/publish_index.py) |
| Cloud Build, Artifact Registry | building and storing the images | the two deploy scripts, `scripts/run_pipeline.sh` |
| Cloud Storage | one bucket. The application reads `serving/` (data versions) and `rag/` (index archives); [Data versioning](#data-versioning) lists the other prefixes (`dvc/`, `training/`, `pipeline-root/`, `sample/`, `snapshots/`) | `scripts/bucket_sync.sh`, `agent/fetch_data.py`, `rag/fetch_index.py`, `scripts/run_pipeline.sh` |
| Vertex AI | Gemini calls, supervised tuning, Vertex AI Pipelines | `agent/llm.py`, `src/training` |
| Cloud Logging and Monitoring | one JSON log entry per request, two log-based metrics and two alert policies | `agent/logs.py`, [`config/monitoring/`](../config/monitoring/), `scripts/setup_monitoring.sh` |
| Compute Engine VM | runs the corpus daemon every 24 hours and, from cron, `bucket_sync.sh push` (set up in Milestone 2; the VM is stopped now) | [project history, "GCP VM"](project-history.md#gcp-vm) and [Data versioning](#data-versioning); the cron entry itself is not in the repository |

### Cloud Run deployment view

**Figure 6. Technical architecture on Cloud Run**, as the deploy scripts and the README describe it. Blue: Cloud
Run services. Grey: batch work. Yellow: the bucket that hands data to the services. Purple: managed Google
services.

```mermaid
flowchart LR
    classDef run fill:#dbeafe,stroke:#2563eb,color:#111827
    classDef ext fill:#ede9fe,stroke:#7c3aed,color:#111827
    classDef store fill:#fde68a,stroke:#d97706,color:#111827
    classDef offline fill:#e5e7eb,stroke:#6b7280,color:#111827
    classDef person fill:#d1fae5,stroke:#059669,color:#111827

    user(["User's browser"]):::person -- "loads the page" --> fe["Cloud Run: fomo-frontend<br/>nginx with the built page"]:::run
    user -- "POST /ask" --> api["Cloud Run: fomo-agent-api<br/>hybrid retrieval"]:::run
    api -- "POST /retrieve" --> rag["Cloud Run: fomo-rag-api"]:::run
    api -- "plan, answer" --> gem["Vertex AI: Gemini 3.8 Flash"]:::ext
    api -- "one JSON entry per request" --> log["Cloud Logging, metrics, alerts"]:::ext
    vm["VM: corpus daemon (daily),<br/>bucket_sync.sh push (cron)"]:::offline -- "new data version" --> bucket[("GCS bucket<br/>serving/ and rag/")]:::store
    job["Cloud Run job: fomo-rag-index<br/>started by hand"]:::offline -- "index archive + manifest" --> bucket
    bucket -- "fomo.duckdb, docs.jsonl.gz at startup" --> api
    bucket -- "index archive at startup" --> rag
    bucket -- "published corpus" --> job
```

Deployment is started by hand with the two scripts and is not part of CI. What is in place for deployment, and
what is missing, is listed under [Deployment readiness](#deployment-readiness).

### Separation of concerns

Each part has its own folder, image, dependencies and tests, and talks to the others through a contract that is
defined in code.

| Boundary | Contract | Where it is defined | Tests on this boundary |
|---|---|---|---|
| frontend ↔ agent | `AskRequest`, `AgentResponse` | [`src/agent/agent/contracts.py`](../src/agent/agent/contracts.py) | `src/agent/tests/test_api.py` (the real models) and the Playwright tests (the real page against the real API). `App.test.jsx` checks the page against a hand-written response |
| agent ↔ retrieval | `POST /retrieve`, `Chunk` | [`src/rag/rag/api.py`](../src/rag/rag/api.py), `to_chunk()` in [`src/agent/agent/retrieval.py`](../src/agent/agent/retrieval.py) | `src/rag/tests/test_agent_contract.py`, which calls the service with the agent's own client |
| data pipeline → retrieval and agent | one document per line in `docs.jsonl`, validated as `DocRecord` | [`src/corpus/corpus/contract.py`](../src/corpus/corpus/contract.py) | `src/corpus/tests/test_corpus.py` checks the writer. The readers in `agent` and `rag` are tested against hand-written records, so no test connects the two sides |
| data pipeline → agent | the tables and views of the metrics database | [`src/corpus/corpus/metrics_schema.sql`](../src/corpus/corpus/metrics_schema.sql) | `src/agent/tests/test_gold_sql.py`, which runs the benchmark's SQL on a database built from this schema |
| training ↔ agent | the agent's answer prompt and the frozen benchmark split | `src/agent/agent/prompts.py`, `benchmark/splits/split_v1.json` | `src/training/tests/test_training.py` |

Training is optional at runtime. It produces a tuned model that the agent can use for the answer step only
(`LLM_ANSWER_MODEL`). In the second pipeline run the tuned `gemini-3.5-flash` scored lower than both the untuned
`gemini-3.5-flash` and the deployed `gemini-3.8-flash` (rubric coverage 0.283 against 0.320 and 0.306), so the
deployed service keeps `gemini-3.8-flash` for the answer step
([project history, "Milestone 3 runs"](project-history.md#milestone-3-runs-evidence-and-results)).

## 5. Data flow

Ingestion and preprocessing run offline: every 24 hours where the corpus daemon runs (the VM), or once per
`run_all.sh` run. The vector index is not rebuilt by the daemon. It is built when someone runs `rag index`,
`run_all.sh` or the cloud index job, so it can be older than the documents. Online inference runs for every
question and never calls GitHub or Hacker News.

### Data flow diagram

**Figure 7. Data flow**, from the sources to the page. Purple: external sources. Grey: offline steps. Yellow:
stored data. Blue: online inference.

```mermaid
flowchart TB
    classDef offline fill:#e5e7eb,stroke:#6b7280,color:#111827
    classDef store fill:#fde68a,stroke:#d97706,color:#111827
    classDef online fill:#dbeafe,stroke:#2563eb,color:#111827
    classDef external fill:#ede9fe,stroke:#7c3aed,color:#111827

    subgraph SRC ["Sources"]
        GH["GitHub API<br/>search, repository state, README, releases"]:::external
        HN["Hacker News<br/>Algolia search, Firebase items"]:::external
    end

    subgraph ING ["Ingestion and preprocessing: corpus, offline, daily on the VM"]
        SEL["select<br/>rank each area's repositories by stars gained in 30 days"]:::offline
        INGEST["ingest<br/>fetch README, release notes, HN threads; only what is due"]:::offline
        CDB[("corpus.duckdb<br/>raw fetches, document versions, ranking")]:::store
        PROC["process<br/>clean, validate against the contract, metrics, data version"]:::offline
        PUB["publish"]:::offline
    end

    subgraph STORE ["Storage and index"]
        DOCS[("docs.jsonl<br/>one cleaned document per line")]:::store
        FDB[("fomo.duckdb<br/>repos, repo_daily_metrics, repo_trends, hn_stories, ...")]:::store
        IDX["rag index, run on request<br/>split by heading, 1,200 characters, 150 overlap, embed"]:::offline
        VDB[("vector_db<br/>Chroma, cosine distance")]:::store
    end

    subgraph ONLINE ["Online inference: per question"]
        RAGAPI["rag-api<br/>top-k chunks for a query"]:::online
        AG["agent-api<br/>retrieve, plan, guarded SQL, answer"]:::online
        FE["web page in the browser<br/>answer, table, SQL, sources"]:::online
    end

    GH --> SEL
    SEL --> INGEST
    GH --> INGEST
    HN --> INGEST
    INGEST --> CDB
    CDB --> PROC
    PROC --> PUB
    PUB --> DOCS
    PUB --> FDB
    DOCS --> IDX
    IDX --> VDB
    VDB --> RAGAPI
    RAGAPI -- "chunks" --> AG
    DOCS -. "keyword search (hybrid, corpus)" .-> AG
    FDB -- "result rows" --> AG
    AG -- "AgentResponse" --> FE
```

### Stages

| Stage | Code | Input → output |
|---|---|---|
| select | `corpus/rank.py` | [`config/areas.yaml`](../config/areas.yaml) (63 areas, each with GitHub topics) → for every area, the repositories ranked by stars gained in the last 30 days; seed projects are always kept |
| ingest | `corpus/pipeline.py`, `corpus/sources/` | tracked repositories → README, release notes and Hacker News threads. A source is fetched again when a change signal says so (a new commit on the default branch, a new release tag) or when its own timer is due (for example a weekly pass for READMEs, and by age for Hacker News threads) |
| process | `corpus/stages.py`, `corpus/clean.py`, `corpus/contract.py` | stored texts → cleaned text, validated against the `DocRecord` contract; pipeline metrics; a `data_version` (a hash over the ids and content hashes of all current documents) |
| publish | `corpus/publish.py`, `corpus/metrics_db.py` | `corpus.duckdb` → `docs.jsonl` (current documents), `docs/<day>.jsonl.gz` (daily ledger), `hot.json`, a manifest, `dashboard.json` and `fomo.duckdb`, all in the folder of the corpus database (`data/` by default). Each file is written to a temporary file and renamed |
| verify | `corpus/checks.py` | rules the data must satisfy after a cycle (for example: no document with two current versions, every hash matches its text). Results are stored in the corpus database. A failed rule of severity "error" makes the command exit non-zero, which stops a `run_all.sh` run; a "warn" rule does not. The check does not hold publication back: `run_all.sh` publishes before it, and the daemon publishes after it either way |
| index | `rag/index.py`, `rag/chunker.py`, `rag/scope.py` | `docs.jsonl` → chunks split at Markdown headings and then by length; each chunk is embedded together with its repository, area, document type and title, and stored with those fields as metadata |

### Storage and retrieval details

| Store | Format | Written by | Read by | How it is queried |
|---|---|---|---|---|
| `data/corpus.duckdb` | DuckDB | the corpus only | the corpus only | never read by the serving path |
| `data/docs.jsonl` | JSON lines, one current document each | `corpus publish` | `rag index`; the agent's keyword retriever | keyword retriever: documents ranked by the share of query words found in their title, repository name and first 1,500 characters |
| `data/fomo.duckdb` | DuckDB: exported tables and views over them | `corpus publish` | `agent-api` | SQL written by the model, checked by the guard, run on a read-only connection. The prompt describes eight tables and views (`repos`, `repo_daily_metrics`, `repo_trends`, `hn_stories` and four more) and leaves the raw tables out; the guard does not enforce that choice |
| `data/vector_db` | Chroma persistent directory, collection `fomo_docs` | `rag index` | `rag-api` | the query is embedded and the closest chunks by cosine distance are returned. The service accepts exact filters on document type, repository and area; the agent sends `repo_name` when a question names a tracked repository (with `doc_type` `readme` for a licence question), and none otherwise |
| bucket `serving/<data_version>/` | the published files, one immutable folder per version | `scripts/bucket_sync.sh push` (hourly from cron on the pipeline VM, per the script) | `agent-api` on Cloud Run at startup; also the index job, `training evaluate` and `bucket_sync.sh pull` | `latest.json` names the newest version |
| bucket `rag/` | `vector_db_<UTC time>.tar.gz`, with a manifest when the index job wrote it | `rag publish-index` in the index job, or `deploy_rag.sh publish` for a local store | `rag-api` on Cloud Run, at startup | the archive is unpacked into the container |

The index built in the cloud does not hold every document. It keeps every README and Hacker News story and the 10
newest release notes of each repository (139,307 chunks on 2026-11-21, per
[`benchmark/evaluation/retrieval_ms4.md`](../benchmark/evaluation/retrieval_ms4.md)), because the full set would not
fit in the service's memory. A local `rag index` run indexes everything in `docs.jsonl`.

### Data versioning

Moved here from the README on 2026-12-15; it describes the set-up of Milestone 2 (2026-10-21). The producers it
names, the corpus daemon and the cron jobs on the Milestone 2 VMs, are not running now (the VMs are stopped), so
nothing writes to the bucket on a schedule. The pods of the GKE deployment download the newest published version
when they start ([Deployment readiness](#deployment-readiness); `scripts/deploy_gke.sh restart` starts new ones).

| Data | Versioned how | Read by |
|---|---|---|
| corpus documents | daily ledger `data/docs/<day>.jsonl.gz` (append-only, dated) + `data_version` = sha256 of all current (doc_id, content_hash), stamped in every published file; `CORPUS_DVC=1` pins each cycle with DVC + git tag | rag-index, agent |
| `fomo.duckdb` (metrics), `hot.json`, manifest, `vector_db` | `fomo.duckdb` is rebuilt by the corpus at every publish and records the `data_version` it came from (`export_meta`); `scripts/snapshot.sh` → `data/snapshots/<UTC time>/` with `VERSION.json` (sha256 per file, corpus `data_version`, git commit, which container reads what); taken at the end of every `run_all.sh`; `--list` shows them | agent-api (SQL), rag (query) |
| benchmark sets | git (`version`, `snapshot_date` in the file) | agent evaluate |

**On GCP.** Everything lands in one bucket, `gs://fomosavior-dvc-508704` (us-east1, same region as the VM, public
access blocked; the VM's service account writes to it, no key file):

| Prefix | What | Written by |
|---|---|---|
| `dvc/` | DVC remote: the corpus's daily ledger, `hot.json` and manifest, content-addressed | the corpus daemon on the VM, every 24 h (`CORPUS_DVC=1`): `dvc add` → `dvc push` → git commit + tag `corpus_<data_version>` |
| `serving/<data_version>/` + `serving/latest.json` | what the serving containers read: `docs.jsonl.gz`, `hot.json`, `fomo.duckdb`, manifest, DVC pointers; one immutable folder per version, `latest.json` points at the newest | `scripts/bucket_sync.sh push` on fomo-ms2, hourly cron (no-op unless the corpus published a new version) |
| `rag/` | dated tarballs of the Chroma vector store (`vector_db_<UTC time>.tar.gz`) | after a `rag index` run |
| `sample/<UTC time>/` | the complete sample pipeline run: `docs.jsonl`, `hot.json`, `fomo.duckdb`, manifest, logs | after `SAMPLE=1 ./scripts/run_all.sh` |
| `snapshots/` | `scripts/snapshot.sh` output (`VERSION.json` + hashed files) | after a full `run_all.sh` |

**Who reads it.** fomo-ms2 is the only producer. fomo-frontend runs `scripts/bucket_sync.sh pull <repo> --restart`
hourly from cron: when `latest.json` names a new version it downloads it into `data/` and restarts `agent-api`. A laptop
gets the same data with `./scripts/bucket_sync.sh pull` (after `gcloud auth login`), or any earlier one with
`--version <data_version>`; `./scripts/bucket_sync.sh list` shows what is there.

Any corpus version comes back with `git checkout corpus_<data_version> && dvc pull` in the VM's checkout (the
daemon's commits and tags stay on the VM unless `CORPUS_DVC_GIT_PUSH=1`). Set up on 2026-10-21: bucket,
`dvc init`, `dvc remote add -d gcs gs://fomosavior-dvc-508704/dvc`, `CORPUS_DVC=1` in the VM's `.env`.

## 6. Sequence diagrams

### Main flow: one question

**Figure 8. One question, from the page to the answer.** The steps are in the order the code runs them
([`src/agent/agent/workflow.py`](../src/agent/agent/workflow.py)). Retrieval comes first, before the model is
called. The workflow makes at most four model calls: plan, a second look at a refusal when the retrieved context
holds documents of a project the question names (`prompts.RECHECK`), one optional retry of the SQL, answer. A
question that one of the
fixed queries answers ([`fastpath.py`](../src/agent/agent/fastpath.py): the 30-day star ranking of one area or one
language, or how many repositories an area tracks, by the website's own definitions) skips retrieval and the plan
call: its SQL goes through the same guard, and the only model call is the answer. Every model call of one question
ends within 75 seconds (`trace.route` says which path answered). (The model client may
repeat a call that fails with a retryable error: see [How failures are handled](#how-failures-are-handled).)

The diagram shows the default local stack, where the retriever is an HTTP client for `rag-api`. With `hybrid`,
the same step asks each side for 20 results (a keyword search over the documents, and `POST /retrieve` with
`k = 20`), merges the two rankings and keeps 5 chunks, one per document; if one side fails, the other side's
chunks are used and `trace.retrieval_error` still records the failure. In the demo the LLM is the fake LLM and
the retriever reads sample chunks, so `rag-api` and Gemini take no part.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant FE as React page (browser)
    participant API as agent-api (FastAPI)
    participant WF as Agent workflow
    participant RAG as rag-api
    participant DB as DuckDB (fomo.duckdb)
    participant LLM as LLM (Gemini on Vertex AI)

    U->>FE: type a question, press Ask
    FE->>API: POST /ask {question, session_id}
    API->>DB: open a read-only connection
    alt the database file cannot be opened
        API-->>FE: 200 AgentResponse, behavior "error"
    else the database is open
        API->>WF: run(question, connection, session)
        WF->>RAG: POST /retrieve {query, k = 5}
        RAG-->>WF: chunks with title, link and repository
        Note over WF,RAG: if retrieval fails, the reason goes into trace.retrieval_error and the workflow goes on without context
        WF->>DB: read the data window and the columns of the tables and views
        DB-->>WF: columns, what is empty, first and last day of data
        WF->>LLM: plan prompt with schema, chunks, conversation, question
        LLM-->>WF: JSON plan with behavior, sql, definition, message, context_ids
        alt behavior is clarify or refuse
            WF->>WF: the plan's message becomes the answer, no SQL runs
        else behavior is answer or partial
            opt the plan contains SQL
                WF->>WF: SQL guard, one SELECT or WITH statement without write keywords
                WF->>DB: run the query, at most 1,000 rows
                DB-->>WF: rows, or an error
                opt the query failed or the guard rejected it
                    WF->>LLM: the same prompt plus the SQL and its error
                    LLM-->>WF: corrected SQL, run once more
                    Note over WF,LLM: a second failure ends the request with behavior "error"
                end
            end
            Note over WF,LLM: a plan with neither SQL nor a cited chunk ends the request with behavior "error"
            WF->>LLM: answer prompt with up to 30 result rows and the cited chunks
            LLM-->>WF: JSON with the answer text
            Note over WF,LLM: if this call fails, a fallback text with the first rows becomes the answer and trace.answer_error says why
        end
        WF->>WF: remember the turn for this session, unless it was an error
        WF-->>API: AgentResponse with answer, table, sql, sources, trace
        API->>API: write one log entry, without the question text
        API-->>FE: 200 AgentResponse
    end
    FE-->>U: show the card for the behavior and, for an answer, the evidence panel
```

### Clarification and a new chat

**Figure 9. A vague question, the reply, and a new chat.** The session id ties the reply to the first question.

```mermaid
sequenceDiagram
    actor U as User
    participant FE as React page (browser)
    participant API as agent-api

    U->>FE: asks "What's the most popular Python package manager?"
    FE->>API: POST /ask {question, session_id = null}
    API-->>FE: behavior "clarify", answer = one question, session_id = S
    FE-->>U: clarify card, the question box is emptied
    U->>FE: replies "GitHub stars"
    FE->>API: POST /ask {question, session_id = S}
    Note over API: the plan prompt now contains the earlier turn
    API-->>FE: behavior "answer", with table and sql
    FE-->>U: answer card and evidence panel
    U->>FE: presses New chat
    FE->>API: DELETE /sessions/S
    API-->>FE: {"cleared": true}
    FE-->>U: empty page
```

## 7. API contract

Both services are FastAPI applications. Each serves an interactive description at `/docs` and its OpenAPI 3.1
schema at `/openapi.json`. The tables below were checked on 2026-11-24 against those schemas and against the
status codes the two applications return. Requests and responses are JSON. Neither API has authentication. The
corpus has no HTTP API: other components read the files it publishes.

| Service | Local address | Routes | Models |
|---|---|---|---|
| Agent API, `agent-api` | `http://localhost:8000` | [`src/agent/agent/api.py`](../src/agent/agent/api.py) | [`src/agent/agent/contracts.py`](../src/agent/agent/contracts.py) |
| Retrieval API, `rag-api` | `http://localhost:8001` | [`src/rag/rag/api.py`](../src/rag/rag/api.py) | the same file |

### Agent API

| Method | Endpoint | Purpose | Request | Success response | Error behaviour |
|---|---|---|---|---|---|
| `POST` | `/ask` | answer one question | JSON body: [`AskRequest`](#askrequest) | `200` with an [`AgentResponse`](#agentresponse) | `422` when the body is not valid (empty, too long or missing question, not JSON). `429` with `{"detail": {error, limit, retry_after_s, message}}` and a `Retry-After` header when a request limit is reached ([`ratelimit.py`](../src/agent/agent/ratelimit.py), added in Milestone 5); the agent does not run. A failure inside the agent is **not** an HTTP error: `200` with `behavior: "error"` |
| `GET` | `/health` | status of the process and its settings | none | `200` with `status`, `llm`, `model`, `retriever`, `db`, `db_exists` | always `200` with `status: "ok"` while the process runs. `db_exists` says whether the database file exists; model access and the retriever are not checked |
| `DELETE` | `/sessions/{session_id}` | forget a conversation | path parameter | `200` with `{"cleared": true}` or `{"cleared": false}` | an unknown id is not an error: `cleared` is `false` |
| `GET` | `/docs`, `/openapi.json` | interactive documentation and schema | none | HTML, JSON | none. The `/docs` page loads Swagger UI from a CDN |

#### `AskRequest`

| Field | Type | Required | Meaning |
|---|---|---|---|
| `question` | string, 1 to 2,000 characters | yes | the question, or the reply to a clarifying question |
| `session_id` | string or null | no | the `session_id` of the previous response; leave it out to start a new conversation |

#### `AgentResponse`

| Field | Type | Meaning |
|---|---|---|
| `session_id` | string | send it back with the next question to continue the conversation. The server creates it when the request has none; it is empty when the database could not be opened |
| `question` | string | the question as received |
| `behavior` | `answer`, `partial`, `clarify`, `refuse` or `error` | what the agent did; the page chooses its card from this |
| `answer` | string | the text to show: the answer, the clarifying question, the refusal reason or the error message |
| `definition` | string | the metric and time window the answer used |
| `sql` | string | the query that produced `table`; empty when no query ran. After two failed attempts it holds the last failed query and `table` is null |
| `table` | `{columns, rows, truncated}` or null | the query result; `truncated` is true when there were more than 1,000 rows |
| `sources` | list of `Chunk` | the retrieved chunks the plan cited: `id`, `text`, `source`, `title`, `url`, `repo`, `score`, `metadata` (other stored fields, such as the area, the document type and the distance) |
| `data_window` | `{start, end}` | the period the data covers: `start` is the day from which at least half of the repositories have data, `end` the last day with data. Both are null when the database could not be opened |
| `error` | string or null | technical reason, set only when `behavior` is `error` |
| `trace` | object | `model`, `llm_calls`, `sql_attempts`, `retrieved_ids`, `retrieval_error`, `answer_error`, `latency_ms`, `steps_ms` (time per step), `route` (`planner`, or the fixed query that answered: `area_ranking`, `language_ranking`, `area_count`) |

#### Conventions that are easy to miss

- **Application errors arrive with HTTP 200.** A missing database, a failed plan call (for example missing
  credentials or a `403` from the model) or SQL that failed twice all return `200` with `behavior: "error"`, a
  message in `answer` and the reason in `error`. The page therefore handles one response shape. A client must
  check `behavior`, not only the status code.
- **Degraded answers are still answers.** When retrieval fails, the response is a normal answer with
  `trace.retrieval_error` set. When the answer call fails, `answer` holds a fallback text with the first 5 rows of
  the query result (or, when no query ran, a sentence saying the written answer could not be generated) and
  `trace.answer_error` says why. In both cases `error` is null.
- **Conversations live in the server's memory**: the last 5 turns of up to 1,000 sessions, lost when the process
  restarts. A client may also send an id of its own choosing.
- **Values in `table.rows` are JSON values**: dates and timestamps as ISO strings (a timestamp at midnight as a
  date), decimals as numbers, non-finite numbers as null, and any other type as text.
- **Cross-origin requests** are allowed from the origins in `FOMO_CORS_ORIGINS` (default: any). The Cloud Run
  deployment sets it to the page's address.
- **The question text is not logged**, only its length. The `error` field is logged, and for a failed query it
  holds the database's message, which can quote parts of the SQL the model wrote.

#### Example

```bash
curl -s -X POST http://localhost:8000/ask -H 'Content-Type: application/json' \
  -d '{"question": "Which Rust database projects gained the most stars in the past 30 days?"}'
```

<details>
<summary>Response (captured on 2026-11-24 from the default local stack with the fake LLM and a sample index; three of the five rows and three of the five retrieved ids are left out)</summary>

```json
{
  "session_id": "1b30e9e4ee2d",
  "question": "Which Rust database projects gained the most stars in the past 30 days?",
  "behavior": "answer",
  "answer": "[fake LLM] The query returned 5 rows. First: repo_name=old/deaddb, domain=rust-database, stars_total=13784.",
  "definition": "stars_total = latest star count (the fake LLM always runs this query)",
  "sql": "SELECT repo_name, domain, stars_total FROM repos ORDER BY stars_total DESC LIMIT 5",
  "table": {
    "columns": ["repo_name", "domain", "stars_total"],
    "rows": [["old/deaddb", "rust-database", 13784], ["new/rustdb", "rust-database", 12588]],
    "truncated": false
  },
  "sources": [],
  "data_window": {"start": "2026-05-11", "end": "2026-11-23"},
  "error": null,
  "trace": {
    "model": "fake",
    "llm_calls": 2,
    "sql_attempts": 1,
    "retrieved_ids": ["gh_readme:1:e4d4846ad5d5", "gh_readme:4:48e2ea543474"],
    "retrieval_error": null,
    "answer_error": null,
    "latency_ms": 317,
    "steps_ms": {"retrieve": 252, "schema": 61, "plan": 0, "query": 2, "answer": 0}
  }
}
```

</details>

Five sample responses saved in Milestone 2 are in [`src/agent/examples/`](../src/agent/examples/): two answers, a
clarification, a refusal and an error, none for `partial`. They predate the `answer_error` and `steps_ms` fields.

### Retrieval API

| Method | Endpoint | Purpose | Request | Success response | Error behaviour |
|---|---|---|---|---|---|
| `POST` | `/retrieve` | the chunks closest to a query | JSON body: [`RetrieveRequest`](#retrieverequest) | `200` with `{chunks, took_ms}`, closest chunk first | `422` for an invalid body. `503` with `{"detail": "retrieval failed: ..."}` when the store or the embedding model fails. An empty index is not an error: `200` with `chunks: []` |
| `GET` | `/health` | status of the index | none | `200` with `status` (`ok` or `empty`), `collection`, `chunks`, `embedding`, `index_path`, `index` | `status: "empty"` means the service is up but nothing is indexed |
| `GET` | `/docs`, `/openapi.json` | interactive documentation and schema | none | HTML, JSON | none |

#### `RetrieveRequest`

| Field | Type | Required | Meaning |
|---|---|---|---|
| `query` | string, 1 to 2,000 characters | yes | the text to search for |
| `k` | integer, 1 to 50, default 5 | no | how many chunks to return |
| `doc_type` | one string or a list | no | exact filter on the document type. The stored types are `readme`, `release_note` and `hn_story`; the value is not validated, and an unknown type matches nothing |
| `repo_name` | one string or a list | no | exact filter on the repository |
| `domain` | one string or a list | no | exact filter on the area |

Each returned chunk has `text`, `source`, `section` and `distance` (cosine, lower is closer), and the fields of
its document: `doc_id`, `doc_type`, `title`, `source_url`, `repo_name`, `domain`. Four more stored fields are
passed through without being declared in the schema: `repo_id`, `event_time`, `content_hash` and `chunk_index`.

The agent's client (`HttpRetriever`) posts `{"query", "k"}` (with `repo_name` for a question that names a tracked
repository, and `doc_type` for a licence question) with a 10-second socket timeout and maps each chunk
onto its own `Chunk` model.

#### Example

```bash
curl -s -X POST http://localhost:8001/retrieve -H 'Content-Type: application/json' \
  -d '{"query": "What is DuckDB?", "k": 3}'
```

<details>
<summary>Response (captured on 2026-11-24 from the default local stack with a sample index; the first of three chunks)</summary>

```json
{
  "chunks": [
    {
      "text": "Repository: duckdb/duckdb\nDomain: analytical-engines\nDocument type: readme\nTitle: duckdb/duckdb README\n\nduckdb/duckdb\n\nDuckDB is an analytical in-process SQL database.",
      "source": "github",
      "section": "duckdb/duckdb",
      "distance": 0.2676117420196533,
      "doc_id": "gh_readme:1",
      "doc_type": "readme",
      "title": "duckdb/duckdb README",
      "source_url": "https://github.com/duckdb/duckdb",
      "repo_name": "duckdb/duckdb",
      "domain": "analytical-engines",
      "repo_id": 8212,
      "event_time": "2026-10-01T00:00:00",
      "content_hash": "28d1c1ee88b6002d019f1fbb23e767534cb0c341851c6acb1fea519977f7e084",
      "chunk_index": 0
    }
  ],
  "took_ms": 313
}
```

</details>

## 8. Code organization

```text
FOMOsavior/
├── README.md                     project overview, run instructions, evidence of earlier milestones
├── docker-compose.yml            the default local stack: every service, its settings and health checks
├── docker-compose.demo.yml       the credential-free demo stack (also what CI's browser tests start)
├── docker-compose.adc.example.yml  template for mounting your own Google login into the agent and training containers
├── .env.example                  settings read by Compose; copy to .env (git-ignored)
├── ruff.toml                     lint rules for the Python code under src/
├── src/
│   ├── frontend/                 the web page
│   │   ├── src/App.jsx           page state and layout; picks the card for each behavior
│   │   ├── src/api.js            the two calls to the agent API
│   │   ├── src/components/       QuestionBox, AnswerCard, ClarifyRow, RefusalCard, ErrorCard, EvidencePanel, DomainsPanel
│   │   ├── src/test/             Vitest: components, the page with a faked network, the API client
│   │   ├── e2e/app.spec.js       Playwright: user flows in a real browser against the demo stack
│   │   └── Dockerfile            build with Node, serve with nginx
│   ├── agent/                    the backend API and the agent
│   │   ├── agent/__main__.py     command line: serve, ask, evaluate, fake-db, retrieval-eval
│   │   ├── agent/api.py          FastAPI routes: POST /ask, GET /health, DELETE /sessions/{id}
│   │   ├── agent/workflow.py     retrieve -> plan -> guarded SQL -> answer -> memory
│   │   ├── agent/contracts.py    AskRequest, AgentResponse, Chunk
│   │   ├── agent/sqlguard.py     static SQL check and the read-only connection
│   │   ├── agent/retrieval.py    retrievers: fake, corpus (keyword), rag, http, hybrid
│   │   ├── agent/llm.py          Gemini on Vertex AI, Gemini API, or fake_llm.py
│   │   ├── agent/prompts.py, schema_context.py, content_filter.py   what the model is shown
│   │   ├── agent/memory.py       conversation memory, per session
│   │   ├── agent/fetch_data.py, logs.py   Cloud Run: download the data at startup, JSON logs
│   │   ├── agent/evaluate.py, rubric.py, retrieval_eval.py, tracking.py   benchmark scoring
│   │   ├── agent/fakes.py, data/fake_chunks.json   the synthetic metrics database and the sample chunks of the demo and the tests
│   │   └── tests/                unit and integration tests, including test_demo.py and test_startup.py for the start scripts
│   ├── rag/                      retrieval
│   │   ├── rag/chunker.py, index.py, scope.py, loader.py   documents -> chunks -> Chroma
│   │   ├── rag/retrieve.py, store.py                       vector search
│   │   ├── rag/api.py            FastAPI routes: POST /retrieve, GET /health
│   │   ├── rag/publish_index.py, fetch_index.py            build and publish the index; download it on Cloud Run
│   │   └── tests/                unit tests, API tests, contract tests against the agent's retrievers; fixtures/docs.sample.jsonl
│   ├── corpus/                   data engineering
│   │   ├── corpus/rank.py, pipeline.py, sources/           select and ingest
│   │   ├── corpus/clean.py, contract.py, stages.py, metrics.py, versioning.py   process
│   │   ├── corpus/publish.py, metrics_db.py, metrics_schema.sql                publish; the metrics database
│   │   ├── corpus/checks.py      preflight and postcheck
│   │   ├── dashboard/app.py      the pipeline dashboard
│   │   ├── docker-compose.yml    the corpus services, included by the root file
│   │   └── tests/                the pipeline against a fake GitHub and Hacker News
│   └── training/                 fine-tuning and evaluation (not part of serving)
│       ├── training/split.py, build_sft.py, tune.py, evaluate.py, pipeline.py
│       └── tests/
├── scripts/
│   ├── run_all.sh, run_all.ps1   one command: the pipeline and the stack; --demo / -Demo for the demo
│   ├── e2e_local.sh              end-to-end check of the default stack with rag-api
│   ├── deploy_cloudrun.sh, deploy_rag.sh   Cloud Run deployment, run by hand
│   ├── bucket_sync.sh, snapshot.sh         publish data versions to the bucket; local dated snapshots
│   ├── corpus_up.sh, corpus_down.sh, ...   the corpus daemon and its dashboard
│   └── run_pipeline.sh, setup_monitoring.sh   Vertex AI pipeline; log-based metrics and alerts
├── config/
│   ├── areas.yaml, areas.sample.yaml       which areas the corpus follows (63, and a 2-area sample)
│   └── monitoring/                         log-based metrics and alert policies, as files
├── benchmark/                    question sets, the frozen split, evaluation write-ups
├── .github/workflows/test.yml    CI: lint, tests with coverage, image builds, two end-to-end jobs
├── docs/
│   ├── design.md                 this document
│   ├── credentials.md            which service needs which credential, and how to log in
│   └── ms3/, ms3_evidence/, ms4_evidence/   screenshots and logs kept as evidence
├── img/                          the Milestone 2 architecture diagrams shown in the project history
└── slides_n_screenshots/         slides, VM screenshots and the UI mock-ups
```

Each folder under `src/` is one service with its own `Dockerfile`, dependency lockfile and tests (`tests/` in the
Python services; `src/test/` and `e2e/` in the frontend). `data/` and `secrets/` exist in a checkout but are
git-ignored: they hold the generated data and local credentials.

Every shell script in `scripts/` starts with `#!/usr/bin/env bash` and is recorded as executable in git, so the
commands in this document and in the README that start one directly (`./scripts/run_all.sh`,
`scripts/deploy_rag.sh deploy`) work as written in a Linux or macOS clone. `run_all.sh` starts its one helper,
`snapshot.sh`, through `bash`, so that step also works where the executable bit has been lost, for example in a
zip download.

## 9. Local startup and deployment readiness

### Credential-free demo

Needs Docker with a current Compose v2 (and `curl` for the Bash script's last check). No `.env`, no tokens, no
Google login.

```bash
./scripts/run_all.sh --demo          # Windows PowerShell: .\scripts\run_all.ps1 -Demo
./scripts/run_all.sh --demo-down     # Windows PowerShell: .\scripts\run_all.ps1 -DemoDown
```

The script builds two images and starts `docker-compose.demo.yml` with `up -d --build --wait` and a timeout of
300 seconds. It then checks from the host that `GET /health` reports `db_exists: true` and that the page answers,
and only then prints the addresses: the page on <http://localhost:3000>, the API on <http://localhost:8000/docs>.
(Without `curl` the Bash script relies on the containers' health checks alone.) The demo is its own Compose
project (`fomo-demo`). It mounts neither `data/` nor `secrets/` and writes nothing on the host. Stopping it
removes its containers and its network; the two images stay.

Verified on 2026-11-24 with both scripts: ready in under 30 seconds with the image layers cached, both containers
healthy, the six browser tests passing, and no container or network left after `--demo-down`.

By hand, without the script: `docker compose -f docker-compose.demo.yml up --build` (CI starts the same file with
`up -d --build --wait` for its end-to-end tests). At every start `agent-api` builds a synthetic metrics database with
`agent fake-db` inside its container (`/tmp/demo.duckdb`). Its dates are fixed, so the numbers are the same on every
machine and every day. The containers get no credentials, whatever `.env` holds. The health check is
<http://localhost:8000/health> (`db_exists: true` when ready), and every answer in the page is a real `POST /ask` from
the browser to the API. To remove the images too: `docker compose -f docker-compose.demo.yml down --rmi local`.
These paragraphs and the table were the README's "Demo mode" until 2026-12-15.

| | Demo mode (`--demo`) | Real Gemini mode (the default stack below, with Google credentials) |
|---|---|---|
| Data | synthetic: 7 repos, 197 days ending 2026-10-14, built inside `agent-api`'s container at every start; the same metrics every time (only the time stamps of when it was built differ) | collected by the corpus from GitHub and Hacker News (`data/fomo.duckdb`) |
| Answers | offline fake LLM: keyword rules pick the behaviour and SQL questions all run one fixed query; answers start with `[fake LLM]` | Gemini (`gemini-3.8-flash`) plans the SQL and writes the answer |
| Retrieval | sample chunks packaged with the agent (`FOMO_RETRIEVER=fake`) | the retrieval service `rag-api` over the vector store (`FOMO_RETRIEVER=http`); the Cloud Run deployment also merges in keyword search (`hybrid`) |
| Credentials | none: the demo's containers get no credentials, whatever `.env` holds | GitHub token, and Google ADC or `GEMINI_API_KEY` |
| Network | to build the images (base images, Python and npm packages); the API docs page (`/docs`) loads Swagger UI from a CDN in your browser | GitHub, Hacker News, Vertex AI |
| Shows | the app working end to end: web page, API, SQL guard, conversation memory, answer / clarify / refuse | real answers about real projects |

- **Ports:** if 8000 or 3000 is taken (for example by a running normal stack), set `AGENT_API_PORT` and
  `FRONTEND_PORT` in `.env`; the demo builds the web app against the API port it uses. The browser tests then need
  `E2E_BASE_URL` and `E2E_API_URL` ([`testing.md`](testing.md)).
- **Platforms:** the Bash script (Linux, macOS, Git Bash on Windows) uses `curl` for its final check, and the
  PowerShell one uses `Invoke-RestMethod`; both start the same Compose file as CI.
- **Tests:** [`src/agent/tests/test_demo.py`](../src/agent/tests/test_demo.py) checks, with no Docker needed, the demo
  stack's definition, its database (fixed dates, the same metrics every time, never the real snapshot), the example
  questions through `POST /ask`, the health check, and both scripts against a stand-in `docker`. The browser tests in
  [`src/frontend/e2e/`](../src/frontend/e2e/app.spec.js) run against the real demo stack ([`testing.md`](testing.md)).

### Default local stack

Needs a GitHub token for the data steps. Google credentials are optional: when neither `GCP_PROJECT` nor
`GEMINI_API_KEY` is set, `run_all.sh` sets `FOMO_LLM=fake`, so the stack still starts.

```bash
cp .env.example .env                 # put GITHUB_TOKEN in it
SAMPLE=1 ./scripts/run_all.sh        # sample mode: the pipeline on two areas, kept apart under data/sample/
./scripts/run_all.sh                 # all 63 areas; the first corpus pass takes 1 to 2 hours, per the script
./scripts/run_all.sh --serve         # skip the data steps; serve what is already in data/
docker compose down                  # stop it
```

`run_all.sh` builds every image, runs the corpus preflight and the stages select, ingest, process, publish and
verify, then `rag index`, takes a dated snapshot of the data, and starts `rag-api`, `agent-api` and `frontend`.
It then waits until `agent-api` answers and reports that the metrics database it reads exists; otherwise it names
the missing file and stops with an error ([Readiness and health checks](#readiness-and-health-checks)).
On Windows PowerShell the same runs are `.\scripts\run_all.ps1 -Sample`, `.\scripts\run_all.ps1` and
`.\scripts\run_all.ps1 -Serve` (the PowerShell script takes no snapshot). The page is on port 3000, the agent API
on 8000, the retrieval API on 8001. The demo publishes the same ports 3000 and 8000, so to run both at once set
`AGENT_API_PORT` and `FRONTEND_PORT` for one of them.

**Sample mode and normal mode.** The corpus exports the metrics database next to its own database, and the agent
has to be given that same file. Both scripts therefore move the two settings together:

| | Normal mode | Sample mode (`SAMPLE=1`, `-Sample`) |
|---|---|---|
| Areas | `config/areas.yaml` (63) | `config/areas.sample.yaml` (2) |
| The corpus writes to | `data/` | `data/sample/` |
| Metrics database the agent reads (`FOMO_DB_PATH`) | `data/fomo.duckdb` | `data/sample/fomo.duckdb` |
| Vector index | `data/vector_db` | the same `data/vector_db`: the sample's documents are added to it |

A sample run neither reads nor changes a full run's `data/fomo.duckdb`. The mode lasts for one run of the script:
`./scripts/run_all.sh --serve` serves the full data again, and `SAMPLE=1 ./scripts/run_all.sh --serve` serves the
sample without collecting again. A one-off command such as `docker compose run --rm agent ask` starts its own
container and reads the full run's database unless it is given `FOMO_DB_PATH=/app/data/sample/fomo.duckdb`; the
script prints the command to use.

One thing to know before relying on this stack: with `GCP_PROJECT` set but no working Google login, the agent
stays on Gemini. The stack starts and the health checks pass, but every question returns `behavior: "error"`.
The same happens during a restriction of Gemini access.

The two data-collecting runs (`SAMPLE=1` and the full run) were **not** executed for this document: they call the
GitHub API with a token and take from minutes to hours. What was verified, in a separate copy of the checkout so
that existing data was not touched and with the fake LLM:

- The serving part, started from the same Compose file by `scripts/e2e_local.sh` with a synthetic metrics
  database and a sample index, and every image of the stack building with `docker compose build`.
- The start-up of both modes with `--serve` and `-Serve`, in Bash and in Windows PowerShell. With an export made
  by `corpus publish` under each mode's settings (from an empty corpus database), sample mode served
  `data/sample/fomo.duckdb` and normal mode `data/fomo.duckdb`; with the file missing, both scripts named it and
  exited with an error; no database file was changed.

### Docker configuration

Every service is a container built from the `Dockerfile` in its own folder. Settings come from `.env`, which is
optional and git-ignored. No credential is built into an image.

| Service | Image built from | Host port | Mounted from the host | Started by |
|---|---|---|---|---|
| `frontend` | `src/frontend/Dockerfile`: Node 22 builds the page, nginx serves it | 3000 (`FRONTEND_PORT`) | nothing | default stack, demo |
| `agent-api` | `src/agent/Dockerfile`: Python 3.12, dependencies from `uv.lock` | 8000 (`AGENT_API_PORT`) | default stack: `data/` and `benchmark/`, and `secrets/` read-only. Demo: only the metrics schema file, read-only | default stack, demo |
| `rag-api` | `src/rag/Dockerfile`: the embedding model is downloaded into the image at build time | 8001 (`RAG_API_PORT`) | `data/` (read-only), `data/vector_db` | default stack |
| `agent`, `rag`, `corpus`, `training` | the images above, `src/corpus/Dockerfile`, `src/training/Dockerfile` | none | `data/` and what each command needs | `docker compose run --rm <service> <command>`. They have no profile, so a bare `docker compose up` starts them too; they print their help or status and exit |
| `select`, `ingest`, `process`, `publish`, `verify` | the corpus image | none | `data/`; `config/` and `secrets/` read-only | profile `pipeline`, as a chain |
| `rag-index` | the rag image | none | `data/` (read-only), `data/vector_db` | profile `pipeline`, after `verify` |
| `corpus-daemon` | the corpus image | none | `data/`; `config/` and `secrets/` read-only; the repository itself, for the DVC step | profile `daemon` |
| `corpus-dashboard` | the corpus image | 8501 on the loopback address only | `data/` (read-only) | profile `dashboard` |

The demo stack is a separate Compose file and project, so it never shares containers, networks or volumes with
the default stack.

### Readiness and health checks

| Service | Health check | Healthy means | Waits for |
|---|---|---|---|
| `rag-api` | `GET /health` answers | the process is up and the embedding model is loaded. It does **not** mean the index has content: an empty index reports `status: "empty"` and is still healthy | nothing |
| `agent-api` | `GET /health` answers **and** `db_exists` is true | the API is up and the database file it reads exists | `rag-api` healthy (default stack) |
| `frontend` | nginx serves `/` | the built page is being served | `agent-api` healthy in the demo; `agent-api` started in the default stack |

Both stacks use the same two checks for `agent-api` and `frontend`. The demo runs them every 5 seconds so that it
is ready quickly. The default stack runs them every 30 seconds, and the `rag-api` check every 5 seconds.

Who waits for health: the demo is started with `up --wait`, which returns when both containers are healthy.
`run_all.sh` and `run_all.ps1` start the default stack with `up -d` and then ask `agent-api` themselves. They print
`running.` only when `GET /health` answers with `db_exists: true`; when the database is missing they name the file
and exit with an error, and when the API does not answer within `FOMO_START_TIMEOUT` seconds (default 180) they
say so. In sample mode they also require that the database `agent-api` names is the sample's, so a stack that
answers from another file is not reported as the sample. `scripts/e2e_local.sh` polls the health endpoints itself.

### Deployment readiness

The application is packaged so that it can be deployed as containers, and scripts for Cloud Run exist. The table
separates what is in place from what is left for Milestone 5.

| What a deployment needs | In the repository | Status |
|---|---|---|
| One image per service, built from locked dependencies | the five Dockerfiles, `uv.lock` per Python service, `package-lock.json` | in place; the CI workflow builds every image |
| Settings from the environment, no credentials in images | the Compose files, `.env.example`, the `--set-env-vars` of the deploy scripts | in place; on Cloud Run the services use service accounts, with no key files |
| A health endpoint per service | `GET /health` on both APIs, used by the Compose health checks | in place, verified locally |
| Data without a mounted folder | at startup the agent downloads the newest published data version (`agent/fetch_data.py`) and the retrieval service its index archive (`rag/fetch_index.py`) | in place; not re-run for this document |
| Scripts that deploy and redeploy | `scripts/deploy_cloudrun.sh`, `scripts/deploy_rag.sh`; images are tagged with the git commit | in place, started by hand |
| A way to check a new revision before it gets traffic | `NO_TRAFFIC=1 scripts/deploy_rag.sh deploy` deploys a tagged candidate; `promote` moves the traffic | in place for the retrieval service only |
| Logs, metrics and alerts | one JSON entry per request; `config/monitoring/` applied by `scripts/setup_monitoring.sh` | in place as code |
| Continuous deployment | none: the CI workflow tests and builds, and does not deploy | Milestone 5 |
| Authentication and rate limiting | no authentication: both APIs are public. `POST /ask` has request limits since Milestone 5 (per client and for all clients per minute, and a daily cap; [`ratelimit.py`](../src/agent/agent/ratelimit.py)) | authentication and limits on the retrieval API: not built |
| Model access | Gemini on Vertex AI in the team's cloud project | restricted on 2026-11-21, restored on 2026-11-24; cause unknown ([Known limitations](#known-limitations)). The GKE deployment of Milestone 5 answers with `gemini-3.8-flash` since 2026-12-13 |

Cloud Run settings in the scripts:

| Service | Memory and CPU | Instances | Notes |
|---|---|---|---|
| `fomo-agent-api` | 4 GiB, 1 CPU | 0 to 1 | one instance because conversation memory lives in the process and to cap model cost; request timeout 300 seconds |
| `fomo-frontend` | 256 MiB | 0 to 2 | nginx with the built page; the API address is set at build time |
| `fomo-rag-api` | 4 GiB, 1 CPU | 0 to 2; `promote` keeps one warm | request timeout 60 seconds |
| `fomo-rag-index` (job) | 16 GiB, 8 CPU | a job, started by hand | task timeout 4 hours, no retries |

## 10. Automated testing and CI

The pytest and Vitest suites run offline and without credentials. GitHub, Hacker News, Gemini and Cloud Storage
are replaced by fakes, and the vector tests use a deterministic stand-in for the embedding model. The two
end-to-end checks need no credentials either; they need the network only to build the images and to install a
browser.

### Test levels

Unit and integration tests of one service live in the same folder and run in one command.

| Level | What it checks | Examples |
|---|---|---|
| Unit | one function or component | the SQL guard and result matching (`src/agent/tests/test_agent.py`), rank fusion (`test_hybrid.py`), the content filter, chunking (`src/rag/tests/test_chunker.py`), index scope, each React component (`src/frontend/src/test/components.test.jsx`) |
| Integration | several parts of one service together, or two services through their contract | the workflow with a scripted model and a real DuckDB file (`test_workflow.py`), the HTTP APIs through FastAPI's test client (`test_api.py` in `agent` and `rag`), the corpus pipeline against a fake GitHub and Hacker News, the agent's retrievers against the retrieval service (`src/rag/tests/test_agent_contract.py`), the page with a faked network (`App.test.jsx`), the start scripts against a stand-in `docker`: the demo (`test_demo.py`), and the default stack in sample and normal mode (`test_startup.py`) |
| System (end to end) | the running containers | the browser tests against the demo stack, and the retrieval check against the default stack |

### How to run the tests

All commands start from the repository root.

| What | Command |
|---|---|
| Python lint | `uvx ruff@0.17.5 check src` |
| Python tests with the coverage gate | `cd src/<service> && uv run --locked pytest -q tests --cov=<service> --cov-report=term --cov-fail-under=50` for `agent`, `rag` and `corpus`; for `training` add `--group pipeline` after `--locked`. CI adds `--cov-report=xml` for the report it uploads |
| Start scripts only (demo; sample and normal mode) | `cd src/agent && uv run --locked pytest -q tests/test_demo.py tests/test_startup.py` |
| Frontend lint, tests and build | `cd src/frontend && npm ci && npm run lint && npm test && npm run build` |
| Browser end to end | start the demo, then `cd src/frontend && npx playwright install chromium && npm run test:e2e` |
| Retrieval end to end | `bash scripts/e2e_local.sh --down` |
| Stack definition | `docker compose config --quiet`, `docker compose -f docker-compose.demo.yml config --quiet`, `docker compose build` |

What the two end-to-end checks cover:

- **Browser end to end**: six tests against the running demo. Five drive the page in Chromium: an answer with its
  table and SQL; clarify, then reply; a refusal; an answer from a README with its source; a new chat. One calls
  the API's `/health`.
- **Retrieval end to end**: the default stack with the fake LLM, a synthetic metrics database and a sample index
  (or the index already in `data/vector_db`). Five checks, run inside the `agent-api` container: `rag-api` is
  healthy and indexed; `agent-api` is pointed at it; `POST /ask` answers; its trace lists chunks retrieved from
  `rag-api`; the `frontend` container serves the page. The call from a browser to the API is not part of this
  check; the browser tests cover it on the demo stack.

Notes:

- **Node 22** is what CI uses. On Node 24 the Playwright version in the lockfile (1.49.1) did not start on the
  verification machine.
- **Shells.** The tests of the two start scripts are skipped for a shell that is not installed (Bash, PowerShell).
- **`scripts/e2e_local.sh` on Windows.** In Git Bash, run it as `MSYS_NO_PATHCONV=1 bash scripts/e2e_local.sh --down`.
  Without the variable Git Bash rewrites the container paths in the script and its first step fails. Linux, macOS
  and CI are not affected.
- **`scripts/e2e_local.sh` changes the default stack.** It replaces `data/fake.duckdb`, writes
  `data/logs/e2e_local.log`, builds a sample index in `data/vector_db` when there is none, and recreates the three
  serving containers with the fake settings. With `--down` it stops the default stack when it is done.

### Results and coverage

Milestone 4 asks for at least 50% line coverage for the API and backend. CI enforces 50% for each Python service
separately (`--cov-fail-under=50`), writes the coverage table to the job summary and uploads `coverage.xml`.
(Since Milestone 5 the gate is 70%, and the numbers for the current code are in [`testing.md`](testing.md).)

Measured on 2026-11-24 with the start-up fix and its tests in place, on Windows and again on Linux in a git clone
of the repository, with the commands CI runs. The clone matters: it gives every file the mode git records, which a
Windows checkout does not show. The `agent` and `training` rows were measured again on 2026-12-03, on Windows at
commit `a71f51c`, after later changes added tests to both suites. These are local runs; this document does not
report the result of any GitHub Actions run.

| Suite | Tests | Line coverage | Gate |
|---|---|---|---|
| `agent` (the API and backend) | 311 passed: 17 of them in `test_demo.py`, 27 in `test_startup.py` | 96% | 50% |
| `rag` | 74 passed | 96% | 50% |
| `corpus` | 57 passed | 95% | 50% |
| `training` | 57 passed | 93% | 50% |
| frontend, Vitest | 21 passed in 3 files | not measured | none |
| browser end to end, Playwright | 6 passed | not applicable | none |
| retrieval end to end | 5 checks passed | not applicable | none |

Line coverage says which lines ran, not which cases were checked. With 96% coverage, the agent suite still has
no test for several behaviours that matter; they are listed under [Known limitations](#known-limitations).

### Continuous integration

[`.github/workflows/test.yml`](../.github/workflows/test.yml) runs on every pull request and on every push to
`main` and the milestone branches. It has no deployment step and uses no secrets.

| Job | What it runs |
|---|---|
| `lint` | `uvx ruff@0.17.5 check src` |
| `test` (matrix: `corpus`, `rag`, `agent`, `training`) | the service's tests with coverage; fails under 50% (70% since Milestone 5); coverage summary and `coverage.xml` artifact |
| `compose` | copies `.env.example` to `.env`, validates the stack definition with and without profiles, builds every image |
| `frontend` | `npm ci`, ESLint, Vitest, production build, on Node 22 |
| `e2e` | starts `docker-compose.demo.yml`, installs Chromium, runs the Playwright tests (one retry in CI); uploads the report on failure |
| `e2e-retrieval` | `bash scripts/e2e_local.sh --down` |

The six jobs do not depend on each other and run in parallel, so a failure in one component's job does not hide
the result of another. All of them run on every change, whichever files it touched: there are no path filters.
A filter by folder would not be safe as the suites are written today, because they read files outside their own
folder. The agent suite reads the two Compose files, the start scripts, the workflow file, the monitoring
configuration and one frontend component; the rag suite imports the agent's retrievers; the training suite
depends on the agent and the benchmark. A filter that follows these dependencies is listed under
[Future work](#future-work).

## 11. Design decisions, limitations and future work

### Why the demo uses a fake LLM

The demo has to start on any machine with one command and no accounts, and CI has to run browser tests on every
change without credentials or cost. A real model fits neither. The fake LLM
([`src/agent/agent/fake_llm.py`](../src/agent/agent/fake_llm.py)) is a few keyword rules that produce an answer
from SQL, an answer from a retrieved document, a clarifying question or a refusal. The page, the API, the SQL
guard, the database and conversation memory are therefore exercised by real requests and give the same result
every time. Its limits are stated where they show: every answer starts with `[fake LLM]`, every metrics question
runs the same query, and it never produces a partial answer. The demo's data is synthetic, and the demo's Compose
file fixes its dates, so results do not change from day to day.

### Why DuckDB

The questions are analytical: sums, rankings and comparisons over daily rows per repository. DuckDB runs such
queries in the agent's own process from one file, so the stack has no database server to start, secure and keep
alive. The file is opened read-only with external file and network access switched off, which is the second layer
of protection behind the SQL guard. The corpus replaces the file by renaming a finished export, and the agent
opens it per request, so a new export never interrupts a running request. On Cloud Run the same file is downloaded
at startup. The cost is that data is as fresh as the last export (on Cloud Run: as the version downloaded when the
instance started), and that only one process can write, which suits a pipeline with a single writer.

### Why retrieval is a separate service

- **Different weight.** The retrieval image carries Chroma, an ONNX runtime and the embedding model (about
  1.1 GB as built locally on 2026-11-24), and on Cloud Run the unpacked index lives in memory. The agent image is
  about 0.4 GB. Keeping them apart keeps the agent small and lets each be sized on its own.
- **Different life cycle.** The index is rebuilt by a job and published as a dated archive. The service can be
  redeployed with a new or an older index without touching the agent.
- **Failure stays contained at request time.** If the service is down or slow, the agent answers without
  retrieved text. (At startup the default stack does wait for `rag-api` to be healthy.)
- **A contract that can be tested.** `POST /retrieve` is checked by tests on both sides.

The agent can also load the store in its own process (`FOMO_RETRIEVER=rag`), for use outside the Compose stack.

### Why hybrid retrieval

Measured on 2026-11-21 on the 131 benchmark questions that name their evidence documents, with the index of that
day ([`retrieval_ms4.md`](../benchmark/evaluation/retrieval_ms4.md)):

| Retriever | Hit@5 | MRR |
|---|---|---|
| keyword search over the documents | 0.176 | 0.139 |
| vector search through the retrieval service | 0.649 | 0.541 |
| hybrid (the two rankings merged per document, keyword to vector weight 1:10, one chunk per document) | 0.672 | 0.549 |

Vector search is much better than keyword search at finding the right document. The hybrid adds a little
accuracy, and two properties vector search alone lacks: the keyword side reaches the release notes that are left
out of the cloud index, and it keeps retrieval working when the service fails or is starting up. These numbers
predate a later change to the vector side, from the work on over-refusal (a question that names a tracked
repository is also searched within that repository, and the release of a version it names is ranked first),
which raised vector search alone to Hit@5 0.756 on the same questions
([`over_refusal_worklog.md`](../benchmark/evaluation/over_refusal_worklog.md)); the hybrid as it runs now was not
measured again.

Hybrid retrieval is the configuration of Cloud Run and of the GKE deployment (weights unset, so 1:10); the
default local stack uses `http`, vector search only
([Three run modes](#three-run-modes)). `hybrid` can be selected locally with `FOMO_RETRIEVER=hybrid` when
`docs.jsonl` exists, because the keyword side is built at startup and the agent does not start without it. It is
covered by unit tests (`src/agent/tests/test_hybrid.py`) but was not run in Docker for this document.

### How failures are handled

| What fails | What happens | Verified |
|---|---|---|
| the retrieval service is down | the question is still answered; `trace.retrieval_error` holds the reason. The failed lookup added about 4 seconds in the test; the client's socket timeout is 10 seconds | in Docker, 2026-11-24 |
| the index is empty | `rag-api` is healthy and reports `status: "empty"`; the agent answers without retrieved text | in Docker, 2026-11-24 |
| one side of hybrid retrieval fails during a request | the other side's results are used and `trace.retrieval_error` records the failure; both failing counts as a retrieval failure | unit tests |
| a model call fails with 429, 500, 502 or 503 | two more tries, 1 and 2 seconds apart, while the question's 75-second budget leaves room for the wait and at least 5 more seconds | unit tests for 503 and 429, and for the budget on a simulated clock (`test_time_budget.py`) |
| a model call is still running at its deadline: 45 seconds, or what is left of the question's 75 seconds (Vertex answers 504 DEADLINE_EXCEEDED, or the client times out) | no retry (until 2026-12-14 a 504 was tried twice more, up to 138 seconds for one call). No model call of a question is sent after its 75 seconds, so the service stops calling the model, not only the page waiting. A failed plan call ends as `behavior: "error"`; a failed answer call leaves the written-out rows (`trace.answer_error`) | unit tests on a simulated clock (`test_time_budget.py`) |
| a model call fails with another error, such as 400 or 403 | no retry; a failed plan call ends as `behavior: "error"` | unit tests (a 400 is not retried; a call that raises ends as an error) |
| the plan call returns no valid JSON, or an unknown behaviour | `behavior: "error"` with the reason | unit tests |
| the SQL fails or is rejected by the guard | the model gets the error and one more try; a second failure is `behavior: "error"` | unit tests |
| the plan chooses to answer but gives neither SQL nor a cited chunk, or the retry returns no SQL | `behavior: "error"` with the reason | not tested |
| the answer call fails | a fallback text with the first rows of the result becomes the answer; `trace.answer_error` holds the reason | unit tests, for an answer from SQL |
| the database file is missing | `POST /ask` returns `behavior: "error"`; `/health` reports `db_exists: false`, so the container's health check fails. In the demo the frontend then does not start | unit tests, `test_demo.py`; in Docker, 2026-11-24 |
| the default stack is started and the agent's database is missing (sample or normal mode) | the start script names the file, says which run exports it, and exits with code 1 | `test_startup.py`; in Docker, 2026-11-24 |
| sample mode is started and `agent-api` reads another database (for example because a Compose override fixes it) | the start script names both files and exits with code 1 | `test_startup.py` |
| the default stack is started and `agent-api` does not answer | the start script says so after `FOMO_START_TIMEOUT` seconds and exits with code 1 | `test_startup.py` |
| Docker is not running when the demo is started | the start script stops with a message and exit code 1 | `test_demo.py` |
| the demo is up but the API does not report its database | the start script prints no addresses and exits non-zero | `test_demo.py` |
| `docker compose up --wait` fails or times out in the demo | the start script prints where to find the logs and exits with code 1 | not tested: the stand-in `docker` of the tests always succeeds |

### Demand feedback loop (Milestone 5: designed, partly built)

**Figure 10. Demand feedback loop.** Solid arrows exist in the code; dashed arrows are planned.

```mermaid
flowchart LR
    classDef runtime fill:#dbeafe,stroke:#2563eb,color:#111827
    classDef offline fill:#e5e7eb,stroke:#6b7280,color:#111827
    classDef store fill:#fde68a,stroke:#d97706,color:#111827

    WF["agent workflow"]:::runtime
    LOG[("ask log<br/>one JSON line per question<br/>Cloud Logging")]:::store
    DEM["demand report<br/>training.demand"]:::offline
    CFG[("config/areas.yaml")]:::store
    CORPUS["corpus pipeline<br/>next daily run"]:::offline
    QB[("benchmark questions")]:::store
    TRIG["retrain check<br/>fingerprint"]:::offline

    WF -- "behavior, keywords,<br/>repos, areas, cited posts" --> LOG
    FB["page: Was this answer helpful?<br/>POST /feedback"]:::runtime -- "helpful, comment" --> LOG
    DEM -- "page for users:<br/>trends.html" --> PAGE["foot of the main page"]:::runtime
    LOG -. "export: planned,<br/>needs a log sink" .-> DEM
    DEM -. "areas to add or widen,<br/>a person decides" .-> CFG
    CFG --> CORPUS
    DEM -. "refused and partial questions,<br/>a person reviews" .-> QB
    QB --> TRIG
```

**Purpose.** The loop turns how the app is used into input for the next version: which areas users ask
about most, where the app often refuses or gives only a partial answer, and which answers users say did not
help. Frequent refusals in an area usually
mean the corpus does not track the projects users want, so the loop points at data gaps as well as at demand.

**Why it goes through the offline half.** The runtime never feeds back into the data directly. No question calls
GitHub, and `docs.jsonl` keeps a single writer, the corpus pipeline, with versions that do not change once
published. Both properties keep answers fast and reproducible and keep the evaluation fingerprint meaningful. So
the log is read by an offline report, and changes reach the data only through the next corpus run.

**Privacy: off by default.** Demand logging is opt-in per deployment: unless `FOMO_DEMAND_LOG=1` is set on
agent-api, the `/ask` log line is what it was before (the question's length, never its text) and `POST /feedback`
answers `{"ok": true, "recorded": false}` and records nothing; the page then says that feedback is not recorded.
`GET /health` reports the setting as `demand_log`. No manifest in `k8s/` sets it, so the cluster runs with it off
until the team decides otherwise.

With it on, `request_fields` in [`api.py`](../src/agent/agent/api.py) adds the fields of
[`demand_fields.py`](../src/agent/agent/demand_fields.py), still without the question:

- up to eight keywords (lower-cased, singular, without stop words, numbers, e-mail or web addresses; a few
  two-word terms such as `world-model` kept together); none at all when the content filter flags the question;
- repos written as `owner/name` (none the content filter blocks), the areas the generated SQL filtered on, and
  the titles and links of the Hacker News posts the answer cited (public data);
- for `POST /feedback`: the session id, helpful or not, and a comment of at most 500 characters with e-mail and
  web addresses replaced by `[address]`; a comment the content filter flags is replaced by its notice.

Keywords and comments are still words a user typed. They stay in Cloud Logging under the project's log
retention (30 days in the default bucket) and are read only by the offline report; the comment box asks people
to leave out personal details. Nothing is sent anywhere else, and no model is called: plain string rules.

What reaches the report and the page is filtered again when it is read (`normalise` in `training/demand.py`),
whatever wrote the log: no flagged keyword, post title or comment, no blocked repo, repos and areas only in
their usual form, links only plain `http(s)` addresses. The page embeds its data as JSON with `<`, `>`, `&` and
the line separators escaped, so no value can end the script, and builds a link only from an `http(s)` address
or a repo name of the form `owner/name`. Feedback is never shown on the page, only in the developers' report.

**A person reviews both outputs.** The report suggests areas to add or widen and questions that could become
benchmark items, but it changes neither `config/areas.yaml` nor the question bank. A few users, or a burst of
automated requests, could otherwise steer what the corpus tracks and what the model is tested on. A small area
with one refusal in two questions also says little, so the report ranks only areas with enough questions.

**Built and planned.**

| Part | State |
|---|---|
| one JSON log line per `/ask` (`FOMO_LOG_FORMAT=json` in `k8s/base/agent-api.env`), read by Cloud Logging | built |
| `keywords`, `repos`, `areas` and cited `posts` in that line (`demand_fields.py`) | built in this change, tested with the fake model |
| `POST /feedback` (helpful or not, a comment of at most 500 characters with addresses replaced and flagged text withheld; 20 a minute per client; no model call; records only with `FOMO_DEMAND_LOG=1`), its route in the cluster's nginx, and the row under each answer | built in this change; unit tests, an integration test from the API through the log to the report and the page (`test_demand_integration.py`), and browser tests against the demo stack (`e2e/app.spec.js`) |
| feedback in the developers' report: each rating joined to the last question of its session, "not helpful" rates per area and keyword, the latest comments | built in this change, tested on made-up logs only |
| report for developers: `python -m training.demand report LOG.jsonl [--since 7d]`, counts for the whole log or the last N days, refusals and partial answers, the terms rising against the period before, possible data gaps | built in this change, tested on made-up logs only |
| page for users, "Question trends" (`--html`, with `--db` for the repo lists): a keyword or area cloud for the past 24 hours, 3 or 7 days, word size proportional to the number of questions; a 30-day timeline where hovering a point shows the cloud at that time and clicking a word shows its trend in the same window; the most-starred tracked repos for the chosen keyword (from the metrics snapshot, opened read-only) or, for an area, the pipeline's own hot list (`--hot hot.json`, ranked by stars gained in 30 days); the most cited posts and what is rising. It holds only the derived fields, no behavior or session. One static file, no network. The main page links to it (`src/frontend/public/trends.html`, served by the frontend's nginx at `/trends.html`) | built in this change; now holds made-up questions, and says so on the page |
| projection of question counts on the page (`report --html --projection`, `training/forecast.py`): an optional switch in the Following panel, the chosen window's total carried 1, 3 or 7 days ahead by simple exponential smoothing, compared with a naive baseline in a rolling-origin backtest | built after the showcase (2026-12-14), in response to the professor's feedback there; tested on simulated questions only, real-world accuracy unvalidated ([below](#projection-of-question-counts-prototype-added-after-the-showcase)) |
| retrain check that notices a changed question bank (`python -m training.retrain check`) | built in the ML-workflow pull request |
| a log sink that exports the log to a bucket or BigQuery | planned; creates a cloud resource, so it needs authorisation |
| a review step for each output | planned; done by hand for now |

The loop has not run on real traffic. The cluster answers with the real model since 2026-12-13, but demand logging
is off there (no manifest sets `FOMO_DEMAND_LOG`), so nothing about visitors' questions is recorded and there is no
real log to report on; `python -m training.demand sample` writes a made-up log, marked `"sample": true`,
whose post titles say they are samples, and the page then says so in a notice under its title, labelled "Demo
data": "Simulated questions and cited posts are for demonstration, not real visitor activity. Repository metrics
are real, as of 2026-12-13."; the folded list of posts is titled "Sample cited posts (simulated)". The page is a snapshot: it changes only when someone exports the log, runs the report again and the frontend is deployed. A page that updates itself would need the agent to read the log, which is a later step.

#### Projection of question counts (prototype, added after the showcase)

**Why.** At the live showcase on 2026-12-14 the professor suggested extending the question-trends chart with
projections. This forecasting prototype was built afterwards, in response; it was not part of the showcase
demonstration. The Following panel of the trends page now has a **Projection** switch, off by default; with it off
the page is what it was. It runs on simulated questions: under the projection the page says "Illustrative forecast
based on simulated question activity. Not a prediction of actual user demand.", and the "Demo data" notice under
the title stays. The repository metrics on the page are real, but they are not inputs to the projection. The
projection is plain statistics computed when the page is written: zero LLM calls.

**What it predicts.** For the keyword or area the panel follows: the chart's own quantity, the number of questions
in the chosen window (24 hours, 3 or 7 days), carried 1, 3 or 7 days past the **forecast origin**, the time of the
last question in the log (2026-12-13 17:11 UTC on the committed page). It does not predict new topics, visitor
numbers or repository stars.

**From events, not from the chart's points.** The page embeds one row per question with its time to the second
(`page_data`), so the complete raw counts are available. The chart's points are rolling totals every 6 hours, so
neighbouring points share most of their questions; they are never used as observations. `training/forecast.py`
counts questions in 24-hour periods that end at the origin (Unix seconds, so no time zones or daylight saving). A
period counts only if the log covered all of it: the log's first, partial period is left out (29 whole periods on
the committed page, 2026-11-14 17:11 to 2026-12-13 17:11 UTC), and a gap in the log (a time range the caller names)
makes a period unknown for every term, never zero. Within an observed period a term nobody asked about counts 0. The
projected windows are rebuilt the way the chart counts: the window ending d days after the origin holds the last
observed periods plus the projected ones, so the chart's last point and the "Latest observed" number are one count.

**Missing is not zero.** Which periods are observed comes from when the log was written, never from where
questions happen to fall. The covered stretch runs from the first question (or the page's own cut, when the log
goes back further) to the origin; the first question cannot precede the start of the log, so the stretch never
claims more than the log covers. For the simulated log this was checked against the simulator's own window, not
against the events: `training.demand.sample` writes 14 to 24 questions on every day of [2026-11-13 18:00,
2026-12-13 18:00) UTC. All 29 periods lie inside that window, the left-out partial period begins 49 minutes before
it, counting from the simulator's start gives the same series, and every period holds 13 to 25 questions. So a
term's empty period is a genuine zero: 1,407 area cells are zero and none is missing. A test checks all of this
(`test_the_observed_stretch_lies_inside_the_simulators_own_window`). A real log would need its outages, or the times
logging was off, named as gaps; an absence of questions is never read as a missing period.

**62 areas, not 63.** The backtest sees 62 areas, while `config/areas.yaml` and the page's area lists have 63. The
simulator can draw every area, but `gpu-kernels`, one of the lowest-weighted, got no question in the 30 simulated
days (seed 0). It therefore has no series and no projection, and it never appears in the page's ranked lists, which
are built from the questions, so it cannot be followed (the panel would report 0 questions for it). Every area named
in the log is a taxonomy area, so none is lost to a mismatched name (tested).

**Methods and the choice.** Candidates, simplest first: naive (repeat the last 24 hours, the baseline), seasonal
naive (the same day a week before), the mean of the last 7 observed days, simple exponential smoothing (SES), and
Holt's linear trend with a damped trend (phi 0.9). Smoothing constants are fitted per term on the history before the
origin (least squares of the one-step errors over a fixed grid). Rolling-origin backtest: at every origin with at
least 14 observed days before it, each method sees only those days and forecasts the total of the next 1, 3 and 7
days, which is compared with what followed; whether a term qualifies at an origin is decided from its history only,
and targets that were not observed are skipped. One method serves all terms. On the simulated log (MAE and RMSE of
the total over the next 1 / 3 / 7 days, in questions; score: MAE relative to naive, averaged over the three):

| Method | MAE 1 / 3 / 7 days | RMSE 1 / 3 / 7 days | Score |
|---|---|---|---|
| naive (baseline) | 0.880 / 2.578 / 6.302 | 1.288 / 3.447 / 8.206 | 1.000 |
| seasonal naive | 1.000 / 1.980 / 3.125 | 1.407 / 2.625 / 4.003 | 0.800 |
| mean of the last 7 days | 0.789 / 1.669 / 3.125 | 1.004 / 2.187 / 4.003 | 0.680 |
| **simple exponential smoothing (selected)** | **0.773 / 1.514 / 2.680** | **0.984 / 2.045 / 3.685** | **0.630** |
| Holt, damped trend | 0.777 / 1.536 / 2.831 | 0.998 / 2.165 / 4.390 | 0.643 |
| mean of all observed days (reference: lowest error, not a candidate) | 0.748 / 1.421 / 2.360 | 0.949 / 1.866 / 3.023 | 0.592 |

43 keywords and 12 areas qualified at some origin: 616, 507 and 311 cases at 1, 3 and 7 days, from overlapping folds,
so not independent. Against the naive baseline, SES reduced the MAE of the next-7-days total from 6.302 to 2.680
questions.

**The selection was a product decision, not an empirical result.** The long-run mean of all observed days had a
lower error than SES at all three horizons, in MAE and in RMSE, because the simulator draws most topics at a constant
rate. SES was selected because a projection of interest has to respond to recent change, and the long-run mean
cannot: it weighs a day four weeks old like yesterday. On the committed page SES follows the one topic the simulator
makes jump, `world-models`, while the mean would project it back down. The rule that makes the mean a reference
rather than a candidate was introduced after the first backtest had shown the mean ahead. Among the remaining
candidates SES has the lowest score; Holt is 2 % behind and more complex. No weekly pattern shows: seasonal naive
loses at one day, and the simulator has none. For areas alone, SES is no better than naive at one day (MAE 0.872
against 0.870). The choice of method and the check of the intervals below used the same simulated log; there is no
held-out data, so neither is an independent validation, and real-world accuracy is not known. The full output is in
[`ms5_evidence/projection_backtest.txt`](ms5_evidence/projection_backtest.txt).

**Uncertainty.** The band is a nominal 80 % interval: the equal-tailed interval of a Poisson count whose mean is the
projected part of the window. The days a window still holds from before the origin are observed, so they are added
as known counts and carry no uncertainty. The interval ignores the error of the fitted level and assumes no bursts,
so its real coverage can be lower than 80 %, and the backtest checks it on exactly the targets the page shows: each
window (24 hours, 3 or 7 days) ending 1 to 7 days after the origin, projected part only. A kind of term gets the band
only if every one of those 21 targets held at least 75 % of the observed counts, over at least 30 cases each.
Coverage of the selected method, from day 1 to day 7:

| Window | keywords | areas |
|---|---|---|
| 24 hours | 0.940 to 0.971 | 0.906 to 0.931 |
| 3 days | 0.849 to 0.946 | 0.816 to 0.906 |
| 7 days | 0.795 to 0.946 | 0.694 to 0.906: below 0.75 from day 4 |

So keywords get the band, and areas get the projected line and number only: no band and no label in any window,
one rule per kind. A single term has too few cases (at most 15 origins) to check its own band, so a keyword whose
questions come in bursts may get a band that is too narrow.

**Rising, falling, stable.** Each label describes the projected change in the chosen window's total relative to the
latest observed total of that window. It does not mean the method has found a persistent upward or downward trend.
Shown only where there is a band. Rising: the latest observed total lies below the projected interval at the chosen
horizon, so the projection is higher. Falling: it lies above it. Stable: inside it. SES projects a flat level, so the
projected total moves only because observed days leave the window and projected ones take their place: "rising" says
the last window held fewer questions than the term's smoothed level implies. For example, `security` had 6 questions
in the last 7 days, and 11.4 are projected for the next 7 (interval 7 to 16).

**Minimum history and fallback.** A term is projected only with at least 14 observed days and 10 questions in them:
47 of 286 keywords and 14 of 62 areas on the committed page. For any other term the panel says so and shows how
many questions it has. A log too short for the backtest (fewer than 30 cases at a horizon) gets no projection at
all, and the page says why.

**What was built.**
- `training/forecast.py`: counting, methods, backtest, intervals and the page's numbers. `python -m training.forecast
  backtest LOG.jsonl` prints the comparison.
- `report --html --projection`: adds a `projection` entry to the page's data. Every other entry is unchanged
  (compared with the page before).
- In the page's template: the switch, the horizon buttons, the boundary at the origin, the dashed line, the band,
  the legend, the two numbers, the label, the notice and the method text.

Everything is computed when the page is written; the browser only draws it. There is no new request to any server,
no model call and no new data collected, and `FOMO_DEMAND_LOG` and the feedback settings are unchanged.

Tests:
- 70 in `src/training/tests/test_forecast.py`: counting, missing periods against the simulator's own window, the
  area nobody asked about, no look-ahead, non-negative forecasts, intervals checked on the page's own targets, the
  choice, reproducibility, the committed page against its own rows, and no model or network.
- 14 browser tests in `src/frontend/e2e/projection.spec.js`: off by default, observed against projected, hover and
  time travel, keywords and areas, keyboard, both themes from 320 to 1440 px, and the frame on the main page; the
  method text says the long-run mean had the lower error and that the selection was a product decision.

**Proposed, not built.**
- *Guiding data collection.* With real questions, a term projected to rise whose answers are often refused or
  partial (the developers' report already lists those) would be a candidate for widening `config/areas.yaml` or the
  corpus, decided by a person as for the rest of the loop.
- *Real demand.* This needs the team to switch on `FOMO_DEMAND_LOG` after a privacy review, and a log sink. The same
  command then runs on the export, and the backtest measures real accuracy. Real traffic is bursty, so the Poisson
  band would likely fail its check and stay off until a negative binomial interval is added. A weekly pattern could
  be tested after about eight weeks of log.
- *Repository growth.* This is a separate question from question counts, and it cannot be answered from the current
  data. In release `v3-20261213-d8896748`, daily star changes were measured on five days only (2026-10-24 to 10-28).
  Star snapshots exist on 10 days: 9 between 2026-10-16 and 10-28 (none on 10-17 to 10-19 or 10-22) and 2026-12-13,
  after a 46-day gap. Every other day's star change is NULL by design (`data_breaks`), and GH Archive's watch events
  are degraded since 2025-05-23. A star forecast first needs daily snapshots that run for weeks.

### Known limitations

**Gemini access (restored on 2026-11-24; cause unknown; live inference not re-verified).** Google has restricted
Gemini access for the team's cloud project twice:

- **2026-11-06.** Restricted, and lifted by 2026-11-12, when the second pipeline run used the project again. A
  content filter ([`content_filter.py`](../src/agent/agent/content_filter.py)) was added after it to keep sensitive
  scraped text out of prompts.
- **2026-11-21.** Restricted again about ten minutes after that day's retrieval evaluation run: every call returned
  `403 PERMISSION_DENIED` ([note of that day](../benchmark/evaluation/retrieval_ms4.md#end-to-end-85-test-questions)).
  **Access was restored on 2026-11-24.** Google has not confirmed what triggered this restriction, so its cause is
  unknown and it may happen again.

What follows from that today:

- Live inference has not been re-verified since the restoration. No Gemini call was made for this document, and
  the deployed app was not probed. (Written for Milestone 4. The Milestone 5 deployment on GKE has answered with
  `gemini-3.8-flash` on Vertex AI since 2026-12-13.)
- The demo and every automated test use the fake LLM. They pass whether or not Gemini is reachable, so they are no
  evidence of live access. The retrieval service, the index and the retrieval evaluation do not call Gemini either.
- During a restriction, a deployment that uses the project cannot answer: each question reaches the plan step, the
  call fails, and the response is `behavior: "error"`. Health checks stay green, because they do not call the
  model.

**Local startup** ([details](#default-local-stack)).
- `run_all.sh` chooses the fake LLM from two variables, not from a working login: with `GCP_PROJECT` set and no
  usable credentials the stack starts healthy and every question fails. The readiness check looks at the database,
  not at the model.
- Sample mode keeps its documents and its metrics database apart, but not its vector index: a sample run adds its
  documents to the same `data/vector_db` a full run uses. The snapshot step copies `data/fomo.duckdb`, so a
  snapshot taken by a sample run does not hold the sample's database.
- The sample run and the full run were not executed end to end for this document (they need the GitHub API). The
  fix that makes the agent read the sample database is covered by tests with a stand-in `docker` and by real
  `--serve` and `-Serve` starts, not by a real sample collection.
- The data steps of `scripts/run_all.ps1` have not been run for real. Until this fix the script's helper passed no
  arguments to `docker compose` (in Windows PowerShell 5.1 and in PowerShell 7.4), so the PowerShell pipeline
  started nothing and still printed `running.` The corrected calls are covered by tests with a stand-in `docker`
  and by real `-Serve` starts.

**Deployment.**
- Deployment to Cloud Run is done by hand with scripts. There is no continuous deployment; it is planned for
  Milestone 5.
- The cloud services were not re-deployed or probed for this document. Their state is as the README reports it.
- Neither API has authentication. The deployed services are public. Only `POST /ask` has request limits
  (Milestone 5); they are counted in each agent process, so with several replicas the limits for all clients
  are multiplied by the number of replicas, and a restart resets them. The retrieval API has no limits.
- Conversation memory lives in the agent process. It is lost on restart and, on Cloud Run, whenever the idle
  instance is stopped. It is one of the two reasons the deployed agent is limited to one instance; the other is
  to cap model cost.
- The cloud index is rebuilt only when someone starts the index job, so it can be older than the published data.

**User interface.**
- The domain list on the left is fixed in the code: two entries whose names and repository counts match neither
  the 63 areas of the real data nor the demo database. Choosing a domain does not change the question or the
  answer.
- The sentence under a refusal ("We only track the repos listed on the left, using GitHub, Hacker News and PyPI
  data.") is fixed text, and PyPI data is not collected.
- The answer is shown as plain text, so Markdown from the model appears as raw characters
  (visible in [`app_hybrid_answer.png`](ms4_evidence/app_hybrid_answer.png)).
- Pressing Enter in the question box while a request is pending sends the question again; only the button is
  disabled.
- The "Cannot reach the agent API" message always names `http://localhost:8000`, and it is also what an HTTP
  error such as `422` shows.
- **New chat** clears the page even when the request to forget the conversation fails.
- The planned parts of the mock-ups are not built ([section 2](#what-is-not-built)).

**Backend.**
- The SQL guard matches keywords in the whole statement, so a harmless query with a word such as `update` or
  `set` inside a string literal, or a `;` inside a string, is rejected. The model then gets the guard's message
  and one more try; if the second query is rejected too, the request ends as an error. It fails closed, but it is
  a false positive.
- `rag-api` counts as healthy with an empty index. The sign of an empty index is `status: "empty"` in its
  `/health` and `retrieved: 0` in the agent's log entries.
- PyPI downloads, forks, pushes and merged pull requests are not collected. The prompt tells the model which
  tables and columns are empty and to refuse questions that need them; no code enforces that.

**Testing and CI.**
- The demo and the tests show that the parts are connected. They say nothing about answer quality.
- Behaviours without a test: the SQL guard's keyword check (no test reaches that branch, although every other
  rejection is tested); building the `http` retriever from the environment, which is the default local setting
  and is exercised only by the Docker end-to-end run; the demo's start scripts when `docker compose up --wait`
  itself fails or times out; and the two error exits of the workflow listed in the table above.
- No test reads the corpus's real output with the agent's or the retrieval service's reader: the `docs.jsonl`
  contract is tested on each side separately.
- The partial answer is never produced by the fake LLM, so no end-to-end test shows it.
- Frontend coverage is not measured.
- Every CI job runs on every change, including documentation-only changes.
- `scripts/e2e_local.sh` needs `MSYS_NO_PATHCONV=1` in Git Bash on Windows, and it changes the default stack and
  writes into `data/`.

### Future work

Candidates for Milestone 5, to be confirmed by the team against the course requirements:

1. Re-verify live inference now that Gemini access is restored, and lower the exposure to another restriction.
   (Milestone 5: the GKE deployment answers with Gemini since 2026-12-13.)
   The agent also supports the Gemini API with a key (`FOMO_LLM=gemini`); that is the same vendor through a
   different account, and the deploy script would need a change to use it. A model from another vendor is not
   supported.
2. Continuous deployment: a workflow, separate from the test workflow, that deploys after a merge.
3. Path-aware CI, so a change to one component runs only the jobs that depend on it.
4. Close the highest-priority test gaps: the SQL guard's keyword check, the retriever configuration from the
   environment, and the start scripts when the stack does not come up.
5. Make the start script check the Google login, not only the variables, and give sample mode a vector index of
   its own.
6. Frontend: connect the domain list to the data, render Markdown in answers, block a second submit while one is
   pending, and build the planned parts that matter most (progress, history).
7. Keep the cloud index current automatically: start the index job when a new data version is published. (Locally,
   `run_all.sh` already rebuilds the index after the corpus stages.)
8. Conversation memory outside the process, so the agent can run on more than one instance.
