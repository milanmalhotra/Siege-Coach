# Frontend UI (Figma Mockup Implementation) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the approved Figma mockups ("Siege Coach — Chat UI Mockups", file `nyO35qpp4AfdisYThGwH2U`) as the real React frontend: welcome/scanning flow, centered-chat state, split chat+viz layout, and a dark/light theme toggle.

**Architecture:** The FastAPI server gains two endpoints (`POST /api/setup` for validation + kicking off replay ingestion in a background thread, `GET /api/ingest-status` for polling progress) and `/api/ask` gains an optional `gamertag` that deterministically backfills the router's empty-`usernames` case. The React app becomes a small state machine (welcome → scanning → chat-centered → split view) styled with plain CSS custom properties (two themes via `[data-theme]`), with a pure `answerToVizSpec()` mapper that turns `answer()` result dicts into viz cards (radar, gauges, bars, table) rendered by hand-rolled SVG/CSS components — no chart library.

**Tech Stack:** FastAPI + pytest (backend), React 18 + Vite 5 + vitest (frontend), `@fontsource` packages for Rajdhani/Inter/JetBrains Mono.

## Global Constraints

- **Branch:** all work on `frontend-ui`, branched off `master`. Never commit to master.
- **New frontend deps (only these):** `@fontsource/rajdhani`, `@fontsource/inter`, `@fontsource/jetbrains-mono` (runtime); `vitest` (dev). **No Tailwind, no chart library, no CSS framework.**
- **No backend dep changes.** No changes to `router.py`, `db/schema.sql`, or the eval suites.
- **Never-raise contract:** every new backend function folds failures into an error value, matching `answer_live()` et al.
- **`sync_replays(replay_dir_str)`'s existing signature and never-raise contract must be preserved** — the CLI calls it on every launch.
- **All LLM calls stay behind `ask_model()`** — this plan adds zero new LLM calls.
- **Copy is verbatim from the mockups** (exact strings given per task; do not paraphrase).
- **8px spacing grid.** Corner radii: 6px (cards/bubbles), 4px (fields/buttons), 2px (bar tracks).
- **Design tokens** (dark values extracted from the Figma file; light values derived per the spec's documented mapping — white bg, `#F7F8FA` panels, accent deepened to `#D97E06`, identical type/spacing):

| CSS variable | Dark | Light |
|---|---|---|
| `--bg` | `#121417` | `#FFFFFF` |
| `--panel` | `#1B1F24` | `#F7F8FA` |
| `--inset` | `#14171B` | `#FFFFFF` |
| `--border` | `#2A3038` | `#E3E6EA` |
| `--text` | `#E8EAED` | `#1A1D21` |
| `--text-dim` | `#9AA3AD` | `#5C6672` |
| `--accent` | `#F2A33C` | `#D97E06` |
| `--accent-contrast` | `#121417` | `#121417` |
| `--error` | `#E5484D` | `#C93438` |
| `--chart-2` | `#5B8DB8` | `#3F6E99` |
| `--bubble-user` | `#2E2517` | `#FBF3E6` |
| `--bubble-user-border` | `#4D3D21` | `#EBD9BC` |

- **Typography:** Rajdhani Bold 700 — wordmark 34px/tracking 2px, big score 44px, button 17px/tracking 2px, greeting 30px/tracking 1.5px. Rajdhani SemiBold 600 — field labels 13px/tracking 1.5px, card titles 13px/tracking 1.2px, viz-panel header 14px/tracking 1.5px, bar labels 13px/tracking 1px, radar/gauge labels 11px/tracking 1px, top-bar brand 19px/tracking 1.5px. Inter 400 — body 14px (line-height 1.5 in bubbles). JetBrains Mono 400 — data values 12px, paths 13px. All Rajdhani text is UPPERCASE.
- **Explicitly deferred (do not build):** the map/floorplan "where you die most" card — `replay_engagements` has no positional columns, so it cannot be data-driven. Documented as future work in Task 12's CHANGELOG entry.
- **Testing split:** pure logic (Python modules, `vizspec.js`, `radarGeometry.js`) gets full TDD with real failing-first tests. Thin IO wrappers (`api.js`) and JSX components are verified by `npm run build` + the final browser smoke test — do not add jsdom/component-render test infra.

---

### Task 1: Progress-reporting replay ingestion (`replay_ingest.py`)

**Files:**
- Modify: `agent/replay_ingest.py` (`_ingest_one_folder` ~line 152, `sync_replays` ~line 240)
- Test: `tests/test_replay_ingest.py` (append new tests; read the file's existing fixtures/mocking style first and follow it)

**Interfaces:**
- Consumes: existing `scan_match_folders`, `plan_ingestion`, `_ingest_one_folder`.
- Produces: `sync_replays_with_progress(replay_dir_str: Optional[str], progress_cb: Callable[[dict], None]) -> None`. The callback receives `{"matches_done": int, "matches_total": int, "rounds_ingested": int}` — once immediately after planning (`matches_done=0`), then once after each ingested folder, cumulative. `matches_total` counts only `"ingest"`-action items (backlog skips are excluded). `_ingest_one_folder(conn, folder) -> int` now returns the number of `replay_operator_round_stats` rows inserted (0 on the empty-folder and exception paths). `sync_replays(replay_dir_str)` becomes a wrapper: `sync_replays_with_progress(replay_dir_str, lambda p: None)` — contract unchanged.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_replay_ingest.py`, adapting to its existing conftest/mocking style — it already tests `sync_replays`, so reuse the same DB/`live_client` fakes):

```python
def test_sync_with_progress_reports_planning_then_per_folder(tmp_path, monkeypatch):
    # Arrange two Match-* folders each containing one .rec file, a fake DB where
    # ingested_replays is non-empty (so is_first_run=False and both folders get "ingest"),
    # and a fake _ingest_one_folder returning 7 rounds per folder.
    calls = []
    monkeypatch.setattr(replay_ingest, "_ingest_one_folder", lambda conn, folder: 7)
    # ... (reuse the file's existing fake-conn fixture for the two SELECTs)
    replay_ingest.sync_replays_with_progress(str(tmp_path), calls.append)
    assert calls[0] == {"matches_done": 0, "matches_total": 2, "rounds_ingested": 0}
    assert calls[1] == {"matches_done": 1, "matches_total": 2, "rounds_ingested": 7}
    assert calls[2] == {"matches_done": 2, "matches_total": 2, "rounds_ingested": 14}

def test_sync_with_progress_never_raises_even_if_callback_raises(tmp_path):
    def bad_cb(p):
        raise RuntimeError("boom")
    replay_ingest.sync_replays_with_progress(str(tmp_path), bad_cb)  # must not raise

def test_ingest_one_folder_returns_round_stat_count():
    # Reuse the existing _ingest_one_folder test fixtures; assert the return value
    # equals the number of derive_operator_round_stats rows inserted.
    ...

def test_sync_replays_still_never_raises(tmp_path):
    replay_ingest.sync_replays(str(tmp_path / "nonexistent"))  # unchanged contract
```

- [ ] **Step 2: Run and verify failure**

Run: `python -m pytest tests/test_replay_ingest.py -v -k progress`
Expected: FAIL — `AttributeError: module ... has no attribute 'sync_replays_with_progress'`

- [ ] **Step 3: Implement.** In `_ingest_one_folder`: add `inserted = 0`, increment inside the `replay_operator_round_stats` insert loop, `return inserted` on the success path, `return 0` on the empty-folder and except paths; update its docstring's return description. Replace `sync_replays` with:

```python
def sync_replays_with_progress(replay_dir_str: Optional[str], progress_cb) -> None:
    """
    Same behavior as sync_replays() but reports cumulative progress through progress_cb,
    which receives {"matches_done", "matches_total", "rounds_ingested"} once after planning
    and once per ingested folder. matches_total counts only "ingest" actions -- first-run
    backlog skips are invisible to progress (they're instant bookkeeping, not work).
    Never raises: ingestion failures AND callback failures are both swallowed, so a broken
    progress consumer can't abort ingestion.
    """
    if not replay_dir_str:
        return

    def _report(done, total, rounds):
        try:
            progress_cb({"matches_done": done, "matches_total": total,
                         "rounds_ingested": rounds})
        except Exception:
            pass

    try:
        folders = scan_match_folders(Path(replay_dir_str))
        if not folders:
            _report(0, 0, 0)
            return

        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM ingested_replays")
            is_first_run = cur.fetchone()[0] == 0

            # Deliberately excludes status='failed' -- a failed folder must be retried on a
            # future launch (network blip, transient error), not permanently skipped the way
            # a successful or backlog-skipped one is.
            cur.execute("SELECT folder_name FROM ingested_replays WHERE status != 'failed'")
            already_seen = {row[0] for row in cur.fetchall()}

            plan = plan_ingestion(folders, already_seen, is_first_run)
            total = sum(1 for item in plan if item["action"] == "ingest")
            done = 0
            rounds = 0
            _report(done, total, rounds)

            for item in plan:
                if item["action"] == "skip_backlog":
                    cur.execute(
                        "INSERT INTO ingested_replays (folder_name, status) VALUES (%s, 'skipped_backlog')",
                        (item["folder"].name,),
                    )
                    conn.commit()
                else:
                    rounds += _ingest_one_folder(conn, item["folder"])
                    done += 1
                    _report(done, total, rounds)
        finally:
            conn.close()
    except Exception as e:
        print(f"[replay ingestion skipped: {e}]")


def sync_replays(replay_dir_str: Optional[str]) -> None:
    """
    Runs on every CLI launch before answer(). Never raises -- any failure is logged and does
    not prevent the caller from proceeding to answer the user's question.
    """
    sync_replays_with_progress(replay_dir_str, lambda p: None)
```

- [ ] **Step 4: Run the full test file**

Run: `python -m pytest tests/test_replay_ingest.py -v`
Expected: ALL PASS (new tests + every pre-existing test untouched and green)

- [ ] **Step 5: Commit**

```bash
git add agent/replay_ingest.py tests/test_replay_ingest.py
git commit -m "feat: progress-reporting replay ingestion core"
```

---

### Task 2: `POST /api/setup` — gamertag + folder validation (`server.py`)

**Files:**
- Modify: `agent/server.py`
- Test: `tests/test_server.py` (append; follow its existing TestClient + monkeypatch style)

**Interfaces:**
- Consumes: `replay_ingest.scan_match_folders(Path) -> List[Path]`, `live_stats.get_live_stats(username, platform, "stats") -> {"rows", "error", ...}`.
- Produces: `POST /api/setup` with body `{"gamertag": str, "replay_dir": str, "platform": str = "uplay"}` returning `{"ok": bool, "errors": {"gamertag": str|None, "replay_dir": str|None}}`. Error copy (verbatim from mockups): `"Gamertag not found on Ubisoft servers"` and `"Folder not found or contains no .rec files"`. This task returns validation only; Task 3 makes the success path start ingestion.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_server.py`):

```python
def test_setup_rejects_bad_folder_and_bad_gamertag(monkeypatch, tmp_path):
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [], "error": "player not found"})
    resp = client.post("/api/setup", json={
        "gamertag": "nosuchplayer", "replay_dir": str(tmp_path / "missing")})
    body = resp.json()
    assert body["ok"] is False
    assert body["errors"]["gamertag"] == "Gamertag not found on Ubisoft servers"
    assert body["errors"]["replay_dir"] == "Folder not found or contains no .rec files"

def test_setup_accepts_valid_inputs(monkeypatch, tmp_path):
    (tmp_path / "Match-2026-01-01").mkdir()
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [{"kd": 1.0}], "error": None})
    resp = client.post("/api/setup", json={
        "gamertag": "greasyjam", "replay_dir": str(tmp_path)})
    body = resp.json()
    assert body == {"ok": True, "errors": {"gamertag": None, "replay_dir": None}}

def test_setup_folder_with_no_match_subfolders_is_invalid(monkeypatch, tmp_path):
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [{"kd": 1.0}], "error": None})
    resp = client.post("/api/setup", json={
        "gamertag": "greasyjam", "replay_dir": str(tmp_path)})
    assert resp.json()["errors"]["replay_dir"] == "Folder not found or contains no .rec files"

def test_setup_never_raises(monkeypatch):
    def boom(u, p, s):
        raise RuntimeError("api down")
    monkeypatch.setattr(server.live_stats, "get_live_stats", boom)
    resp = client.post("/api/setup", json={"gamertag": "x", "replay_dir": ""})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
```

- [ ] **Step 2: Run and verify failure**

Run: `python -m pytest tests/test_server.py -v -k setup`
Expected: FAIL with 404 (route doesn't exist)

- [ ] **Step 3: Implement** in `agent/server.py` (new imports: `from pathlib import Path`, `from typing import Optional`, `from agent import live_stats  # noqa` — match how `server.py` currently imports `agent`; if it does plain `import agent`, use `import live_stats` and `import replay_ingest` the same way):

```python
GAMERTAG_ERROR = "Gamertag not found on Ubisoft servers"
FOLDER_ERROR = "Folder not found or contains no .rec files"


class SetupRequest(BaseModel):
    gamertag: str
    replay_dir: str
    platform: str = "uplay"


@app.post("/api/setup")
def setup(request: SetupRequest) -> dict:
    """Validates both welcome-screen inputs and reports field-level errors together
    (the UI shows them independently). Never raises -- any unexpected failure is
    reported as that field's validation error."""
    errors = {"gamertag": None, "replay_dir": None}

    try:
        if not replay_ingest.scan_match_folders(Path(request.replay_dir)):
            errors["replay_dir"] = FOLDER_ERROR
    except Exception:
        errors["replay_dir"] = FOLDER_ERROR

    try:
        fetch = live_stats.get_live_stats(request.gamertag, request.platform, "stats")
        if fetch["error"] or not fetch["rows"]:
            errors["gamertag"] = GAMERTAG_ERROR
    except Exception:
        errors["gamertag"] = GAMERTAG_ERROR

    return {"ok": not any(errors.values()), "errors": errors}
```

Known simplification (document in the docstring if room): a transient r6data outage also renders as "not found" — acceptable for a personal local tool; the user just retries.

- [ ] **Step 4: Run tests**

Run: `python -m pytest tests/test_server.py -v`
Expected: ALL PASS

- [ ] **Step 5: Commit**

```bash
git add agent/server.py tests/test_server.py
git commit -m "feat: /api/setup validation endpoint"
```

---

### Task 3: Background ingestion + `GET /api/ingest-status` (`server.py`)

**Files:**
- Modify: `agent/server.py`
- Test: `tests/test_server.py` (append)

**Interfaces:**
- Consumes: Task 1's `sync_replays_with_progress(replay_dir_str, progress_cb)`; Task 2's `/api/setup`.
- Produces: `GET /api/ingest-status` → `{"state": "idle"|"running"|"done"|"error", "matches_done": int, "matches_total": int, "rounds_ingested": int}`. A successful `/api/setup` starts one daemon thread running ingestion (a second setup while one is running does not start another). CORS `allow_methods` gains `"GET"`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_ingest_status_starts_idle():
    server._reset_ingest_state_for_tests()
    assert client.get("/api/ingest-status").json() == {
        "state": "idle", "matches_done": 0, "matches_total": 0, "rounds_ingested": 0}

def test_setup_success_runs_ingestion_and_reaches_done(monkeypatch, tmp_path):
    server._reset_ingest_state_for_tests()
    (tmp_path / "Match-2026-01-01").mkdir()
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [{"kd": 1.0}], "error": None})

    def fake_sync(replay_dir, cb):
        cb({"matches_done": 0, "matches_total": 2, "rounds_ingested": 0})
        cb({"matches_done": 2, "matches_total": 2, "rounds_ingested": 9})
    monkeypatch.setattr(server.replay_ingest, "sync_replays_with_progress", fake_sync)

    assert client.post("/api/setup", json={
        "gamertag": "greasyjam", "replay_dir": str(tmp_path)}).json()["ok"] is True

    deadline = time.time() + 5
    while time.time() < deadline:
        body = client.get("/api/ingest-status").json()
        if body["state"] == "done":
            break
        time.sleep(0.05)
    assert body == {"state": "done", "matches_done": 2,
                    "matches_total": 2, "rounds_ingested": 9}

