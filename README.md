# AI Operating Layer — clean build

A consolidated copy of the project, with its test suites and the 2026-10-14 security audit
(`SECURITY_AUDIT.md`). No build artifacts,
dependencies, virtualenvs, database files, or version-control metadata.

## About AIOL

**AIOL (AI Operating Layer)** is being built as a knowledge-to-discovery-to-commerce platform. It
helps people and organizations turn dispersed information into a growing body of knowledge grounded
in traceable sources and usable by people, search engines, AI systems and agents. For businesses, AIOL
also aims to make products and offers easier to understand and discover, then connect that discovery
to the merchant's own website.

AIOL is not intended to replace general-purpose AI assistants or search engines. It provides a
managed knowledge layer behind them: a place to collect and improve topic-specific knowledge,
inspect the evidence behind it, and decide how people and AI systems may use or share it.

### Adaptive multi-AI intelligence and future development

AIOL's founder-approved operating layer recognizes that model capabilities, prices and availability evolve, and that no single model is optimal for every task. A global, versioned model catalog will combine official documentation, independent evaluations and scientific evidence. Administrators will be able to configure evaluation sources and initiate a one-click research refresh, review evidence and approve updates. Users will describe their task in natural language to compare suitable models by capability, cost, speed, reliability, privacy and availability.

With user-authorized automatic routing, AIOL will select an economical suitable model, validate outcomes and escalate reasoning effort, model or provider when justified by actual failure or user dissatisfaction. It will distinguish infrastructure failures from model failures, preserve checkpoints, enforce budgets and divide work among specialized models and real retrieval tools. Shared administrator connections and private user connections will support multiple authorized providers and gateways, including GapGPT-compatible routes. A unified wallet is intended to simplify lawful rial payments and USD-denominated usage billing, with transparent tariffs, actual usage accounting and configurable fees and taxes. Private, shared and public knowledge remain governed by ownership and access permissions.

Future development specifications cover general task execution, coding, data analysis, image and video generation and editing, music, audio and speech, documents, presentations, spreadsheets, embeddings and multimodal retrieval, as well as an authorized external AIOL API. These are approved product specifications, not optional proposals. Adaptive model selection, provider integration, evaluation research, knowledge sharing and unified billing are mandatory current development scope as of 2026-12-18; general-purpose media execution remains an approved future development scope. Implementation and test status are tracked separately and must not be inferred from specification approval. Exhaustive source discovery and evidence-backed comprehensive knowledge generation remain the immediate priority; general media execution is deferred. Claims of market uniqueness or lower fees require independent evidence.

See the [Persian founder vision and future development specifications](docs/master-spec/AIOL_FOUNDER_EXPLANATION_FA.md) for the detailed FUT-01–FUT-12 requirements and acceptance criteria.

### The problem AIOL addresses

Knowledge about one topic can be scattered across millions of sources worldwide. A subject such as
saffron may span cultivation, harvesting, chemistry and individual health claims, with each source
covering only a small part. Professional reference material can be just as demanding: a physician
may need to consult thousands of pages of prescribing guidance. Sources may be open, licensed,
private or paid, and may appear as web pages, scientific papers, books, PDFs, scans, spreadsheets,
images, audio or video. New material continues to appear after any initial collection.

A general-purpose AI can only use the information it can reach and fit into a particular task. Its
answer may depend on retrieval coverage, source access, context and token limits, the model's
specialty and version, provider availability in a user's region, and cost. A single answer cannot
show that all relevant sources were found or that conflicting evidence was reconciled. A one-time
library can also become stale as new sources appear.

### What AIOL is designed to do

- **Let users define the subject and research scope.** A user chooses a topic, questions, keywords,
  long-tail queries and source boundaries. They can provide URLs, files, keyword spreadsheets and
  other materials, and decide whether an unanswered question may trigger a broader online search.
- **Discover and select sources at scale.** AIOL aims to search configured web and scholarly
  discovery services and user-provided collections. Results should show counts, relevance or
  similarity, and whether a source is new, already used, duplicated or updated. Users can choose a
  subset or all suitable results for processing. Restricted or paid sources are included only when
  access is authorized and supplied by the user.
- **Ingest varied formats and preserve provenance.** The system is designed to process web pages,
  articles, books, documents, PDFs, scans, images, audio and video rather than assuming every source
  is a PDF. It should retain the source and the precise location supporting a claim—such as a URL,
  page, section, table or media timestamp—and record accessibility and review status. English,
  Persian and Arabic material can contribute to one topic while language differences and uncertainty
  remain visible.
- **Build structured knowledge, not just a long summary.** AIOL aims to organize entities, claims,
  relationships and evidence into a navigable knowledge graph. The intended graph workflow includes
  identifying aliases and likely duplicates, proposing merges for review, connecting claims to
  multiple sources, and surfacing conflicts, weak evidence and unanswered questions. Semantically
  equivalent material should be synthesized into a clearer account without erasing source links or
  meaningful differences. Where appropriate, research workflows may support narrative, systematic
  or umbrella reviews, PRISMA-style reporting, and meta-analysis when the data justify it.
