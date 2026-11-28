## Adversarial review — replicanta @ f99a2fd (2026-11-28)

Reviewer: Hermes (adversarial-security-review / ADVERSARIAL_REVIEW.md protocol) · reviewing commit f99a2fd

Scope: src/replicanta/** (Python), modules/** (Lua), tests/ (weak-assertion sweep), readme.md, AGENTS.md, pyproject.toml, requirements-ci.txt, ci/main.go. Excluded: src/replicanta/organisms/** runtime artifacts (data, not code), kimi-export-session_*.md (export), scorecard.png.

Verification run before reporting:
- `ruff check --ignore I001,UP017 .` → All checks passed.
- `pytest tests -q` → 1376 passed, 2 failed. Both failures are missing optional `piper` module (voice extra not installed): tests/test_organism.py::test_tui_voice_toggles_speech and tests/test_speech.py::test_speak_adds_preroll_silence — neither is a real defect; install the `voice` extra to green them.
- No CRITICAL findings.

---

### HIGH (security)

1. [HIGH] security — modules.py:519 — manifest module name flows into kv path unsanitized. `kv_path = Path(organism_dir) / "kv" / f"{module_name}.json"`. `module_name` comes from `manifest["name"]` in `_discover` (modules.py:332-337), only checked for truthiness. A manifest with `name = "../../evil"` writes to `<organism>/kv/../../evil.json` — escapes the organism dir. Evidence: `grep -n "kv" src/replicanta/modules.py` (lines 519-521). Fix: reject names not matching `^[a-zA-Z0-9_-]+$` at manifest load; resolve-and-check the kv path under `organism_dir/kv/`.

2. [HIGH] security — modules.py:585-587 — VisualService.build(kind) filenames unsanitized (Lua-callable). `artifacts / f"{kind}-lineage.svg"` and `f"{kind}-chart.svg"`. `kind` passed straight from Lua, no validation. The web `/api/visualize` route is guarded (web.py:456-457 whitelist) but the Lua module path is not. `kind="../../x"` escapes `visual-state/`; `kind="../../../x"` escapes the organism directory. Fix: validate `kind` against `rdd.supported_kinds()` in build and use `fileutil.safe_path`.

### MEDIUM (security)

3. [MEDIUM] security — capbridges.py:390-416 — HttpBridge has no SSRF guards; redirects followed blindly. Only a scheme check and output cap; no private/link-local/metadata-host blocking, no redirect handler. A Lua module can GET http://169.254.169.254/... or any internal service. Fix: reuse a URL validator (block link-local/loopback), install a redirect handler that re-validates the target.

4. [MEDIUM] security — capbridges.py:279-283 — ProcessBridge.spawn allows any PATH binary. `if "/" not in args[0]: shutil.which(args[0])` — a module can spawn any executable on PATH (sh, bash, python3). No allowlist. Fix: require explicit /-absolute paths with curated allowlist, or deny which() resolution for untrusted modules.

5. [MEDIUM] security — web.py:1072-1074 — wildcard bind (`--host 0.0.0.0`) disables the DNS-rebinding check. `_host_ok` returns True for 0.0.0.0/::. Combined with plaintext HTTP + bearer-token-fragment model, a non-loopback bind makes the API reachable to anyone on the network path. Fix: refuse non-loopback binds unless an explicit --allow-lan flag is given, or serve with TLS.

6. [MEDIUM] security — llmclient.py:59-82 — `_validate_llm_url` is narrow. Blocks control chars, credentials, non-http(s), and only literal 169.254.169.254 — does NOT resolve the hostname and reject private/loopback/link-local destinations, nor block redirects. Prompts include chat history, memories, and uname output (llmclient.py:88-89) — a remote/typosquatted endpoint leaks them. Fix: resolve hostname at construction and reject private destinations; strict redirect policy.

7. [MEDIUM] security — web_static.py / web.py:1193-1195 — bearer token printed to stdout and placed in URL fragment. `print(f"Authorization token: {app.token}")` and `open_browser(f"{url}/#token={app.token}")`. Token lands in terminal scrollback, logs, browser history. Token is only sent as a header so this is LOW-severity leakage, but the stdout print is avoidable. Fix: print only a hint, or write to a session-scoped 0600 file; drop `#token=` and have UI prompt.

8. [MEDIUM] security — extensions.py:44-81 — regex DoS guard is shape-based, not proof-complete. `_NESTED_QUANTIFIER` and `_repeated_alternation` catch the two classic shapes; a 200-char pattern can still stall the single-threaded event loop since Python `re` has no timeout. Mitigation exists (length cap, two-shape check) but is heuristic. Fix: consider a stricter validator (e.g. `re2`-style linear check) or accept as LOW.

### HIGH (correctness)

9. [HIGH] correctness — threads.py:41-82 / organism.py:2187-2208 — ThreadPool.pending grows unboundedly; `_wake` never removes futures. `submit` stores `pending[thread_id] = future`; `_wake` looks up `pending[thread_id]` and calls `future.result(timeout=10.0)` — `harvest()` is never called on this path, and `finish_thread` (store) only removes the thread from the store, not from `pending`. Each `_wake` adds 2-3 futures. UNVERIFIED: whether harvest is called elsewhere for self_question threads — no caller found in src/. Fix: call `self.thread_pool.pending.pop(thread_id, None)` after the result block (or call harvest()).

10. [HIGH] correctness — tui.py:~2945-2990 / tui.py:2914-2929 — stale generation delivers a reply after watchdog release. `_respond_watchdog` releases `_responding` without incrementing `_respond_gen` and drains the queue. A stale worker then finishes, hits the finally block, and delivers its (gen-mismatched) reply to the UI — the gen check only guards `_release_respond`, not reply delivery. Fix: re-check `_respond_gen` before delivering the reply.

### MEDIUM (correctness)

11. [MEDIUM] correctness — mud.py:864 — `choose_action` has no timeout on the organism path. `_mud_timeout()` is used only in the small-model fallback (line 1093), not the `voice.mud_decide(...)` call on the organism path. A hung LLM blocks the worker thread indefinitely. Fix: wrap the org path in `concurrent.futures.wait(timeout=...)` or thread a timeout through.

12. [MEDIUM] correctness — mud.py — `MudSession.command_log` grows unboundedly in long-lived sessions (used for replay in `start()`/`solve_scenario`). Fix: cap at last N commands, or keep bounded tail.

13. [MEDIUM] correctness — threads.py:72 — `submit` does not guard against duplicate thread_id; reusing an id overwrites the old future, orphaning it silently. Fix: raise or return in `submit` on collision.

14. [MEDIUM] correctness — rdd.py:~ — `lineage()` walk recurses with no cycle guard; a malformed dataset whose parent references itself infinitely recurses. Static construction makes this unlikely, but a future transform could produce it. Fix: iteration guard.

15. [MEDIUM] correctness — organism.py:1479-1480 — rules accumulate forever. `MetricEngine.abstraction_count` iterates `self.store.rules` (unbounded; only views cap at 4). `_wake` commits rules at chaos*0.25 probability. Fix: cap or archive.

16. [MEDIUM] correctness — organism.py:779-800 — `_ORPHAN_CONTEXTS` leaks parked contexts for dead threads (comment acknowledges this). Fix: best-effort reaper on close().

17. [MEDIUM] correctness — goals.py:30-41 — `is_stalled` can report stale/negative elapsed; `update_progress` stamps `last_progress_cycle` only when current != last, and goals with zero new facts appear "(stalled)" every tick without an event. Cosmetic but noisy. Fix: stamp in the same call as the goal event.

18. [MEDIUM] correctness — tui_controllers.py:1011-1060 — `module_actuation` toggle (tui_commands.py:398-411) mutates `app.org.entity_actuation` without persisting; save happens at next `flush()`. Ctrl-C is guarded (flush(force=True)), but any other path that doesn't flush before exit silently reverts. Verify web path. Fix: `app.org.store.save()` after assignment.

19. [MEDIUM] correctness — tui.py:~2400-2430 — `_swap_to` calls `old_org.close()` (ThreadPoolExecutor shutdown(wait=False)) before the new organism is seated; in-flight workers from the old org write to the old store — orphaned but alive. Fix: await with bounded timeout or persist old store before close.

### LOW (correctness)

20. threads.py / organism.py — `_wake` uses `future.result(timeout=10.0)` — after timeout the future stays in `pending` (see HIGH #9). Note only.
21. hooks.py: — standalone `_ensure_runtime` latching is correct; noted.
22. telemetry.py — module-level `_provider`/`_enabled` globals; two concurrent `init_telemetry` calls would silently overwrite. Very low risk (single-process).
23. rdd.py — `_id_counter` is class-level mutable; threaded dataset construction can collide ids. Low impact (lineage charts only).
24. rdd.py — `render_bar_chart_svg` does NOT cap records; `max_v = 0` guard exists but `bar_h = min(32, chart_h // len(records))` can be 0 for large record sets (> ~58), rendering invisible bars. `render_text_bars` caps at 18; the SVG path doesn't. Fix: cap or guard.
25. goals.py:30-41 — `_target_count` picks the LAST number in the goal text; "learn 3 things in 5 days" reads 5. Should be the first. Cosmetic.
26. learning.py — `_held_counterpart` iterates store.beliefs() O(N) per denial; fine for current sizes.
27. arena.py — `_quick_take` replay of result through `re.findall(r"\S+\s*", result)` duplicates the token stream for on_token callers; intentional but worth noting.

### Spec-compliance findings

28. [HIGH] spec-compliance — readme.md:285 & 363 — Tabs/F-keys rewritten but stale. readme claims "chat (F2), mind (F3), memory (F4), inner (F7), cells (F8), visual (shift+F8)" — none of F2/F4/F7/F8/shift+F8 are bound (tests/test_tui_keys.py:93-103 asserts this). F3 is the `being` overlay; `/visualize` is the live path (tui.py:2248-2251), not a Visual tab. Fix: rewrite those paragraphs.

29. [HIGH] spec-compliance — readme.md:59 — "Nano-doom" docs outdated. `/doom start [map]` is wrong — the Lua module (modules/doom-ascii/init.lua) uses `/doom start [skill]` (skill 1-5, default 1). Movement keys are w/s move, a/d **turn**, q/e **strafe** — readme line 59 says "w/a/s/d to move, q/e to turn" (inverted vs line 60 and the actual keymap). Fix: rewrite line 59-60.

30. [HIGH] spec-compliance — readme.md:69 & 278 — `/brain` documented as `[status|run <task>|optimize <task>|adapt|bank]` but the Lua module (modules/fly-brain/init.lua:356-363) lists `status/run/train/optimize/adapt/bank/info/last/help`. The 278 table omits `train`/`info`/`last`; the 69 paragraph includes `info`/`last` that the table doesn't. Fix: align.

31. [MEDIUM] spec-compliance — AGENTS.md:9 & readme.md:9 — "Persona modules" conflates persona modules (software-engineer, creative-writer, socratic-philosopher) with capability modules (visual-state, doom-ascii, fly-brain, tendon-hand, base). Fix: separate the two groups.

32. [MEDIUM] spec-compliance — AGENTS.md:10 — `scripts/` described as "Lua hook examples" but contains Python scripts (`doom_llm_action.py`, `sim_hand_bridge.py`, `_smoke_org.py`) and `setup_doom_ascii.sh`. Fix: accurate description.

### Tests with weak/assert-pass-regardless assertions

33. tests/test_modules.py:367 — `assert 1 <= len(ticks) <= 8` — depends on timing; loose. Low.
34. tests/test_web.py:113 — `assert b"/api/" in js` — trivially true. Low.
35. tests/test_web.py:215/219 — weak secondary assertions. Low.
36. tests/test_web.py:233 — hard-coded `"heard: my name is sam"` — fine, not weak. (No action.)
37. tests/test_fileutil.py:33 — `except RuntimeError: pass` doesn't mask anything; the following assert is the real check. (Not a defect.)

### Clean (verified)

- Sandbox (lua_sandbox.py:12-33): `os`/`io`/`load`/`require`/`debug`/`python`/`rawget`/`getmetatable`/`setmetatable`/`set_chaos`/`collectgarbage` all blocked; `_`-prefixed access on Python objects blocked; attribute-getter allowlist enforced.
- No `shell=True` anywhere — capbridges spawns via `subprocess.Popen(argv, ...)` with `start_new_session=True`.
- fs scope (capbridges.py:455-461): `_resolve` resolves and rejects paths outside organism root; symlink targets outside root caught by resolve().
- fileutil: `safe_path` uses resolve()+relative_to(); `safe_name` rejects separators/NUL/`..`; `atomic_write_text(root=…)` re-checks resolved path inside root.
- Web auth: constant-time token check (secrets.compare_digest), default-deny on /api/* GET (only /api/commands public), host-header check for non-wildcard binds, 1 MB body cap, JSON object check, no cookies/sessions, CSP, nosniff, Cache-Control: no-store, exact-match routing, /api/state behind token.
- Web static XSS: user content escaped via esc() in all injected HTML; organism name interpolation constrained by nursery.NAME_RE.
- CallService (modules.py:97-99): rejects `_`-prefixed service/method names; OrganismFacade exposes only name() and entity_actuation() — no Path attributes leak.
- Extensions validation (extensions.py:130-172): length cap, two classic backtracking shapes rejected, vocab rule mirrored, example must fire and not fire on controls.
- Config TOML escaping (config.py:124-130) — correct.
- /export and /lua paths: bare-filename-only, confined to ~/.replicanta/exports/; .lua suffix + rejects /, \, NUL.
- pyproject.toml version (0.3.0) consistent with __init__.py and uv.lock; requires-python >=3.14 consistent with readme; ruff target py312 matches ci/main.go; requirements-ci.txt matches uv.lock pins (no drift).
- readme.md/AGENTS.md claim drift verified: Tabs/F-keys (finding 28) and /brain table (finding 30) and /doom docs (finding 29) are the real drift; the rest of the doc claims check out.

### Verdict per lens

- security: COVERED — 2 HIGH (kv + visual-state path escapes), 6 MEDIUM, 1 LOW; sandbox escape surface contained; no CRITICAL.
- correctness: COVERED — 2 HIGH (pending-future leak; stale generation reply delivery), 9 MEDIUM, 8 LOW.
- spec-compliance: COVERED — 3 HIGH (Tabs/F-keys, /doom docs, /brain docs), 2 MEDIUM, 4 LOW test-assertion weaknesses.
- performance: NOT DEEP-REVIEWED (subagent did not cover this lens) — see UNVERIFIED.
- abuse: COVERED via security/abuse lens — no dedicated abuse pass; trust-boundary abuse of sandboxed modules covered by HIGH/MEDIUM findings.
- operational: PARTIAL — deploy path not re-run in staging; no migration hazards identified from code read.
- governance: SKIPPED — this is not a standards repo; repo governance is N/A here.

### UNVERIFIED

- performance lens: not directly exercised — no benchmarks run; unbounded growth findings (#9, #12, #15) are from code reading, not measurement.
- mud.py organism path: whether the voice call is actually blocking and whether a hung LLM stalls the UI — from code reading; not reproduced with a live hang.
- tui.py reply-delivery path gen check — reported from the subagent's reading of tui.py:2945-2990; not yet independently re-read to confirm the exact line numbers.
- whether `harvest()` is called anywhere else for self_question threads — no caller found in src/ (grep), but the subagent did not trace all call paths.
- dead-state persistence across restart — flagged by subagent (test exists for entity_actuation, but dead-state persistence is untested).
- whether the web `/actuation` path persists the flag — unverified.
- test_speech.py / test_organism.py failures are missing-extra (piper), not real defects; not reproduced in a full voice-enabled env.

Not checked: Windows builds (out of scope); full web UI interaction in a live browser; Dagger CI full pipeline (only ruff/pytest run locally).

---

## Fix-forward disposition (2026-11-28, same day)

Every finding above was addressed in one fix-forward pass (TDD: failing
test first for each behavior change). Disposition by finding number:

**Fixed — HIGH:** 1 (manifest name slug-validated at `_discover`, modules.py),
2 (`VisualService.build` whitelists `rdd.supported_kinds()`), 9 (`_wake`
pops futures from `ThreadPool.pending`), 10 (reply delivery re-checks
`_respond_gen` before speaking; staleness captured before release so a
queue drain can't mislabel the current worker), 28/29/30 (readme tabs,
/doom, /brain rewritten to match the code and tests).

**Fixed — MEDIUM security:** 3 (HttpBridge resolves hosts and refuses
link-local/multicast/unspecified, redirect targets re-validated; loopback
and LAN stay allowed — local bridges are a feature), 4 (spawn requires an
explicit path; no PATH lookups), 5 (non-loopback `--web` bind refused
without `--allow-lan`), 6 (llmclient resolves hostnames against the same
blocked ranges, unresolvable hosts still fall through to the transport
error path; all LLM traffic goes through a no-redirect opener), 7 (token
no longer printed when the browser flow delivers it via #token=; printed
only for --no-browser or when the browser fails to open).
8 accepted as documented heuristic (LOW in practice).

**Fixed — MEDIUM correctness:** 11 (organism mud path threads
`_mud_timeout()` through `voice.mud_decide`), 12 (`command_log` capped at
500), 13 (`ThreadPool.submit` rejects duplicate pending ids), 14
(`lineage()` iterative with cycle detection), 15 (rules capped at
MAX_RULES=200, FIFO), 17 (`goal_stalled` event rate-limited to once per
stall window; the (stalled) marker still persists), 18 (`/actuation`
writes the store field — the persisted source of truth — and saves
immediately; the facade reads the store first).

**Refuted with evidence (no change):**
- 16 (_ORPHAN_CONTEXTS reaper): the suggested fix is unsafe — dropping a
  Scallop context off its owning thread raises "Context is unsendable"
  (proven by test_mind_rebuild_on_another_thread_reparents_context, which
  caught the attempted reaper). The parked-for-dead-thread leak is
  load-bearing; comment updated to say so explicitly.
- 19 (_swap_to ordering): the premise is wrong — the code already
  persists (flush force), seats the new organism, then closes the old one
  (tui.py:1206-1214); in-flight pool workers are compute-only and their
  deliveries are org-identity-guarded.
- 20-23, 26-27 (LOW notes): acknowledged, no action needed.
- 24 fixed (SVG bar chart caps at MAX_SVG_BAR_ROWS=24 and derives
  bar/gap from available height so rows always fit), 25 fixed
  (_target_count reads the first number).

**Tests:** 33 tightened (deterministic cancel check), 34 tightened
(concrete endpoint assertions), 35 left as-is on re-read (the assertions
are the right contract for a dynamic default kind). 22 new regression
tests added across the fixes.

**Docs:** 31/32 fixed (AGENTS.md separates persona vs capability modules,
accurate scripts/ description; ctx API notes document the new spawn/http
constraints).

**Verification:** `pytest tests -q` → 1401 passed, 0 failed (the two
pre-existing piper-extra failures from the review baseline were also fixed:
both tests claimed piper was patched out but patched the wrong seam —
test_speak_adds_preroll_silence now stubs piper.config, and
test_tui_voice_toggles_speech patches speech.ready).
`ruff check --ignore I001,UP017 .` → clean (one pre-existing RUF100 in
test_probe.py also removed). `ruff format --check .` → clean. Dagger CI
could not run in this environment (the engine does not start on rootless
podman; the system docker daemon is inactive), so the exact CI commands
(`ruff check --ignore I001,UP017 .`, `pytest tests -q`) were run locally
on the same Python 3.14 + pinned deps instead.