def test_second_setup_while_running_does_not_start_second_thread(monkeypatch, tmp_path):
    server._reset_ingest_state_for_tests()
    (tmp_path / "Match-2026-01-01").mkdir()
    monkeypatch.setattr(server.live_stats, "get_live_stats",
                        lambda u, p, s: {"rows": [{"kd": 1.0}], "error": None})
    started = []
    release = threading.Event()

    def slow_sync(replay_dir, cb):
        started.append(1)
        release.wait(timeout=5)
    monkeypatch.setattr(server.replay_ingest, "sync_replays_with_progress", slow_sync)

    client.post("/api/setup", json={"gamertag": "g", "replay_dir": str(tmp_path)})
    client.post("/api/setup", json={"gamertag": "g", "replay_dir": str(tmp_path)})
    release.set()
    time.sleep(0.2)
    assert len(started) == 1
```

- [ ] **Step 2: Run and verify failure**

Run: `python -m pytest tests/test_server.py -v -k ingest`
Expected: FAIL (no `_reset_ingest_state_for_tests`, 404 on `/api/ingest-status`)

- [ ] **Step 3: Implement** (add `import threading` to server.py):

```python
_INGEST_LOCK = threading.Lock()
_INGEST_STATE = {"state": "idle", "matches_done": 0, "matches_total": 0,
                 "rounds_ingested": 0}


