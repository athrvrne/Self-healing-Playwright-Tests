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
Every interaction (`click`, `fill`, `text_content`, etc.) takes an extra
`purpose` string — a plain-English description of what the element is for.

**Normal case:** the selector works, nothing changes, zero overhead.

**Failure case:**
1. The selector times out
2. The current DOM is captured and compressed (~8KB, semantic attributes only)
3. A prompt — original selector + purpose + compressed DOM — is sent to an
   LLM (local Ollama or Anthropic Claude)
4. The LLM returns `{"selector": "...", "confidence": "...", "reasoning": "..."}`
5. The suggested selector is **validated in the real browser** before it's
   trusted
6. If valid: the locator is returned, the test continues, the mapping is
   cached for the rest of the run
7. Either way, the attempt (success or failure) is recorded into a structured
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
    → tries the real Playwright locator first (cheap path)
    → on TimeoutError: _heal()
        1. screenshot BEFORE
        2. compress DOM (strip <script>/<style>, keep id/class/data-testid/aria-label/...)
        3. build prompt (selector + purpose + DOM)
        4. ask LLMProvider (Ollama or Anthropic)
        5. validate suggested selector in Playwright
        6. on success: highlight element, screenshot AFTER + ELEMENT, cache mapping
        7. on failure: screenshot FAILED, raise RuntimeError
        8. record HealingAttempt → HealingReport
  → pytest_terminal_summary writes the session's HealingReport to reports/*.json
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

### 4.7 In-memory, session-scoped selector cache
A dict of `{original_selector: healed_selector}`. If 20 tests in one run all
click the same stale login button, the LLM is called once, not 20 times.

### 4.8 pytest-native integration via entry points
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
| **Persist cache to disk from day one** | Adds complexity (file locking across parallel workers, invalidation) before proving the in-memory version's value. Deliberately deferred — see Future Features. |
| **Separate CLI tool instead of pytest plugin** | Would require teams to run a second process and parse its output separately. pytest plugin = drop-in, uses existing CI invocation. |
| **Ship as a `conftest.py` users copy into their repo** (original structure) | Works, but every project needs manual setup and gets out of sync with upstream fixes. Packaging as a real `pytest11` entry point means `pip install` + version pinning, like any other plugin. |

---

## 6. Trade-offs

| Decision | What you gain | What it costs |
|---|---|---|
| Local LLM default | Privacy, $0 cost, offline CI | 1–5s latency vs ~300ms cloud; lower ceiling accuracy than GPT-4-class models |
| DOM compression to 8K chars | Fits small-model context, faster | Heuristic — could theoretically strip the target element's only distinguishing context on huge pages |
| `purpose` string required for best results | Big accuracy win, self-documenting tests | Extra discipline from test authors; vague purposes degrade accuracy |
| In-memory cache only | Simple, no I/O, no locking | Re-heals the same selector every fresh CI run |
| Regex-based JSON extraction (`_extract_json`) | Handles markdown-fenced / chatty LLM responses without a full parser | Fails on nested JSON (not expected for this response shape, but a real constraint) |
| Validate-before-trust | Zero false "successful" heals reach the test | Adds one extra Playwright round-trip per heal attempt |
| Healing-aware methods limited to `click/fill/text_content/is_visible/get_attribute/wait_for_selector` | Covers the vast majority of test interactions | `hover`, `select_option`, `check/uncheck`, drag-drop bypass healing entirely |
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

### Near-term
- **Persist the selector cache to disk** (`reports/selector_cache.json`,
  reload at session start) — biggest single ROI improvement not yet done.
  Cache key should become `(url, selector)` instead of just `selector` to
  avoid cross-page collisions.
- **Expand healing-aware coverage** to `hover`, `select_option`, `check`,
  `uncheck`, and drag-drop — currently these bypass healing entirely.
- **Make `max_tokens` configurable** for the Anthropic provider — currently
  hardcoded to 256.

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
