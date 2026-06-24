# pytest-self-healer — Project Write-up

A self-contained reference covering the problem, solution, architecture, key
decisions, alternatives considered, trade-offs, measurable impact, and the
roadmap.

---

## 1. The Problem

UI test suites built on Playwright/Selenium fail constantly for a reason that
has nothing to do with the application breaking:

```
TimeoutError: page.click: Timeout 30000ms exceeded.
  waiting for selector "#submit-btn"
```

The button is still on the page — a developer just renamed
`id="submit-btn"` to `data-testid="login-submit"`. A human would fix this in
10 seconds by inspecting the DOM. But:

- It happens **constantly** — every UI refactor touches selectors somewhere
- It happens **at 3 AM in CI**, where there's no human to fix it
- QA spends hours every week triaging "is this a real bug or just a stale
  selector?"
- Eventually the team stops trusting red builds ("tests are always broken")
  and the suite rots

**Existing options don't close this gap:**

| Approach | Why it falls short |
|---|---|
| Page Object Model | Centralizes selectors but still needs a human to update them |
| Visual regression (Percy, Applitools) | Detects *layout* diffs, doesn't fix *selector* failures |
| Selenium IDE self-healing | Vendor-locked, opaque heuristics, limited intelligence |
| AI testing SaaS (Testim, Mabl) | Expensive, sends your app's DOM to a third party |

---

## 2. How This Project Solves It

`pytest-self-healer` is a pytest plugin that wraps Playwright's `Page` object.
Every selector-based interaction (`click`, `fill`, `hover`, `select_option`,
`drag_and_drop`, … — 20+ healing-aware actions) takes an extra `purpose`
string — a plain-English description of what the element is for. Any other
`Page` method is transparently delegated to the underlying page.

**Normal case:** the selector works, nothing changes, zero overhead.

**Failure case:**
1. The selector times out
2. The current DOM is captured and compressed (~8KB, semantic attributes only)
3. A prompt — original selector + purpose + compressed DOM — is sent to an
   LLM (local Ollama or Anthropic Claude)
4. The LLM returns `{"selector": "...", "confidence": "...", "reasoning": "..."}`
5. The suggested selector is **validated in the real browser** before it's
   trusted
6. If it doesn't validate, the engine **retries with feedback** — the next
   prompt names the failed selector and asks for a different one (up to
   `--healing-max-attempts`, default 2)
7. If valid: the locator is returned, the test continues, and the mapping is
   cached to disk keyed by `(url, selector)` — so the same heal is reused
   across future runs, not just the current one
8. Either way, the attempt (success or failure) is recorded into a structured
   JSON report with before/after/element screenshots

The net effect: a developer renames a `data-testid`, and the test suite
**heals itself** instead of going red — while leaving a clear audit trail of
every heal so the team can go fix the selector properly later.

---

## 3. Architecture

```
pytest_self_healer/
├── plugin.py          # pytest11 entry point: CLI flags, fixtures, terminal summary
├── page_wrapper.py     # SelfHealingPage — drop-in replacement for Playwright's Page
└── healing_engine.py   # HealingEngine, LLMProvider Protocol, DOM compression, prompt building
```

**Request flow:**

```
Test calls healing_page.click(selector, purpose)
  → SelfHealingPage delegates to HealingEngine.find()
    → checks the persistent (url, selector) cache first
    → tries the real Playwright locator next (cheap path)
    → on TimeoutError: _heal()
        1. screenshot BEFORE
        2. compress DOM (strip <script>/<style>, keep id/class/data-testid/aria-label/...)
        3. retry loop, up to max_heal_attempts:
             a. build prompt (selector + purpose + DOM + any failed selectors)
             b. ask LLMProvider (Ollama or Anthropic)
             c. validate suggested selector in Playwright
             d. invalid → record the failed selector, loop with feedback
        4. on success: highlight element, screenshot AFTER + ELEMENT,
           cache mapping under (url, selector) and persist to disk
        5. on exhaustion: screenshot FAILED, raise RuntimeError
        6. record HealingAttempt → HealingReport
  → pytest_terminal_summary writes the session's HealingReport to reports/*.json

Non-selector Page APIs (goto, keyboard, mouse, wait_for_load_state, …) are
delegated to the underlying Page automatically via SelfHealingPage.__getattr__.
```

![Self-Healing Playwright Architecture](architecture.svg)

**Distribution architecture (PyPI plugin):**

```
pyproject.toml
  [project.entry-points."pytest11"]
  self-healer = "pytest_self_healer.plugin"
```

This single entry point means `pip install pytest-self-healer` is sufficient
— pytest discovers `plugin.py` automatically and the `healing_page` /
`healing_report` fixtures plus all `--ollama-*` / `--anthropic-*` / `--llm-provider`
CLI flags become available with **zero conftest.py changes**.

---

## 4. Key Decisions