def _reset_ingest_state_for_tests() -> None:
    with _INGEST_LOCK:
        _INGEST_STATE.update(state="idle", matches_done=0, matches_total=0,
                             rounds_ingested=0)


def _run_ingestion(replay_dir: str) -> None:
    def cb(progress: dict) -> None:
        with _INGEST_LOCK:
            _INGEST_STATE.update(progress)

    # sync_replays_with_progress never raises by contract, but the documented
    # "error" state must be reachable: if that contract is ever violated, the
    # thread must not die leaving the state stuck at "running" forever.
    try:
        replay_ingest.sync_replays_with_progress(replay_dir, cb)
    except Exception:
        with _INGEST_LOCK:
            _INGEST_STATE["state"] = "error"
        return
    with _INGEST_LOCK:
        _INGEST_STATE["state"] = "done"


@app.get("/api/ingest-status")
def ingest_status() -> dict:
    with _INGEST_LOCK:
        return dict(_INGEST_STATE)
```

In `setup()`, on the `ok` path before returning:

```python
    if not any(errors.values()):
        with _INGEST_LOCK:
            already_running = _INGEST_STATE["state"] == "running"
            if not already_running:
                _INGEST_STATE.update(state="running", matches_done=0,
                                     matches_total=0, rounds_ingested=0)
        if not already_running:
            threading.Thread(target=_run_ingestion, args=(request.replay_dir,),
                             daemon=True).start()
```

And widen CORS: `allow_methods=["GET", "POST"]`.

- [ ] **Step 4: Run tests**

Run: `python -m pytest tests/test_server.py -v`
Expected: ALL PASS

- [ ] **Step 5: Commit**

```bash
git add agent/server.py tests/test_server.py
git commit -m "feat: background replay ingestion with polled /api/ingest-status"
```

---

### Task 4: `default_username` threading (`agent.py` + `server.py`)

**Files:**
- Modify: `agent/agent.py` (`answer()`, ~line 563), `agent/server.py` (`AskRequest`, `ask()`)
- Test: `tests/test_agent_default_username.py` (new), `tests/test_server.py` (append one test)

**Interfaces:**
- Consumes: `classify_intent(question)` (untouched — the router already deliberately returns `usernames: []` for first-person questions naming no player).
- Produces: `answer(question, verbose=False, max_retries=2, narrate=True, default_username=None)`. When `intent == "live_player"`, `usernames` is empty, and `default_username` is set, the classification's `usernames` becomes `[default_username]` before dispatch. `AskRequest` gains `gamertag: Optional[str] = None`, passed through as `default_username`.

- [ ] **Step 1: Write the failing tests** (`tests/test_agent_default_username.py`; mirror the monkeypatch style of `tests/test_agent_match_history.py`):

```python
import agent


def test_default_username_backfills_empty_live_classification(monkeypatch):
    monkeypatch.setattr(agent, "classify_intent", lambda q: {
        "intent": "live_player", "usernames": [], "platform": None,
        "stat_type": "stats"})
    captured = {}

    def fake_answer_live(question, classification):
        captured.update(classification)
        return {"sql": None, "rows": [], "error": "x", "retries": 0, "source": "live"}
    monkeypatch.setattr(agent, "answer_live", fake_answer_live)

    agent.answer("how am I doing?", narrate=False, default_username="greasyjam")
    assert captured["usernames"] == ["greasyjam"]


def test_default_username_never_overrides_an_explicit_name(monkeypatch):
    monkeypatch.setattr(agent, "classify_intent", lambda q: {
        "intent": "live_player", "usernames": ["someoneelse"], "platform": None,
        "stat_type": "stats"})
    captured = {}

    def fake_answer_live(question, classification):
        captured.update(classification)
        return {"sql": None, "rows": [], "error": "x", "retries": 0, "source": "live"}
    monkeypatch.setattr(agent, "answer_live", fake_answer_live)

    agent.answer("how is someoneelse doing?", narrate=False,
                 default_username="greasyjam")
    assert captured["usernames"] == ["someoneelse"]


def test_default_username_does_not_touch_historical_intent(monkeypatch):
    monkeypatch.setattr(agent, "classify_intent", lambda q: {
        "intent": "historical", "usernames": [], "platform": None, "stat_type": None})
    monkeypatch.setattr(agent, "get_schema_context", lambda q: "schema")
    monkeypatch.setattr(agent, "ask_model", lambda *a, **k: "SELECT 1")
    monkeypatch.setattr(agent, "run_query", lambda sql: [{"one": 1}])

    result = agent.answer("which map has the most rounds?", narrate=False,
                          default_username="greasyjam")
    assert result["source"] == "sql"
```

- [ ] **Step 2: Run and verify failure**

Run: `python -m pytest tests/test_agent_default_username.py -v`
Expected: FAIL — `TypeError: answer() got an unexpected keyword argument 'default_username'`

- [ ] **Step 3: Implement.** In `answer()`: add `default_username: Optional[str] = None` to the signature, document it in the docstring ("the chat UI's signed-in gamertag; only consulted when a live_player question names nobody — deterministic backfill, no prompt changes"), and insert immediately after `classification = classify_intent(question)`:

```python
    if (
        classification["intent"] == "live_player"
        and not classification.get("usernames")
        and default_username
    ):
        classification["usernames"] = [default_username]
```

In `server.py`: add `gamertag: Optional[str] = None` to `AskRequest` and change the `ask()` call to `agent.answer(resolved_question, default_username=request.gamertag)`. Append to `tests/test_server.py` a test that monkeypatches `agent.answer` to capture kwargs and asserts `default_username == "greasyjam"` when the request includes `"gamertag": "greasyjam"`.

- [ ] **Step 4: Run the whole backend suite**

Run: `python -m pytest tests/ -v`
Expected: ALL PASS

- [ ] **Step 5: Commit**

```bash
git add agent/agent.py agent/server.py tests/test_agent_default_username.py tests/test_server.py
git commit -m "feat: backfill live-player questions with the chat UI's gamertag"
```

---

### Task 5: Frontend foundation — fonts, tokens, theme state, vitest

**Files:**
- Modify: `frontend/package.json`, `frontend/src/main.jsx`
- Create: `frontend/src/theme.css`, `frontend/src/theme.js`
- Test: `frontend/src/theme.test.js`

**Interfaces:**
- Produces: `theme.css` defining every Global Constraints token under `:root[data-theme="dark"]` and `:root[data-theme="light"]` plus base element styles. `theme.js` exporting `getInitialTheme(stored) -> "dark"|"light"` and `applyTheme(theme)` (sets `document.documentElement.dataset.theme` and persists to `localStorage["sc-theme"]`). Later tasks style exclusively via `var(--token)` — no hex literals in components.

- [ ] **Step 1: Install deps** (from `frontend/`):

Run: `npm install @fontsource/rajdhani @fontsource/inter @fontsource/jetbrains-mono` then `npm install -D vitest`
Add to `package.json` scripts: `"test": "vitest run"`.

- [ ] **Step 2: Write the failing test** (`frontend/src/theme.test.js` — pure logic only, node environment, no jsdom):

```js
import { describe, it, expect } from 'vitest'
import { getInitialTheme } from './theme.js'

describe('getInitialTheme', () => {
  it('defaults to dark when nothing is stored', () => {
    expect(getInitialTheme(null)).toBe('dark')
  })
  it('honors a stored light preference', () => {
    expect(getInitialTheme('light')).toBe('light')
  })
  it('falls back to dark on garbage', () => {
    expect(getInitialTheme('neon')).toBe('dark')
  })
})
```

- [ ] **Step 3: Run and verify failure**

Run: `npm test`
Expected: FAIL — cannot resolve `./theme.js`

- [ ] **Step 4: Implement `theme.js`:**

```js
// Dark is the flagship look; anything unrecognized falls back to it.
export function getInitialTheme(stored) {
  return stored === 'light' ? 'light' : 'dark'
}