- **Update knowledge and preserve its history.** Later searches can revisit the original topic and
  its related queries, find new or changed sources, and process additions into a new version. The
  intended workflow includes dated activity logs, source and model usage, token or cost records,
  processing status, version comparison and point-in-time restore. It should report coverage,
  inaccessible material and remaining gaps instead of claiming that it has reviewed every source
  worldwide.
- **Give evidence-based answers and close research gaps.** Answers should come from the selected
  knowledge bank and show their supporting evidence. If that evidence is insufficient, AIOL should
  say so rather than invent an unrelated answer. It can record the question as a reviewable gap for
  the owner, support focused follow-up research in user-approved sources, and make the improved
  answer available when the user returns after the knowledge is updated.
- **Coordinate multiple AI models while keeping knowledge under user control.** The platform is
  designed to route work among different providers and models according to specialty, speed,
  availability and cost, with manual or automatic selection and fallback when a provider reaches
  its limits. Depending on account settings, routing may use centrally managed provider access or
  user-connected provider accounts. Shared task memory and knowledge history stay in AIOL so work
  can continue as models change. Each provider should receive only the relevant context needed for
  its task, subject to privacy and provider settings; no single external model should become the sole
  repository of the full knowledge bank. Users can manage providers, models, source settings and
  sharing.
- **Provide a manageable service around the knowledge.** The wider platform is intended to include
  account creation and verification, user and administrator dashboards, separate knowledge
  workspaces, access controls, activity reports, AI and source settings, usage limits, per-user
  wallets and payment options, renewal notices, and support chats or tickets. Connected clients are
  intended to provide text and voice chat against permitted knowledge. Website support may connect
  to an AI assistant or hand a conversation to a person. Some capabilities may be free and others
  paid, with costs and limits made clear.
- **Connect merchant knowledge to trusted discovery and commerce.** Business and product knowledge
  can be made structured and understandable to search engines, AI systems and agents, with a path
  back to the original merchant website, its offers and checkout. Public publication and sharing
  with other people or AI systems remain choices governed by the knowledge owner's permissions.

The intended achievement is a continuously improving reference for each user-defined topic: broad
enough to bring together large and diverse source collections, precise enough to trace answers back
to evidence, and honest enough to show what it has not found or cannot yet answer. Global source
coverage cannot be guaranteed; AIOL should make its search scope, coverage, access limits and gaps
visible. This section describes the product vision. A capability should be treated as available only
when its implementation and runtime behavior have been verified.

## The founder's explanation

The formal overview above is AIOL's product description. This separate section preserves the
founder's original reasoning in an English rendering; the original Persian explanation is archived
in [AIOL_FOUNDER_EXPLANATION_FA.md](docs/master-spec/AIOL_FOUNDER_EXPLANATION_FA.md).

One of today's problems is the enormous amount of information about a single subject scattered
across open, restricted and paid sources around the world. Saffron alone is discussed in millions
of scientific documents, PDFs, research blogs and other materials. Some sources cover the subject
broadly; others focus on one question, such as saffron's effects on the eyes, cultivation and
harvesting conditions, or its chemical and active compounds. A general AI may answer "What is
saffron?" from the open sources it can reach at that moment or from information it collected
earlier. I have also seen AI services try to discover online information and add it to their own
knowledge stores.

In one example from my own work, I had written 20 articles about Taranjebin. The articles were
indexed and people searched for their keywords, but settings prevented AI systems from accessing
them. After I changed those settings, I observed the articles being read by AI systems more than
400 times at that time and during that day. This showed me that being indexed by a search engine
does not, by itself, guarantee that AI systems can access or use a source.

I therefore want a growing reference for each user-defined subject. For example, a saffron library
might contain 3,000 sources today and add 2,000 more the following year. New material may be a scan,
a video, a book or another format. AIOL should study each new source and expand the same topic's
knowledge bank over time, rather than treating research as a one-time answer.

I chose to build an independent tool because direct use of any one AI service has limits. A model
may offer a context of up to a million tokens, yet still impose token or time limits; costs may be
high; models differ in expertise; a service may not be available in a particular country; and
providers keep changing and releasing new versions. With shared memory, multiple models, review of
generated knowledge and continuous completion, AIOL is intended to make an evolving knowledge
library easier to guide and control across those changes.

The resulting knowledge should be useful to both people and AI systems, and it must be based on
credible sources and evidence. If the library cannot answer a question, AIOL should not return an
unrelated response. It should show the unanswered question to the primary user for human review,
record the research gap, and support further research and knowledge improvement. The user should
be able to return later and receive an answer after the gap has been addressed. AIOL should use
multiple AI systems, connections, shared memory and source-access methods to support this process.