### 4.1 Local LLM (Ollama) as the default backend
Privacy (DOM never leaves the machine), zero marginal cost, works in
air-gapped CI. Anthropic is opt-in via `--llm-provider=anthropic` for teams
that want higher accuracy or are resource-constrained.

### 4.2 `LLMProvider` as a `Protocol`, not an ABC
`OllamaProvider` and `AnthropicProvider` both satisfy a structural
`Protocol` (`ask()`, `is_available()`, `name`). Adding a third backend (e.g.
OpenAI) requires writing one class — no changes to `HealingEngine` or the
factory's call sites, just one new branch in `create_provider()`.

### 4.3 `purpose` string as the primary accuracy lever
The DOM alone is often ambiguous (three `<button>` elements on a page). The
`purpose` string ("login submit button in the auth modal") gives the LLM
*intent*, which the broken selector and raw DOM cannot. This is the single
biggest factor in healing accuracy.

### 4.4 DOM compression before sending to the LLM
Raw HTML from a modern SPA is 200–500KB — far beyond a 3B model's context
window. `_compress_dom()` strips `<script>/<style>/<svg>/<head>`, keeps only
`id, class, name, type, placeholder, aria-label, data-testid, href, role,
value`, and truncates to 8,000 chars. The kept-attribute list intentionally
mirrors real-world selector stability ranking.

### 4.5 Always validate before trusting the LLM
The suggested selector is re-located in the live browser. If it doesn't
resolve, healing fails loudly (`RuntimeError` + `FAILED_*` screenshot) rather
than silently clicking the wrong element. The LLM proposes; Playwright
disposes.

### 4.6 Structured JSON output with a confidence field
`{"selector": ..., "confidence": "high|medium|low", "reasoning": "..."}`.
`confidence` gives teams a lever for alerting — "low confidence heals" can be
routed to a human even when the heal technically succeeded.

### 4.7 Persistent, URL-scoped selector cache
A map of `{(url, selector): healed_selector}`, loaded from
`reports/selector_cache.json` at start-up and rewritten on each successful
heal. Two wins over a naive selector→selector dict: (a) the `(url, selector)`
key means the same selector on two different pages can never collide, and
(b) persisting to disk means a selector healed once is reused across runs —
the steady-state LLM cost drops to near-zero, not just within a single run.
Disable with `--no-selector-cache`.

### 4.8 Retry with feedback on validation failure
A single LLM shot can miss, especially on small local models. When a
suggestion fails to validate, `_heal()` loops (up to `--healing-max-attempts`)
and feeds the failed selector(s) back into the next prompt — *"you suggested
X, which did NOT match; pick something different."* This raises success rate
without changing models.

### 4.9 Complete passthrough via `__getattr__`
Only selector-based actions need wrapping. Everything else
(`goto`, `keyboard`, `mouse`, `context`, `wait_for_load_state`, …) is
delegated to the underlying `Page` through `__getattr__`, so the wrapper is a
true drop-in and never lags behind Playwright's API surface.

### 4.10 pytest-native integration via entry points
Rather than a standalone CLI or a separate runner, the plugin hooks into
`pytest_addoption`, fixtures, and `pytest_terminal_summary` — the same
extension points every pytest user already knows. Once installed via PyPI,
it requires **no project-level configuration**.

---

## 5. Alternatives Rejected

| Alternative | Why rejected |
|---|---|
| **Heuristic selector repair** (fuzzy-match class names, nearest-sibling search) | Breaks down on real refactors — elements move across containers, change tag types. Heuristics encode *syntax* similarity, not *intent*. |
| **Always use a cloud LLM (GPT-4/Claude) as the only backend** | Sends potentially sensitive DOM/app structure off-machine, costs money per call, fails closed if the API is down — unacceptable as a hard CI dependency. |
| **Abstract Base Class for providers** | Forces inheritance; every new provider must subclass and the base class becomes a coupling point. `Protocol` gives the same guarantee with structural typing and zero coupling. |
| **Send raw, uncompressed DOM to the LLM** | Overflows small-model context windows, produces hallucinated selectors, slow and expensive on cloud models. |
| **Trust the LLM's selector without validation** | One wrong heal = clicking the wrong button in checkout. Validation in Playwright is non-negotiable. |
| **Persist cache to disk from day one** | Deliberately deferred until the in-memory version proved its value — *since implemented* (§4.7): the cache now persists to `reports/selector_cache.json`, keyed by `(url, selector)`. |
| **Separate CLI tool instead of pytest plugin** | Would require teams to run a second process and parse its output separately. pytest plugin = drop-in, uses existing CI invocation. |
| **Ship as a `conftest.py` users copy into their repo** (original structure) | Works, but every project needs manual setup and gets out of sync with upstream fixes. Packaging as a real `pytest11` entry point means `pip install` + version pinning, like any other plugin. |

---

## 6. Trade-offs