export function applyTheme(theme) {
  document.documentElement.dataset.theme = theme
  localStorage.setItem('sc-theme', theme)
}
```

- [ ] **Step 5: Implement `theme.css`** — font imports, both token blocks (exact values from the Global Constraints table), and base styles:

```css
@import '@fontsource/rajdhani/600.css';
@import '@fontsource/rajdhani/700.css';
@import '@fontsource/inter/400.css';
@import '@fontsource/inter/700.css';
@import '@fontsource/jetbrains-mono/400.css';

:root[data-theme='dark'] {
  --bg: #121417; --panel: #1b1f24; --inset: #14171b; --border: #2a3038;
  --text: #e8eaed; --text-dim: #9aa3ad;
  --accent: #f2a33c; --accent-contrast: #121417;
  --error: #e5484d; --chart-2: #5b8db8;
  --bubble-user: #2e2517; --bubble-user-border: #4d3d21;
}

:root[data-theme='light'] {
  --bg: #ffffff; --panel: #f7f8fa; --inset: #ffffff; --border: #e3e6ea;
  --text: #1a1d21; --text-dim: #5c6672;
  --accent: #d97e06; --accent-contrast: #121417;
  --error: #c93438; --chart-2: #3f6e99;
  --bubble-user: #fbf3e6; --bubble-user-border: #ebd9bc;
}

* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: 'Inter', sans-serif;
  font-size: 14px;
}
.rajdhani { font-family: 'Rajdhani', sans-serif; text-transform: uppercase; }
.mono { font-family: 'JetBrains Mono', monospace; }
input, button { font: inherit; color: inherit; }
```

Update `main.jsx` to `import './theme.css'` and call `applyTheme(getInitialTheme(localStorage.getItem('sc-theme')))` before rendering.

- [ ] **Step 6: Verify**

Run: `npm test` — PASS. Run: `npm run build` — succeeds.

- [ ] **Step 7: Commit**

```bash
git add frontend/package.json frontend/package-lock.json frontend/src/theme.css frontend/src/theme.js frontend/src/theme.test.js frontend/src/main.jsx
git commit -m "feat: theme tokens, fonts, and theme persistence"
```

---

### Task 6: API client module (`frontend/src/api.js`)

**Files:**
- Create: `frontend/src/api.js`

**Interfaces:**
- Consumes: Tasks 2–4's endpoints.
- Produces (thin IO wrappers — no unit tests per Global Constraints; verified in Tasks 7–9 usage and the final smoke test):

```js
const BASE = 'http://localhost:8000'