AIOL should recognize when different sources express the same idea, combine that material into a
clear synthesis and retain its links to the original evidence. The result is a reference organized
around the topic chosen by the user. For example, a physician may face 17,000 pages of prescribing
guidance and cannot be expected to master every page. AIOL could build a library focused on those
guidelines and answer from it. If the needed guidance is absent, it should say so; only with the
user's permission should it search other sources or the wider internet.

The user should also be able to direct research through chosen source lists and search patterns,
buy access to non-open sources, and add those materials to the knowledge base. I am concerned that
handing a complete knowledge collection to foreign AI services to strengthen their own stores
could amount to data theft. AIOL should therefore use multiple stages and AI systems without
giving the entire knowledge bank to any one model. At the same time, the owner can choose to
publish the resulting knowledge, make it available to AI systems, or share it with other users.
Some services may be free and others paid, and users should be able to manage their own AI systems,
models and sources.

## website/

The public static site. Plain HTML, CSS and JS — no build step, no bundler.
Serve the folder with any static file server:

    cd website && python -m http.server 8000

English pages sit at the root; the Persian (fa_IR) mirror is under `fa/`, and
long-form articles are in `blog/` and `fa/blog/`. `assets/` holds the three
stylesheets, two scripts, self-hosted Inter and Vazirmatn woff2 fonts with
their SIL OFL licenses, and the icon set. `sw.js` plus `manifest.webmanifest`
make it installable; `offline.html` is the service-worker fallback.
See `website/README.md` for the full page inventory and deploy notes.

Every page shares one footer: newsletter row, four link columns (one with a "New" chip), and a bottom bar
with copyright, a status indicator and a language selector. The status reads "Website online" while the
site runs on its own; once `site-config.js` points at AI Core it asks the public health endpoint and
shows "All systems operational", "Some services degraded" or "Status unavailable" — never a claim it has
not checked. The home page has a dark spotlight promotion section and the hero's knowledge sphere with
its glowing core. Both themes (light and dark) apply to all of it.

## dashboard/

The dashboard prototype: one self-contained `index.html` with every screen,
style and script inlined. No assets to resolve — open it directly in a browser.

- **Uploads** into AI Core (documents, keyword lists, Search Console exports) all use one dropzone
  component: drag or browse, size check with a red error row and Retry, a progress bar, then a green
  completed row. The transfer is one function (`AIOLDropzone.transfer`) that can be swapped.
- **Usage** (Payment screen): per-quota meters for prepaid credit, each AI account's monthly spend
  limit and the AI-visibility budget, this month's tokens, and an amber warning card when a quota passes
  the user's alert threshold (saved per user, 50–100 %, default 80 %). Data: `GET /api/v1/billing/usage`.
  Until the dashboard is connected it shows a preview labelled DEMO DATA.

## core/

The FastAPI backend source. `app/` is the application (`main.py` plus the
`api`, `services`, `models`, `schemas`, `security`, `ingestion`,
`integrations`, `ai`, `db`, `core`, `contracts` and `workers` packages).
`migrations/` holds the Alembic environment and 39 ordered revisions.

    cd core
    python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    cp .env.example .env                           # then fill in the values
    alembic upgrade head                           # needs a reachable Postgres
    uvicorn app.main:app --reload

`Dockerfile` builds the same service as an image (production mode, unprivileged user).

Tests: `core/tests/` (pytest; needs PostgreSQL with pgvector and, for the rate-limit tests, Redis):

    cd core && pip install -r requirements.txt
    DATABASE_URL=postgresql+psycopg://aiol:aiol@localhost:5432/aiol alembic upgrade head
    pytest -q

The WordPress plugin's PHP checks: `bash wordpress-plugin/tests/run.sh`.

## tools/

Website build and publishing scripts (Python 3, no dependencies; minifying the script also needs Node):

    python3 -I tools/build_site.py website        # breadcrumbs, llms.txt, site.min.js, asset version
    python3 -I tools/check_seo.py website         # the SEO checklist; exits non-zero on any failure
    python3 -I tools/configure_site.py website --domain https://www.your-domain.com
    python3 -I tools/configure_site.py website --business tools/business.json   # real details only

`business.example.json` shows the fields for LocalBusiness data. See "SEO and publishing checklist" in
`website/README.md`.

## wordpress-plugin/

The WordPress plugin source, installable as-is: drop the folder into
`wp-content/plugins/` and activate. `ai-operating-layer.php` is the entry
point, `includes/` the classes, `admin/` the admin screens, `assets/` the
stylesheets, script and icon paths, and `languages/` the translation
template plus the Persian catalogue. It talks to `core/` over HTTP and keeps
no schema of its own. See `wordpress-plugin/README.md` for configuration.

## Not included

Tests, `__pycache__`, `.venv`, local Postgres data, git history, the visual
harness (byte-identical to `dashboard/index.html`), the `docs/` specification
tree, the canonical `frontend/design-system` sources (the plugin already ships
byte-identical copies in `wordpress-plugin/assets/css/`), and the design-system
sync scripts.