| Decision | What you gain | What it costs |
|---|---|---|
| Local LLM default | Privacy, $0 cost, offline CI | 1–5s latency vs ~300ms cloud; lower ceiling accuracy than GPT-4-class models |
| DOM compression to 8K chars | Fits small-model context, faster | Heuristic — could theoretically strip the target element's only distinguishing context on huge pages |
| `purpose` string required for best results | Big accuracy win, self-documenting tests | Extra discipline from test authors; vague purposes degrade accuracy |
| Persistent `(url, selector)` cache on disk | Heals reused across runs; no cross-page collisions | Stale entries possible if a page legitimately changes — mitigated by deleting `reports/selector_cache.json` or `--no-selector-cache` |
| Regex-based JSON extraction (`_extract_json`) | Handles markdown-fenced / chatty LLM responses without a full parser | Fails on nested JSON (not expected for this response shape, but a real constraint) |
| Validate-before-trust + retry with feedback | Zero false "successful" heals; higher success rate | Each attempt adds one Playwright round-trip + one LLM call (bounded by `--healing-max-attempts`) |
| 20+ healing-aware actions + `__getattr__` passthrough | Covers virtually all interactions; wrapper never lags Playwright | A handful of niche page-level helpers still operate on the raw page |
| `pytest11` entry point packaging | Zero-config install for any pytest project | Requires the `pytest_self_healer` package name/version to be carefully maintained on PyPI |

---

## 7. Measurable Impact

The framework self-reports everything needed to measure its own value via
`reports/healing_report_<ts>.json`:

| Metric | Where it comes from | What it tells you |
|---|---|---|
| `total_healings_attempted` | `HealingReport` | How often selectors are drifting |
| `successful_healings` / `failed_healings` | `HealingReport` | Healing success rate |
| `model_response_time_ms` per attempt | `HealingAttempt` | LLM latency — Ollama (1–5s) vs Anthropic (<800ms target) |
| `confidence` per attempt | LLM response | How often heals are "high" vs "low" confidence — a proxy for trustworthiness |
| `provider` per attempt | `HealingAttempt` | Which backend handled which heal (useful in `auto` mode) |
| Accuracy harness (`test_accuracy.py`, `evals/`) | 12-case ground-truth evalset across 6 categories / 3 difficulties | `correct/total %` — lets you A/B different models (`qwen2.5-coder:3b` vs `llama3` vs Claude Haiku) before rolling out |

**In practice, this turns "the suite is flaky" into a quantified signal:**
a spike in `total_healings_attempted` for one selector across runs is a
direct, data-backed argument for the frontend team to add a `data-testid`
to that element — turning vague flakiness complaints into a specific,
prioritizable ticket.

**Targets used during development:**

| Metric | Target |
|---|---|
| Healing accuracy on the evalset | >80% |
| Ollama (qwen2.5-coder:3b) response time | <3s |
| Claude Haiku response time | <800ms |
| False-positive heals (wrong element accepted) | 0 (enforced by validation step) |

---

## 8. What I'd Do Differently / Future Features

### Shipped since the first cut
- ✅ **Persistent, `(url, selector)`-keyed selector cache** (§4.7) — heals
  now survive across runs and never collide across pages.
- ✅ **Expanded healing-aware coverage** — 20+ actions including `hover`,
  `select_option`, `check`/`uncheck`, `press`, `type`, `dblclick`, and
  `drag_and_drop` (heals both ends), plus `__getattr__` passthrough for
  everything else (§4.9).
- ✅ **Retry with feedback** (§4.8) — a failed suggestion triggers a second
  pass that tells the model what didn't work.

### Near-term
- **Make `max_tokens` configurable** for the Anthropic provider — currently
  hardcoded to 256.
- **Cache invalidation signal**: timestamp/version cache entries so a page
  that legitimately changed can expire its stale heals automatically.

### Medium-term
- **Async / non-blocking heal**: fire the LLM call in the background while
  racing cheap fallback heuristics (role-based, `aria-label`-based locator)
  in parallel — could cut perceived latency significantly.
- **Auto-PR on heal**: when a selector is healed with high confidence,
  open a PR (via GitHub API) that updates the source test file with the new
  selector — turns "the test silently healed itself" into "here's a PR
  fixing the root cause."
- **"Selector quality score" in reports**: track heal frequency per selector
  across runs; selectors healed repeatedly are flagged as candidates for a
  stable `data-testid`.

### Longer-term
- **Additional providers**: OpenAI, Gemini, local llama.cpp — trivial given
  the `Protocol`-based design, just needs one new class + a factory branch.
- **Dashboard** over the JSON reports: healing frequency trends per selector
  / per page, model comparison over time, confidence distribution.
- **Second-pass validation**: when confidence is `low`, optionally re-prompt
  with a narrower DOM slice (just the ambiguous candidates) before accepting
  or failing.

---

*This document accompanies the PyPI packaging of the project
(`pytest-self-healer`, see [pyproject.toml](../pyproject.toml) and
[src/pytest_self_healer/plugin.py](../src/pytest_self_healer/plugin.py)).*