export async function postSetup(gamertag, replayDir) {
  const res = await fetch(`${BASE}/api/setup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ gamertag, replay_dir: replayDir }),
  })
  return res.json() // {ok, errors: {gamertag, replay_dir}}
}

export async function getIngestStatus() {
  const res = await fetch(`${BASE}/api/ingest-status`)
  return res.json() // {state, matches_done, matches_total, rounds_ingested}
}

export async function postAsk(question, history, gamertag) {
  const res = await fetch(`${BASE}/api/ask`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, history, gamertag }),
  })
  return res.json() // the full answer() result dict
}
```

- [ ] **Step 1: Create the file exactly as above.**
- [ ] **Step 2: Verify** — `npm run build` succeeds.
- [ ] **Step 3: Commit**

```bash
git add frontend/src/api.js
git commit -m "feat: frontend API client for setup, ingest-status, and ask"
```

---

### Task 7: Viz spec mapper (`frontend/src/vizspec.js`) — pure logic, full TDD

**Files:**
- Create: `frontend/src/vizspec.js`
- Test: `frontend/src/vizspec.test.js`

**Interfaces:**
- Consumes: the `answer()` result dict shapes (documented in `agent/agent.py`): evaluation results carry `scores` (single flat `{components: {name: {value, weight, tier}}, total, operator, side, low_sample}` or dual `{attacker: flat|null, defender: flat|null}`); sql/live/replay results carry `rows: [{col: val}]`.
- Produces: `answerToVizSpec(question, result) -> spec|null` where spec is:

```
{
  title: string,                       // 'VISUALS — “…”' header text
  cards: [
    { kind: 'radar',  title: string, total: number, axes: [{label, value}] },
    { kind: 'gauges', tiles: [{label, value}] },
    { kind: 'bars',   title: string, rows: [{label, value, display}] },
    { kind: 'table',  title: string, columns: [string], rows: [[cell]] },
  ]
}
```

Mapping rules (all deterministic, no LLM):
1. `result.error` truthy, or `source === 'out_of_scope'` → `null`.
2. `title` is always `VISUALS — “${question.toUpperCase()}”` truncated to 60 chars with `…`.
3. Evaluation (`result.scores` truthy): each flat score object becomes a radar card — axes from `components` entries in insertion order, `label` = key upper-cased with `_` → space (`WIN RATE`, `ENTRY SUCCESS RATE`, `KD`, `SURVIVAL RATE`, `CLUTCH RATE`, `HEADSHOT PERCENT`), `value` clamped to [0, 100]; `total` = `scores.total`; radar title = `IMPACT SCORE — ${operator.toUpperCase()}`. A single flat score also gets a gauges card (same label/value pairs). Dual shape: one radar card per non-null side, titled `IMPACT SCORE — ATTACK: ${op}` / `IMPACT SCORE — DEFENSE: ${op}`, and no gauges card.
4. Rows (`result.rows` non-empty): always a table card — `title: 'RESULT DATA'`, `columns` = keys of the first row (max 6), `rows` = first 8 rows' values stringified (`null` → `'—'`). Additionally a bars card when: 2–12 rows, and the first row has at least one all-strings key (the label column) and at least one all-numbers key whose values aren't all identical (the value column). Bars sorted descending; `display` = `String(value)`; bar card title = value key upper-cased, `_` → space.
5. Anything else (empty rows, scores null) → `null`. (The panel keeps showing the previous spec; App handles that.)

- [ ] **Step 1: Write the failing tests** (`vizspec.test.js`) covering every rule:

```js
import { describe, it, expect } from 'vitest'
import { answerToVizSpec } from './vizspec.js'

const flatScore = {
  operator: 'Ace', side: 'Attacker', total: 72.5, low_sample: false,
  components: {
    win_rate: { value: 61.0, weight: 30, tier: 'gold' },
    kd: { value: 70.0, weight: 25, tier: null },
    survival_rate: { value: 55.0, weight: 20, tier: null },
  },
  excluded_components: ['clutch_rate'],
}

describe('answerToVizSpec', () => {
  it('returns null on errors and out_of_scope', () => {
    expect(answerToVizSpec('q', { error: 'nope', rows: [] })).toBeNull()
    expect(answerToVizSpec('q', { source: 'out_of_scope', rows: [], error: 'x' })).toBeNull()
  })

  it('maps a single evaluation to radar + gauges', () => {
    const spec = answerToVizSpec('rate my Ace', {
      scores: flatScore, explanation: 'x', error: null, source: 'live' })
    expect(spec.title).toBe('VISUALS — “RATE MY ACE”')
    expect(spec.cards[0]).toMatchObject({
      kind: 'radar', title: 'IMPACT SCORE — ACE', total: 72.5 })
    expect(spec.cards[0].axes[0]).toEqual({ label: 'WIN RATE', value: 61.0 })
    expect(spec.cards[1].kind).toBe('gauges')
    expect(spec.cards[1].tiles).toHaveLength(3)
  })

  it('maps a dual evaluation to two radars and no gauges', () => {
    const spec = answerToVizSpec('best ops?', {
      scores: { attacker: flatScore, defender: null },
      explanation: 'x', error: null, source: 'live' })
    expect(spec.cards).toHaveLength(1)
    expect(spec.cards[0].title).toBe('IMPACT SCORE — ATTACK: ACE')
  })

  it('maps label+numeric rows to table plus sorted bars', () => {
    const rows = [
      { operator: 'Mute', win_rate: 41 },
      { operator: 'Ace', win_rate: 61 },
      { operator: 'Thorn', win_rate: 58 },
    ]
    const spec = answerToVizSpec('win rates?', { rows, error: null, source: 'sql' })
    const bars = spec.cards.find((c) => c.kind === 'bars')
    expect(bars.title).toBe('WIN RATE')
    expect(bars.rows[0]).toEqual({ label: 'Ace', value: 61, display: '61' })
    expect(spec.cards.find((c) => c.kind === 'table').rows).toHaveLength(3)
  })

  it('gives table only when no numeric column varies', () => {
    const rows = [{ name: 'Ash', side: 'Attacker' }, { name: 'Mute', side: 'Defender' }]
    const spec = answerToVizSpec('sides?', { rows, error: null, source: 'sql' })
    expect(spec.cards.map((c) => c.kind)).toEqual(['table'])
  })

  it('truncates long questions to 60 chars in the title', () => {
    const q = 'x'.repeat(80)
    const spec = answerToVizSpec(q, { rows: [{ a: 1 }, { a: 2 }], error: null, source: 'sql' })
    expect(spec.title.length).toBeLessThanOrEqual('VISUALS — “”'.length + 61)
    expect(spec.title.endsWith('…”')).toBe(true)
  })

  it('returns null for empty rows with no scores', () => {
    expect(answerToVizSpec('q', { rows: [], error: null, source: 'sql' })).toBeNull()
  })
})
```

- [ ] **Step 2: Run and verify failure** — `npm test` → cannot resolve `./vizspec.js`.

- [ ] **Step 3: Implement `vizspec.js`:**

```js
const MAX_TITLE = 60
const MAX_TABLE_COLS = 6
const MAX_TABLE_ROWS = 8

function prettyLabel(key) {
  return key.replaceAll('_', ' ').toUpperCase()
}

function clamp(n) {
  return Math.min(100, Math.max(0, n))
}

function radarCard(flat, title) {
  return {
    kind: 'radar',
    title,
    total: flat.total,
    axes: Object.entries(flat.components).map(([key, c]) => ({
      label: prettyLabel(key),
      value: clamp(c.value),
    })),
  }
}

function evaluationCards(scores) {
  if (scores.components) {
    const radar = radarCard(scores, `IMPACT SCORE — ${scores.operator.toUpperCase()}`)
    return [radar, { kind: 'gauges', tiles: radar.axes.map((a) => ({ ...a })) }]
  }
  const cards = []
  if (scores.attacker) {
    cards.push(radarCard(scores.attacker,
      `IMPACT SCORE — ATTACK: ${scores.attacker.operator.toUpperCase()}`))
  }
  if (scores.defender) {
    cards.push(radarCard(scores.defender,
      `IMPACT SCORE — DEFENSE: ${scores.defender.operator.toUpperCase()}`))
  }
  return cards
}

function findColumn(rows, predicate) {
  return Object.keys(rows[0]).find((key) => rows.every((r) => predicate(r[key])))
}

function rowCards(rows) {
  const columns = Object.keys(rows[0]).slice(0, MAX_TABLE_COLS)
  const cards = []

  if (rows.length >= 2 && rows.length <= 12) {
    const labelKey = findColumn(rows, (v) => typeof v === 'string')
    const valueKey = Object.keys(rows[0]).find(
      (key) =>
        rows.every((r) => typeof r[key] === 'number') &&
        new Set(rows.map((r) => r[key])).size > 1,
    )
    if (labelKey && valueKey) {
      cards.push({
        kind: 'bars',
        title: prettyLabel(valueKey),
        rows: rows
          .map((r) => ({ label: r[labelKey], value: r[valueKey], display: String(r[valueKey]) }))
          .sort((a, b) => b.value - a.value),
      })
    }
  }

  cards.push({
    kind: 'table',
    title: 'RESULT DATA',
    columns,
    rows: rows.slice(0, MAX_TABLE_ROWS).map((r) =>
      columns.map((c) => (r[c] === null || r[c] === undefined ? '—' : String(r[c]))),
    ),
  })
  return cards
}

export function answerToVizSpec(question, result) {
  if (result.error || result.source === 'out_of_scope') return null

  let cards = []
  if (result.scores) {
    cards = evaluationCards(result.scores)
  } else if (Array.isArray(result.rows) && result.rows.length > 0) {
    cards = rowCards(result.rows)
  }
  if (cards.length === 0) return null

  let q = question.toUpperCase()
  if (q.length > MAX_TITLE) q = `${q.slice(0, MAX_TITLE - 1)}…`
  return { title: `VISUALS — “${q}”`, cards }
}
```

- [ ] **Step 4: Run tests** — `npm test` → ALL PASS. Adjust the truncation test expectation to the implementation if off-by-one (the rule that matters: ≤60 visible chars + ellipsis).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/vizspec.js frontend/src/vizspec.test.js
git commit -m "feat: deterministic answer-to-viz-spec mapper"
```

---

### Task 8: Welcome flow — card, validation errors, scanning state, App state machine

**Files:**
- Create: `frontend/src/components/WelcomeCard.jsx`, `frontend/src/app.css`
- Modify: `frontend/src/App.jsx` (full rewrite begins here)

**Interfaces:**
- Consumes: `postSetup`, `getIngestStatus` from `api.js`; tokens from `theme.css`.
- Produces: `<WelcomeCard defaults={{gamertag, replayDir}} onStarted={(profile) => …} />` — owns input state, field errors, and the scanning phase (polls `getIngestStatus` every 750 ms after a successful setup; calls `onStarted({gamertag, replayDir})` when status reaches `done`/`error`, or immediately when `done` with `matches_total === 0`). `App.jsx` holds `profile` (persisted to `localStorage['sc-profile']` as JSON), renders WelcomeCard when `profile === null`, and a `<main>` placeholder ("chat goes here") when set — Tasks 9–11 fill it in. Prefill inputs from a previously stored profile.

**Design (exact, from frames 01–03):** full-viewport `--bg` background, centered 460px card: `--panel` bg, 1px `--border`, 6px radius, 48px padding, 28px vertical gap. Wordmark row: 6×30px `--accent` tick, "SIEGE" (Rajdhani 700 34px, tracking 2px, `--accent`), "COACH" (same, `--text`), 10px gaps; tagline below (Inter 14px `--text-dim`): `Your personal Rainbow Six Siege analytics coach`. Each input group: label (Rajdhani 600 13px tracking 1.5px `--text-dim`) — `GAMERTAG` / `REPLAY FOLDER` — then a field (`--inset` bg, 1px `--border`, 4px radius, 14px/12px padding; gamertag placeholder `e.g. greasyjam` Inter 14px; folder placeholder `C:\Users\you\Documents\R6\replays` JetBrains Mono 13px). Error state: field border `--error`, message below (Inter 12px `--error`) with the Task 2 copy. Button: full-width, `--accent` bg, `--accent-contrast` text, Rajdhani 700 17px tracking 2px, 14px padding, 4px radius: `START COACHING`. Scanning state (replaces the two inputs + button): label `SCANNING REPLAYS…` (Rajdhani 600 13px tracking 1.5px `--text`), a 6px-tall `--inset` track with `--accent` fill (width `matches_done/matches_total`, or 30% indeterminate pulse when total is 0/unknown), and a JetBrains Mono 11px `--text-dim` line: `{rounds_ingested} rounds ingested · match {matches_done} of {matches_total}`.

- [ ] **Step 1: Implement `WelcomeCard.jsx`:**

```jsx
import { useEffect, useRef, useState } from 'react'
import { postSetup, getIngestStatus } from '../api.js'

const POLL_MS = 750

export default function WelcomeCard({ defaults, onStarted }) {
  const [gamertag, setGamertag] = useState(defaults?.gamertag ?? '')
  const [replayDir, setReplayDir] = useState(defaults?.replayDir ?? '')
  const [errors, setErrors] = useState({ gamertag: null, replay_dir: null })
  const [phase, setPhase] = useState('idle') // 'idle' | 'submitting' | 'scanning'
  const [scan, setScan] = useState(null)
  const pollRef = useRef(null)
  // Guards the async poll ticks: setInterval keeps firing while a slow tick's
  // await is in flight, so without this two ticks could both see state==='done'
  // and fire onStarted twice (or setScan after unmount).
  const finishedRef = useRef(false)

  useEffect(() => {
    finishedRef.current = false // StrictMode remount reuses the fiber: un-poison the guard
    return () => {
      finishedRef.current = true
      clearInterval(pollRef.current)
    }
  }, [])

  async function handleSubmit(e) {
    e.preventDefault()
    if (phase !== 'idle') return
    setPhase('submitting')
    try {
      const result = await postSetup(gamertag.trim(), replayDir.trim())
      if (!result.ok) {
        setErrors(result.errors)
        setPhase('idle')
        return
      }
      setErrors({ gamertag: null, replay_dir: null })
      setPhase('scanning')
      pollRef.current = setInterval(async () => {
        let status
        try {
          status = await getIngestStatus()
        } catch {
          return // transient failure: next tick retries
        }
        if (finishedRef.current) return
        setScan(status)
        if (status.state === 'done' || status.state === 'error') {
          finishedRef.current = true
          clearInterval(pollRef.current)
          onStarted({ gamertag: gamertag.trim(), replayDir: replayDir.trim() })
        }
      }, POLL_MS)
    } catch {
      setErrors({ gamertag: null, replay_dir: 'Could not reach the Siege Coach server.' })
      setPhase('idle')
    }
  }

  const pct = scan && scan.matches_total > 0
    ? Math.round((scan.matches_done / scan.matches_total) * 100)
    : null

  return (
    <div className="welcome-screen">
      <form className="welcome-card" onSubmit={handleSubmit}>
        <div className="wordmark">
          <div className="word-row">
            <span className="tick" />
            <span className="rajdhani word-accent">Siege</span>
            <span className="rajdhani word-plain">Coach</span>
          </div>
          <p className="tagline">Your personal Rainbow Six Siege analytics coach</p>
        </div>

        {phase !== 'scanning' ? (
          <>
            <label className="input-group">
              <span className="rajdhani field-label">Gamertag</span>
              <input
                className={errors.gamertag ? 'field field-error' : 'field'}
                value={gamertag}
                onChange={(e) => setGamertag(e.target.value)}
                placeholder="e.g. greasyjam"
              />
              {errors.gamertag && <span className="error-text">{errors.gamertag}</span>}
            </label>
            <label className="input-group">
              <span className="rajdhani field-label">Replay folder</span>
              <input
                className={errors.replay_dir ? 'field mono field-error' : 'field mono'}
                value={replayDir}
                onChange={(e) => setReplayDir(e.target.value)}
                placeholder="C:\Users\you\Documents\R6\replays"
              />
              {errors.replay_dir && <span className="error-text">{errors.replay_dir}</span>}
            </label>
            <button className="rajdhani btn-start" type="submit" disabled={phase !== 'idle'}>
              Start coaching
            </button>
          </>
        ) : (
          <div className="scanning">
            <span className="rajdhani scanning-label">Scanning replays…</span>
            <div className="progress-track">
              <div
                className={pct === null ? 'progress-fill indeterminate' : 'progress-fill'}
                style={pct === null ? undefined : { width: `${pct}%` }}
              />
            </div>
            <span className="mono scanning-count">
              {scan
                ? `${scan.rounds_ingested} rounds ingested · match ${scan.matches_done} of ${scan.matches_total}`
                : 'Starting…'}
            </span>
          </div>
        )}
      </form>
    </div>
  )
}
```

- [ ] **Step 2: Create `app.css`** with the welcome styles (exact values from the Design paragraph — `.welcome-screen` is a full-viewport flex-center on `--bg`; `.welcome-card` 460px, `--panel`, 48px padding, 28px gap, 6px radius, 1px `--border`; `.tick` 6×30px `--accent`; `.word-accent` color `--accent` and `.word-plain` color `--text`, both 34px/700/tracking 2px; `.field` full-width `--inset`/1px `--border`/4px radius/14px 12px padding; `.field-error` border-color `--error`; `.error-text` 12px `--error`; `.btn-start` full-width `--accent` bg `--accent-contrast` text 17px/700/tracking 2px 14px padding, `cursor: pointer`; `.progress-track` 6px `--inset` full-width; `.progress-fill` height 100% `--accent`; `.indeterminate` uses a 1.2s CSS keyframe sliding a 30%-wide fill; `.scanning-count` 11px `--text-dim`). Import `./app.css` from `App.jsx`.

- [ ] **Step 3: Rewrite `App.jsx`** as the state machine shell:

```jsx
import { useState } from 'react'
import WelcomeCard from './components/WelcomeCard.jsx'
import './app.css'

function loadProfile() {
  try {
    return JSON.parse(localStorage.getItem('sc-profile'))
  } catch {
    return null
  }
}

export default function App() {
  const [profile, setProfile] = useState(loadProfile)

  function handleStarted(p) {
    localStorage.setItem('sc-profile', JSON.stringify(p))
    setProfile(p)
  }

  if (!profile) {
    // Stored defaults still prefill the form after a sign-out/return visit.
    return <WelcomeCard defaults={loadProfile()} onStarted={handleStarted} />
  }
  return <main>chat goes here</main>
}
```

Note: on a return visit a stored profile skips the welcome screen entirely (replays were already synced last session; the CLI path re-syncs on its own launches). Give the top bar in Task 9 a way back (clicking the brand clears the profile) so re-scanning is always reachable.

- [ ] **Step 4: Verify** — `npm test` (still green), `npm run build` (succeeds). Manual check possible but the full smoke test happens in Task 12.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/WelcomeCard.jsx frontend/src/app.css frontend/src/App.jsx
git commit -m "feat: welcome flow with validation errors and scanning progress"
```

---

### Task 9: Top bar + centered empty-chat state

**Files:**
- Create: `frontend/src/components/TopBar.jsx`, `frontend/src/components/CenteredPrompt.jsx`
- Modify: `frontend/src/App.jsx`, `frontend/src/app.css`

**Interfaces:**
- Consumes: `theme.js` (`applyTheme`), profile from Task 8.
- Produces: `<TopBar theme onToggleTheme onBrandClick />` and `<CenteredPrompt gamertag onSubmit={(question) => …} />`. App gains `theme` state and a `submitQuestion(question)` stub that Task 10 completes (for now it may `console.log`).

**Design (frame 04):** Top bar 65px, `--bg`, 1px bottom `--border`: left, a 4×18px `--accent` tick + `SIEGE COACH` (Rajdhani 600 19px tracking 1.5px); right, a segmented theme toggle (pill container `--panel` + 1px `--border`, 4px radius; two segments `DARK`/`LIGHT`, Rajdhani 600 11px tracking 1px; active segment `--inset` bg + `--text`, inactive `--text-dim`, 10px/4px padding). Centered content: greeting `WHAT DO YOU WANT TO KNOW, {GAMERTAG}?` (Rajdhani 700 30px tracking 1.5px, gamertag rendered in `--accent`), below it a 720px prompt box (`--panel`, 1px `--border`, 6px radius, 60px tall: transparent input with placeholder `Ask about your performance, operators, maps…`, and a 40px square `--accent` send button with a `→`), below that a row of 4 chips (`--panel` bg, 1px `--border`, 16px radius — pill-shaped, Inter 12px `--text-dim`, 14px/8px padding, hover: border `--accent`): `How did I perform last match?` · `What's my best operator?` · `Where do I die most on Clubhouse?` · `Am I improving?`. Clicking a chip submits it as a question.

- [ ] **Step 1: Implement `TopBar.jsx`:**

```jsx
export default function TopBar({ theme, onToggleTheme, onBrandClick }) {
  return (
    <header className="topbar">
      <button className="brand" onClick={onBrandClick} title="Back to setup">
        <span className="brand-tick" />
        <span className="rajdhani brand-text">Siege Coach</span>
      </button>
      <div className="theme-toggle">
        {['dark', 'light'].map((t) => (
          <button
            key={t}
            className={`rajdhani seg ${theme === t ? 'seg-active' : ''}`}
            onClick={() => theme !== t && onToggleTheme()}
          >
            {t}
          </button>
        ))}
      </div>
    </header>
  )
}
```

- [ ] **Step 2: Implement `CenteredPrompt.jsx`** (own `input` state; `PromptBox` markup inlined — Task 10 extracts a shared component):

```jsx
import { useState } from 'react'

const CHIPS = [
  'How did I perform last match?',
  "What's my best operator?",
  'Where do I die most on Clubhouse?',
  'Am I improving?',
]

export default function CenteredPrompt({ gamertag, onSubmit }) {
  const [input, setInput] = useState('')

  function submit(question) {
    const q = question.trim()
    if (q) onSubmit(q)
  }

  return (
    <div className="center-content">
      <h1 className="rajdhani greeting">
        What do you want to know, <span className="greeting-name">{gamertag}</span>?
      </h1>
      <form
        className="prompt-box prompt-box-lg"
        onSubmit={(e) => { e.preventDefault(); submit(input) }}
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask about your performance, operators, maps…"
          autoFocus
        />
        <button className="send-btn" type="submit">→</button>
      </form>
      <div className="chips">
        {CHIPS.map((c) => (
          <button key={c} className="chip" onClick={() => submit(c)}>{c}</button>
        ))}
      </div>
    </div>
  )
}
```

- [ ] **Step 3: Wire into `App.jsx`** — add theme state and the chat shell:

```jsx
import { useState } from 'react'
import { applyTheme, getInitialTheme } from './theme.js'
import WelcomeCard from './components/WelcomeCard.jsx'
import TopBar from './components/TopBar.jsx'
import CenteredPrompt from './components/CenteredPrompt.jsx'
import './app.css'

export default function App() {
  const [profile, setProfile] = useState(loadProfile)
  const [theme, setTheme] = useState(getInitialTheme(localStorage.getItem('sc-theme')))
  const [messages, setMessages] = useState([])

  function toggleTheme() {
    const next = theme === 'dark' ? 'light' : 'dark'
    applyTheme(next)
    setTheme(next)
  }

  function submitQuestion(question) {
    console.log('TODO Task 10:', question)
  }

  function handleBrandClick() {
    localStorage.removeItem('sc-profile')
    setProfile(null)
    setMessages([])
  }
  // …welcome branch unchanged; the chat branch becomes:
  return (
    <div className="app-shell">
      <TopBar theme={theme} onToggleTheme={toggleTheme} onBrandClick={handleBrandClick} />
      {messages.length === 0 ? (
        <CenteredPrompt gamertag={profile.gamertag} onSubmit={submitQuestion} />
      ) : (
        <main>split view goes here</main>
      )}
    </div>
  )
}
```

- [ ] **Step 4: Add the CSS** for `.topbar`, `.brand`, `.theme-toggle`, `.seg`, `.center-content`, `.greeting` (`.greeting-name { color: var(--accent) }`), `.prompt-box`, `.send-btn`, `.chips`, `.chip` per the Design paragraph. `.app-shell` is a `100vh` flex column; `.center-content` flex-centers with 28px gaps.

- [ ] **Step 5: Verify** — `npm test`, `npm run build`. Both green.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/components/TopBar.jsx frontend/src/components/CenteredPrompt.jsx frontend/src/App.jsx frontend/src/app.css
git commit -m "feat: top bar with theme toggle and centered empty-chat state"
```

---

### Task 10: Split view — chat column and ask wiring

**Files:**
- Create: `frontend/src/components/ChatColumn.jsx`
- Modify: `frontend/src/App.jsx`, `frontend/src/app.css`

**Interfaces:**
- Consumes: `postAsk(question, history, gamertag)` from `api.js`; the existing answer-rendering precedence from the old App.jsx (preserve exactly): error → `result.error`; `'scores' in result` → `result.explanation || 'No explanation available.'`; `result.narration` → narration; else `JSON.stringify(result.rows)`.
- Produces: `<ChatColumn messages loading onSubmit />` where `messages` is `[{question, answer, result}]`. App's `submitQuestion` becomes real: appends the turn, keeps `{question, answer}` history for the API (the same shape the server's `Turn` model expects), stores the full `result` per message for Task 11's viz panel. Message list auto-scrolls to bottom on update.

**Design (frame 05, chat side):** `.split-body` fills below the top bar: chat column fixed 620px (45%-ish) with 1px right `--border`; viz panel fills the rest (Task 11). Messages area scrolls, 24px padding, 16px gap. User bubble right-aligned: `--bubble-user` bg, 1px `--bubble-user-border`, 6px radius, 16px/12px padding, Inter 14px/1.5. Coach bubble left-aligned: `--panel` bg, 1px `--border`, otherwise identical; max-width 452px both. Loading: a left-aligned coach bubble reading `Coach is thinking…` in `--text-dim`. Input pinned at bottom (24px side padding, 12px top, 20px bottom): same `.prompt-box` styling at 52px with placeholder `Ask a follow-up…` and a 36px send button.

- [ ] **Step 1: Implement `ChatColumn.jsx`:**

```jsx
import { useEffect, useRef, useState } from 'react'

export default function ChatColumn({ messages, loading, onSubmit }) {
  const [input, setInput] = useState('')
  const endRef = useRef(null)

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, loading])

  function handleSubmit(e) {
    e.preventDefault()
    const q = input.trim()
    if (!q || loading) return
    setInput('')
    onSubmit(q)
  }

  return (
    <div className="chat-column">
      <div className="messages">
        {messages.map((m, i) => (
          <div key={i} className="turn">
            <div className="msg msg-user"><div className="bubble bubble-user">{m.question}</div></div>
            {m.answer !== null && (
              <div className="msg msg-coach"><div className="bubble bubble-coach">{m.answer}</div></div>
            )}
          </div>
        ))}
        {loading && (
          <div className="msg msg-coach">
            <div className="bubble bubble-coach thinking">Coach is thinking…</div>
          </div>
        )}
        <div ref={endRef} />
      </div>
      <form className="input-wrap prompt-box" onSubmit={handleSubmit}>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask a follow-up…"
        />
        <button className="send-btn send-btn-sm" type="submit" disabled={loading}>→</button>
      </form>
    </div>
  )
}
```

- [ ] **Step 2: Complete `submitQuestion` in `App.jsx`** (preserving the old `renderAnswer` precedence — bring it over verbatim as a module-level function):

```jsx
function renderAnswer(result) {
  if (result.error) return result.error
  if ('scores' in result) return result.explanation || 'No explanation available.'
  if (result.narration) return result.narration
  return JSON.stringify(result.rows)
}

  const [loading, setLoading] = useState(false)

  async function submitQuestion(question) {
    if (loading) return
    setLoading(true)
    setMessages((prev) => [...prev, { question, answer: null, result: null }])
    const history = messages
      .filter((m) => m.answer !== null)
      .map((m) => ({ question: m.question, answer: m.answer }))
    let answer, result
    try {
      result = await postAsk(question, history, profile.gamertag)
      answer = renderAnswer(result)
    } catch (err) {
      result = null
      answer = `Request failed: ${err.message}`
    }
    setMessages((prev) => {
      const next = [...prev]
      next[next.length - 1] = { question, answer, result }
      return next
    })
    setLoading(false)
  }
```

The chat branch renders the split view once `messages.length > 0`:

```jsx
      <div className="split-body">
        <ChatColumn messages={messages} loading={loading} onSubmit={submitQuestion} />
        <aside className="viz-panel">{/* Task 11 */}</aside>
      </div>
```

- [ ] **Step 3: Add the CSS** (`.split-body` flex row filling remaining height; `.chat-column` 620px flex column; `.messages` `flex: 1; overflow-y: auto`; bubble classes per the Design paragraph; `.viz-panel` `flex: 1; overflow-y: auto; padding: 20px 24px`).

- [ ] **Step 4: Verify** — `npm test`, `npm run build` green.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ChatColumn.jsx frontend/src/App.jsx frontend/src/app.css
git commit -m "feat: split-view chat column wired to /api/ask"
```

---

### Task 11: Viz panel — radar, gauges, bars, table

**Files:**
- Create: `frontend/src/components/charts/radarGeometry.js`, `frontend/src/components/charts/RadarChart.jsx`, `frontend/src/components/charts/GaugeTiles.jsx`, `frontend/src/components/charts/BarRows.jsx`, `frontend/src/components/charts/DataTable.jsx`, `frontend/src/components/VizPanel.jsx`
- Modify: `frontend/src/App.jsx`, `frontend/src/app.css`
- Test: `frontend/src/components/charts/radarGeometry.test.js`

**Interfaces:**
- Consumes: Task 7's spec shape; Task 10's per-message `result`.
- Produces: `<VizPanel spec />` rendering `spec.title` as the panel header and one card per `spec.cards` entry. App derives the displayed spec: the most recent message whose `answerToVizSpec(question, result)` is non-null (so an answer with no visuals keeps the previous panel); when none exists, the panel shows the empty state `ASK SOMETHING TO SEE VISUALS` (Rajdhani 600 13px `--text-dim`, centered). `radarGeometry.js` exports `radarPoints(values, cx, cy, r) -> "x1,y1 x2,y2 …"` (SVG polygon points; N values evenly spaced starting at 12 o'clock, each scaled value/100 × r) and `radarRing(n, cx, cy, r) -> points` (the 100% ring for n axes).

**Design (frames 05–06):** Cards: `--panel` bg, 1px `--border`, 6px radius, 16px/20px padding, 16px gaps, two-per-row grid (`grid-template-columns: 1fr 1fr`; a radar card in a spec with no sibling in its row spans both columns — use `grid-column: 1 / -1` when `cards.length === 1` or for a lone trailing card). Card title: Rajdhani 600 13px tracking 1.2px `--text-dim`, uppercase. Radar card: big total (Rajdhani 700 44px `--accent`) centered under the title, then a 260×230 SVG: 3 concentric polygon rings (stroke `--border`, no fill, radii r, ⅔r, ⅓r), spokes from center to each vertex (stroke `--border`), the value polygon (fill `--accent` at 25% opacity via `fill-opacity`, stroke `--accent` 1.5px), axis labels (Rajdhani 600 11px tracking 1px `--text-dim`, positioned just beyond each 100% vertex with `text-anchor` middle/start/end by side). Gauges: one tile per component in a `repeat(auto-fit, minmax(150px, 1fr))` grid — label (11px `--text-dim`), value (Rajdhani 700 34px `--accent`, rounded to int), 5px track (`--inset`) with `--accent` fill at value%. Bars: rows of label (Rajdhani 600 13px, 64px min-width) + 12px track (`--inset`, 2px radius) + value (JetBrains Mono 12px, 38px); fill width value% of the row max — first (highest) row's fill and value text `--accent`, the rest `--chart-2` fill with `--text-dim` text. Table: JetBrains Mono 12px; header row `--text-dim` 500-weight, body rows `--text` separated by 1px `--border` top borders, 8px vertical padding.

- [ ] **Step 1: Write the failing geometry tests:**

```js
import { describe, it, expect } from 'vitest'
import { radarPoints, radarRing } from './radarGeometry.js'

describe('radarGeometry', () => {
  it('puts the first full-value vertex at 12 o\'clock', () => {
    const pts = radarPoints([100, 100, 100, 100], 100, 100, 80)
    const [x, y] = pts.split(' ')[0].split(',').map(Number)
    expect(x).toBeCloseTo(100)
    expect(y).toBeCloseTo(20)
  })
  it('scales a 50 value to half the radius', () => {
    const pts = radarPoints([50, 100, 100], 100, 100, 80)
    const [, y] = pts.split(' ')[0].split(',').map(Number)
    expect(y).toBeCloseTo(60)
  })
  it('ring returns n vertices', () => {
    expect(radarRing(5, 100, 100, 80).split(' ')).toHaveLength(5)
  })
})
```

- [ ] **Step 2: Run and verify failure** — `npm test` → cannot resolve `./radarGeometry.js`.

- [ ] **Step 3: Implement `radarGeometry.js`:**

```js
function vertex(cx, cy, r, i, n) {
  const angle = -Math.PI / 2 + (2 * Math.PI * i) / n
  return [cx + r * Math.cos(angle), cy + r * Math.sin(angle)]
}

export function radarPoints(values, cx, cy, r) {
  return values
    .map((v, i) => {
      const [x, y] = vertex(cx, cy, (r * v) / 100, i, values.length)
      return `${x},${y}`
    })
    .join(' ')
}

export function radarRing(n, cx, cy, r) {
  return radarPoints(Array(n).fill(100), cx, cy, r)
}
```

- [ ] **Step 4: Run tests** — `npm test` → PASS.

- [ ] **Step 5: Implement the components.** `RadarChart.jsx` (uses `radarRing` at r/⅔r/⅓r, spokes via `<line>` to each 100% vertex, value polygon via `radarPoints`, labels via `vertex`-style math at r+14 — export a `labelPos(i, n, cx, cy, r)` helper from radarGeometry if convenient), `GaugeTiles.jsx`, `BarRows.jsx` (max = `rows[0].value`, fill width `(row.value / max) * 100`%), `DataTable.jsx`, then:

```jsx
import RadarChart from './charts/RadarChart.jsx'
import GaugeTiles from './charts/GaugeTiles.jsx'
import BarRows from './charts/BarRows.jsx'
import DataTable from './charts/DataTable.jsx'

const RENDERERS = {
  radar: RadarChart,
  gauges: GaugeTiles,
  bars: BarRows,
  table: DataTable,
}

export default function VizPanel({ spec }) {
  if (!spec) {
    return (
      <div className="viz-empty rajdhani">Ask something to see visuals</div>
    )
  }
  return (
    <>
      <p className="rajdhani viz-header">{spec.title}</p>
      <div className="viz-grid">
        {spec.cards.map((card, i) => {
          const Renderer = RENDERERS[card.kind]
          const spanBoth = spec.cards.length === 1 ||
            (i === spec.cards.length - 1 && i % 2 === 0)
          return (
            <div key={i} className={`viz-card ${spanBoth ? 'viz-card-wide' : ''}`}>
              {card.title && <p className="rajdhani card-title">{card.title}</p>}
              <Renderer card={card} />
            </div>
          )
        })}
      </div>
    </>
  )
}
```

- [ ] **Step 6: Wire into App** — replace the Task 10 placeholder:

```jsx
import { answerToVizSpec } from './vizspec.js'
import VizPanel from './components/VizPanel.jsx'

  const spec = [...messages]
    .reverse()
    .map((m) => (m.result ? answerToVizSpec(m.question, m.result) : null))
    .find(Boolean) ?? null
  // …
        <aside className="viz-panel"><VizPanel spec={spec} /></aside>
```

- [ ] **Step 7: Add the CSS** for `.viz-header`, `.viz-grid`, `.viz-card`, `.viz-card-wide`, `.viz-empty`, gauge/bar/table classes per the Design paragraph.

- [ ] **Step 8: Verify** — `npm test`, `npm run build` green.

- [ ] **Step 9: Commit**

```bash
git add frontend/src/components/VizPanel.jsx frontend/src/components/charts/ frontend/src/App.jsx frontend/src/app.css
git commit -m "feat: viz panel with radar, gauges, bars, and table cards"
```

---

### Task 12: Full verification, CHANGELOG, and docs

**Files:**
- Modify: `CHANGELOG.md`, `CLAUDE.md` (Current phase + agent architecture sections), `docs/superpowers/plans/2026-07-04-frontend-ui-implementation.md` (this file gets deleted only after merge, per docs hygiene — leave it)

**Interfaces:** none — verification and documentation.

- [ ] **Step 1: Run everything:**

```
python -m pytest tests/ -v          # expected: all pass
cd frontend && npm test             # expected: all pass
npm run build                       # expected: builds clean
```

- [ ] **Step 2: End-to-end smoke** (needs `.env` DB + API key): start `uvicorn server:app --reload --port 8000` from `agent/`, `npm run dev` from `frontend/`, then walk the flow: welcome card renders in dark theme → bogus folder shows the folder error → valid inputs reach scanning → chat-centered state greets by gamertag → a chip question produces the split view with a populated viz panel → theme toggle flips to light and persists across reload → brand click returns to welcome. Record any breakage as a bug to fix before proceeding (use superpowers:systematic-debugging).

- [ ] **Step 3: Update `CHANGELOG.md`** — new `## v3.19` section at the top: what shipped (the six mockup states as a real UI, the two new endpoints, `default_username` wiring, progress-reporting ingestion), test counts, both eval suites' scores re-confirmed unchanged (run them: `python eval/run_eval.py` and `python eval/run_live_smoke.py`), and explicitly note: the map/floorplan card was deferred (no positional data in `replay_engagements`), and the light theme was derived from the spec's palette mapping because the Figma file's Clean Light/Foundations pages weren't reachable via MCP at implementation time.

- [ ] **Step 4: Update `CLAUDE.md`** — Current phase paragraph: mark the Figma-designed UI iteration as shipped in v3.19 (leaving `hybrid-replay-ingestion` as the remaining approved-not-built item); add the two new endpoints to the FastAPI line in the architecture diagram section if it mentions endpoints.

- [ ] **Step 5: Commit**

```bash
git add CHANGELOG.md CLAUDE.md
git commit -m "docs: v3.19 changelog and project-context updates"
```

---

## Self-Review (completed at plan time)

- **Spec coverage:** frames 01–04 → Tasks 8–9; frame 05 → Tasks 10–11; frame 06 → Tasks 7 + 11 (radar + gauges from real evaluation shapes); theme toggle + both palettes → Task 5; welcome validation/scanning behaviors → Tasks 1–3 + 8; "panel header indicates which question" → Task 7's title rule. Gaps deliberately deferred and documented: map/floorplan card (no positional data), light palette taken from the spec's mapping (Figma light page unreachable via MCP).
- **Placeholder scan:** none — every step carries code or exact values; the only "follow existing style" references point the implementer at named existing test files, which they must read first.
- **Type consistency:** `sync_replays_with_progress` callback dict keys match `_INGEST_STATE` keys match `/api/ingest-status` JSON match `WelcomeCard`'s `scan` fields (`matches_done`, `matches_total`, `rounds_ingested`, `state`); `answerToVizSpec(question, result)` signature matches App usage; card kinds `radar|gauges|bars|table` match `RENDERERS`; `AskRequest.gamertag` → `default_username` → `classification["usernames"]`.
