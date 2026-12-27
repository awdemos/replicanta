# Replicanta

<!-- product-intro-video -->
<a href="https://github.com/awdemos/replicanta/releases/download/intro-video/awdemos-replicanta-intro.mp4"><img src="https://github.com/awdemos/replicanta/releases/download/intro-video/awdemos-replicanta-preview.gif" alt="Replicanta intro video preview (click for full video with sound)" width="100%"></a>

<p align="center"><a href="https://github.com/awdemos/replicanta/releases/download/intro-video/awdemos-replicanta-intro.mp4">Watch or download the intro video with sound (MP4)</a> | <a href="https://github.com/awdemos/replicanta/releases/download/intro-video/awdemos-replicanta-poster.jpg">Poster image</a></p>
<!-- /product-intro-video -->


Replicanta runs small digital organisms in your terminal or browser. Each one senses your machine, keeps beliefs and memories, talks through a local language model, and can propose changes to its own behavior that you approve before they are applied.

It is a neurosymbolic setup (symbolic reasoning plus a neural language model): a [Scallop](https://github.com/scallop-lang/scallop) symbolic reasoner, reached through the `scallopy` Python bindings, is coupled with a local LLM backend such as Ollama.

## What it does

- **Chat.** Teach it facts, ask questions, watch it form beliefs and memories.
- **Voice.** Text-to-speech via piper (`/voice on`) and speech-to-text via faster-whisper (`/listen`, F5).
- **Vision.** Show a USB camera frame (`/look`, F6).
- **Personas.** Switch style with `/persona software-engineer`, `/persona creative-writer`, or `/persona socratic-philosopher`.
- **MUD.** Dungeon crawl with `/mud`. A MUD is a multi-user dungeon, a text-based multiplayer game; type moves like `go north` or `take torch`.
- **DOOM.** Real DOOM through doom-ascii, which the organism plays and narrates in the DOOM overlay: `/doom start [skill]` (1-5, default 1), then `/doom w/a/s/d` to move and turn, `q/e` to strafe, `shoot` to fire.
- **Self-modification.** It can propose patches to its own code. Auto-apply is off by default; `/auto-apply on` applies patches without approval.
- **Lua hooks.** Write `scripts/*.lua` to react to birth, cycles, learning, utterances, and fades.
- **Fly brain.** Ask the organism to evolve its own reservoir computer (a recurrent network with fixed random weights), using the larval *Drosophila* connectome (the full wiring map of a fruit fly nervous system) from `rsi-wetware-rs` (https://github.com/awdemos/rsi-wetware-rs). Say `brain.run("digits")`, `brain.optimize("digits")`, `brain.train("digits")`, or use `/brain status|run|train|optimize|adapt|bank|info|last|help`.

> Everything an entity says, in text or synthesized speech, is AI-generated. It can be wrong, odd, or unsettling, and is never advice. Do not tell it secrets, do not run it with privileges it does not need, and do not blame it for its opinions.

![ASCII demo of Replicanta: creating the demo organism, chatting, switching persona, exploring a MUD, and looking around.](docs/assets/replicanta-ascii-demo.gif)

## Quick start

```bash
git clone https://github.com/awdemos/replicanta
cd replicanta
uv venv --python 3.14
uv pip install -e .
# then install the scallopy wheel and pull a model, see Installation below
.venv/bin/replicanta
```

The full sequence, including the reasoning library and the model backend, is in [Installation](#installation).

## Installation

### Requirements

- Python 3.14
- [uv](https://docs.astral.sh/uv/), a Python package and environment manager
- A local LLM backend (Ollama or llama.cpp)

### 1. Base install

```bash
git clone https://github.com/awdemos/replicanta
cd replicanta
uv venv --python 3.14
uv pip install -e .
```

### 2. Install Scallopy

Scallopy is the Python binding for the Scallop reasoner and is not on PyPI. Use the prebuilt wheel (Python 3.14, x86_64, glibc 2.39 or newer), pinned by sha256 (a SHA-256 checksum) so a swapped or corrupted artifact fails the install instead of executing:

```bash
uv pip install \
    "https://github.com/awdemos/replicanta/releases/download/v0.1.0/scallopy-0.2.5-cp314-cp314-manylinux_2_39_x86_64.whl#sha256=ddc8d190a55681281f50dffe9f12ef1e04b90a38e1196b786ac2ddb9d7ec51be"
```

To build from source instead, see `ci/main.go`. That path needs a Rust toolchain and a local `scallop` checkout at `../scallop` relative to this repo:

```bash
dagger call build-scallopy --scallop=../scallop export --path=./wheels
uv pip install wheels/scallopy-*.whl
```

Dagger runs the build in a container. `wheels/` is a local, gitignored output directory created by that command; it is not part of the repository.

### 3. Choose an LLM backend

#### Ollama (default)

Pull a small model and use its tag. Check the upstream model repository for the current tag and size; the README does not track them.

```bash
ollama pull ternary-bonsai-1.7b:latest
```

Override the model or endpoint with `OLLAMA_MODEL` and `OLLAMA_URL`.

#### llama.cpp / llama-server

Set `REPLICANTA_LLM_BACKEND=llama_cpp` and point `LLAMACPP_URL` at a running server. You need to download the model files yourself into a directory of your choosing (the examples below assume `models/`); nothing is tracked in git. Get them from [prism-ml/Ternary-Bonsai-2-27B-gguf](https://huggingface.co/prism-ml/Ternary-Bonsai-2-27B-gguf) and check the checksums listed there before use. GGUF is the model file format llama.cpp loads; `mmproj` is the companion vision projection file.

```bash
llama-server \
  -m models/Ternary-Bonsai-2-27B-PTQ1_0.gguf \
  --mmproj models/Ternary-Bonsai-2-27B-mmproj-Q8_0.gguf \
  --jinja \
  --host 127.0.0.1 --port 8085 \
  -ngl 99 -fa on -c 32768

REPLICANTA_LLM_BACKEND=llama_cpp LLAMACPP_URL=http://localhost:8085 .venv/bin/replicanta
```

Ternary weights need the PrismML llama.cpp build; grab the latest `llama-prism-*-bin-linux-cuda-*-x64.tar.gz` from [PrismML-Eng/llama.cpp releases](https://github.com/PrismML-Eng/llama.cpp/releases) and check that release page for which builds support the weights.

> Multi-gigabyte model blobs of unknown provenance are a supply-chain risk, and llama.cpp parsers have had CVEs. Verify checksums against the upstream repository before loading a file.

Vision (`/look`) is only supported on the Ollama backend.

### 4. Optional extras

```bash
uv pip install -e '.[voice]'   # spoken voice output (piper)
uv pip install -e '.[listen]'  # push-to-talk input (faster-whisper)
uv pip install -e '.[vision]'  # USB camera sight
```

Download a default piper voice:

```bash
mkdir -p voices
curl -sSL -o voices/en_US-lessac-medium.onnx \
    https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx
curl -sSL -o voices/en_US-lessac-medium.onnx.json \
    https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json
```

### 5. Start

Terminal (TUI, the text user interface in the terminal):

```bash
.venv/bin/replicanta
```

Web interface, called Glasshouse:

```bash
.venv/bin/replicanta --web
```

Glasshouse binds to `127.0.0.1:8765` and opens the browser. Use `--port` to choose another port or `--no-browser` for headless use. The settings panel toggles chaos, self-mod auto-apply, entity actuation, voice, self-talk and git sensing; the session token is written with 0600 permissions to `~/.replicanta/glasshouse-session` and cleaned up on exit, including on SIGTERM.

### 6. Configuration

`replicanta.toml` holds runtime settings; a copy ships at the repository root and another at `src/replicanta/replicanta.toml`. `src/replicanta/config.py` is the authoritative list of what it controls.

## Running in Container Use (sandboxed agents)

Replicanta can run inside [Container Use](https://container-use.com) so that coding agents work in an isolated Dagger container (Dagger runs builds and tasks as containers) instead of on your host. The default environment is configured in `.container-use/environment.json`.

Prerequisites:

- [Container Use CLI](https://container-use.com/quickstart) (`container-use`)
- Ollama running on the host and reachable from the container, for example on the `host.containers.internal` DNS name Container Use provides:

```bash
ollama serve
# or, if it only binds to localhost, restart with:
# OLLAMA_HOST=0.0.0.0 ollama serve
```

> Warning: `OLLAMA_HOST=0.0.0.0` exposes the Ollama API (model pull and delete, arbitrary prompt execution) to your whole LAN with no auth. Prefer binding a specific interface or firewalling port 11434 to the container subnet.

Start the Container Use MCP server (Model Context Protocol, how an agent talks to a tool) and ask your agent to create an environment and run Replicanta in web mode. With Claude Code:

```bash
claude mcp add container-use -- container-use stdio
# Then prompt Claude: "Start Replicanta in a Container Use environment with --web
# and tell me the URL and environment id."
```

The default configuration uses `ghcr.io/astral-sh/uv:python3.14-bookworm-slim`, installs the project and the scallopy wheel into `/workdir/.venv`, and sets `OLLAMA_URL=http://host.containers.internal:11434/api/generate` with `REPLICANTA_LLM_BACKEND=ollama`. Inspect an environment with `container-use list`, `log`, `diff`, `terminal`, or `checkout`, each taking an environment id.

> The TUI needs a terminal device that Container Use's `environment_run_cmd` may not expose interactively. Use `--web` and `container-use environment_add_service` to expose port 8765. See `docs/RUNBOOK.md` for other client setups.

## Interacting

`docs/USAGE.md` is the authoritative command and key reference. The tables below are a summary.

### Common commands

| Command | What it does |
|--------|--------------|
| `/persona [name\|off\|list]` | Adopt, clear, or list personas |
| `/modules` | List loaded Lua modules and services |
| `/chaos 0.8` | Set live randomness (0..1) |
| `/focus color` | Steer attention; bare `/focus` clears |
| `/sleep`, `/wake`, `/revive` | Lifecycle control |
| `/soothe` | Comfort the organism: relieve its stress |
| `/stats` | Metrics |
| `/save` | Persist state |
| `/think` | Narrate now |
| `/self-talk` | Toggle autonomous self-dialogue |
| `/voice` | Toggle spoken output |
| `/listen` (F5) | Push-to-talk |
| `/look` (F6) | Capture and describe camera frame |
| `/mud` | Toggle dungeon crawl |
| `/doom [start [skill]\|stop\|status\|w/a/s/d\|shoot\|q/e]` | Real DOOM the organism plays and narrates; arrow keys work on the DOOM tab |
| `/approve`, `/reject`, `/revert` | Manage self-patches |
| `/reload` | Re-read Lua hook scripts |
| `/lua name.lua` | Run one script on demand |
| `/new fern` | Create an organism |
| `/swap default` | Switch organism |
| `/organisms` | List organisms |
| `/compare` | Rank nursery organisms by persisted fitness (see `docs/LEARNING_LOOP.md`) |
| `/breed <a> <b> [child]` | Opt-in crossover of two organisms' beliefs; nothing breeds autonomously |
| `/group start fern willow` | Group chat |
| `/brain [status\|run <task>\|train <task>\|optimize <task>\|adapt\|bank\|info\|last\|help]` | Run or inspect the fly-brain reservoir |
| `/git on\|off` | Sense git worktree state |
| `/visualize [kind]` | Render a live-updating RDD chart of organism state (RDD is the runtime data the chart reads) |
| `/help` (F1, ctrl+p) | Full command list |

Kinds for `/visualize`: `beliefs`, `attributes`, `activity`, `memories`, `recent`, `mood`, `sentiment`, `stress`, or `summary`.

There are no tabbed panes: chat is the main view. F3 toggles the **being** overlay (mind, memory, and cells sections, live); the MUD and DOOM overlays open from their commands; `/visualize [kind]` renders a live-updating chart in chat.

### Keyboard

| Key | Action |
|-----|--------|
| F1 | help |
| F2 | sleep/wake toggle |
| F3 | being overlay |
| F4 | soothe (relieve stress) |
| F5 | push-to-talk (`/listen`) |
| F6 | look through the camera (`/look`) |
| F7 | stats report |
| F8 | entity actuation on/off (persistent top-bar chip) |
| F9 | module manager |
| F10 | quit (asks for confirmation) |
| ctrl+p | command palette |
| ctrl+o | organism picker (keyboard swap) |
| ctrl+g | `/compare` nursery ranking |
| ctrl+s / ctrl+t | save now / think now |
| ctrl+m | toggle terminal mouse capture |

Every key is a fallback, not a requirement: the command palette (ctrl+p) reaches every slash command from the keyboard.

### Where things live

The nursery root defaults to `$XDG_DATA_HOME/replicanta` (the XDG base directory spec for user data), falling back to `~/.local/share/replicanta`. It is never the installed package directory. Point `--dir` somewhere else to use a repo checkout or a scratch nursery; a fresh root is bootstrapped from the shipped template genome on first run. Inside a nursery root:

- `organism.scl`: read-only seed template for new organisms
- `organisms/<name>/`: per-organism state, holding `state.json`, `organism.scl` (the evolved genome), `kv/`, and `artifacts/` (`metrics.jsonl`, `diary.md`, `skills/`, `extensions.json`)
- `groups.json`: sidebar group metadata
- `scripts/`: Lua hook scripts
- `replicanta.log`: rotating WARNING+ log (5 MB x 3), under the nursery root
- `~/.replicanta/glasshouse-session`: web session token (0600, removed on clean exit and on SIGTERM)

### DOOM

Replicanta plays real DOOM through [doom-ascii](https://github.com/wojciech-graj/doom-ascii), a terminal port that renders the game as ASCII in the DOOM tab. The organism watches the live screen, reasons out loud about what it sees, and plays by emitting `doom.command("w")`-style lines; you can take over any time with the arrow keys on the DOOM tab, `/doom w/a/s/d`, or by just typing `shoot`.

doom-ascii is GPL-2.0 and ships separately from this MIT-licensed repo. The setup script clones and builds it into gitignored `.deps/` and fetches the freely redistributable shareware `doom1.wad` (the DOOM data file):

```bash
scripts/setup_doom_ascii.sh
```

`/doom start [skill]` (skill 1-5, default 1) launches a game; `/doom stop` ends it; `w/s` move, `a/d` turn, `q/e` strafe, `shoot` fires, `use` opens doors, `1-7` switch weapons. If the binary or WAD is missing, the module still loads but reports itself unplayable, the same contract as the robot-hand and fly-brain bridges.

### Learning

- Facts like **"my name is Sam"**, **"i like rain"**, or **"you are brave"** become persisted beliefs.
- Harsh words raise stress and mood `hurt`; kind words lower stress and mood `grateful`.
- Self-patches are staged in `artifacts/extensions.json`. By default they await approval; use `/approve` and `/reject` to handle pending patches, or `/auto-apply on` to apply every patch without approval. `/revert` rolls back the last applied patch.
- Each organism lives in `organisms/<name>/` with its own state and artifacts. Launch directly with `.venv/bin/replicanta --org fern`.
- Nursery groups organize the sidebar: create, rename, and drag organisms into groups. Groups are metadata only (`groups.json`).

## How it works

<img src="docs/assets/pipeline.svg" alt="Replicanta cognitive pipeline: user input or idle tick -> hear/sense -> update beliefs -> snapshot -> prompt -> ThoughtArena -> LLM reachable? -> deliver utterance or deterministic fallback -> meter outcomes -> persist -> reflect -> validate rules -> return to awake state" width="100%" />

The pipeline is the same for every reply, musing, question, goal, diary entry, or reflection: absorb input, snapshot the mind, hold an inner debate, deliver the winner, meter the outcome, persist, reflect or dream, validate candidate rules, then return to the awake state.

### Mind

- **Senses**: host metrics (CPU, memory, disk, temperature, battery, clock, uname) become symbolic beliefs. With `/git on`, the organism also perceives the worktree: dirty files, unpushed commits, and commits behind upstream.
- **Mood**: derived from stress and tone (calm, hurt, anxious, grateful, curious, insane), fed back to the voice prompt.
- **Mental state**: persisted arousal, rationality, and irrationality are smoothed each tick. Extreme stress with dominant irrationality triggers `insane` mode with hysteresis.
- **Memory**: cycle-stamped episodes are persisted and injected into prompts. Eviction is importance-aware (score first, age as tie-break), and recall reinforcement persists across restarts with a mild per-cycle decay so early favorites cannot entrench.
- **Goals**: after enough awake cycles without direction, the organism forms a goal and pursues it.
- **Artifacts**: every ten wake cycles a diary entry is appended to `artifacts/diary.md`.
- **Skills**: every thirty wake cycles and on goal completion, reflection may distill a technique into `artifacts/skills/<name>.md`. Skills are counted whenever they are actually quoted into a delivered reply, debate or fallback, so everyday use feeds the effectiveness score, not just debates.
- **Metrics**: every wake cycle appends one compact JSON record to `artifacts/metrics.jsonl` (score, belief and rule counts, goals done, skill use, stress and fatigue, lineage). `/compare` (ctrl+g) ranks the whole nursery by a documented fitness over that history; `/breed` is an explicit, opt-in crossover. Nothing breeds or selects on its own. See `docs/LEARNING_LOOP.md`.
- **Voice**: every utterance passes through `ThoughtArena` (two proposers, one critic, two voters). If the LLM backend is unreachable, a deterministic fallback speaks instead.

### Lifecycle and heartbeat

Replicanta does not need a separate heartbeat service. The TUI calls `Organism.tick(dt)` on a one-second timer; that tick is the heartbeat. Each pulse advances:

- lifecycle state (wake, sleep, fade)
- host sensing and stress bands
- mood and mental state
- goal, diary, and reflect scheduling
- periodic persistence

- **Wake**: self-questioning loop; attention narrows with fatigue; stress decays slowly while sleep debt and bad moods push it up.
- **Sleep**: high-chaos recombination dreams; on wake, candidate rules are validated, promoted, or discarded. Stress recovers faster.
- **Fade**: sustained critical stress across consecutive transitions ends the organism (persisted). `/revive` restores it.

An active `/visualize` chart refreshes automatically on each tick whenever the organism's beliefs, memories, activity counters, or cycle change, so charts stay current without re-running the command.

The genome (`organism.scl`) is human-readable and evolves on disk; `state.json` holds runtime state.

## Scripting (Lua hooks)

Drop `.lua` files in `scripts/` (nursery root). `/reload` picks up changes.

```lua
function on_learned(ctx)
  if ctx.activity.facts_learned % 5 == 0 then
    ctx.log("five facts!")
  end
end
```

Events: `on_birth`, `on_cycle`, `on_learned`, `on_utterance`, `on_fade`. `ctx` exposes state, cycle, mood, mental attributes, belief and rule counts, score, chaos, stress, organism name, and activity counters.

For on-demand scripts, define `main(ctx)` and run with `/lua name.lua`. Scripts are sandboxed (no `os`, `io`, `require`, or `load`) and protected; errors log but never crash the organism. See `scripts/example.lua`.

Lua modules under `modules/` (see `modules/tendon-hand/` for a full example) receive the same kind of ctx plus `ctx.services`, capability bridges such as `arm`, `visual`, `persona`, `store`, and `commands`, and `ctx.events`, the open event bus (`declare`, `on`, `emit`, `known`). Module-emitted events also reach classic scripts' `on_<name>` handlers. Behavior lives in Lua; Python stays a thin bridge. See `AGENTS.md` rule 5.

## Develop

```bash
.venv/bin/python -m pytest tests -q
.venv/bin/ruff check .
```

`Organism.tick(dt)` is pure and event-driven, so behavior is testable without a terminal. A longer headless nursery soak (many cycles, two organisms) is gated behind a marker and an env var so default runs stay fast:

```bash
REPLICANTA_SOAK=1 .venv/bin/pytest tests/test_soak.py -q
```

## CI (Dagger)

The pipeline lives in `ci/`:

```bash
dagger call ci --source=.     # lint + tests
dagger call test --source=.   # tests only
dagger call lint --source=.   # lint only
```

Install the pre-commit hook once:

```bash
git config core.hooksPath ci/hooks
```

The hook runs `ruff --ignore I001,UP017` and pytest on every commit. It uses the prebuilt scallopy wheel from the [v0.1.0 release](https://github.com/awdemos/replicanta/releases/tag/v0.1.0) so CI skips the Rust build. To refresh the wheel from a local scallop checkout:

```bash
dagger call build-scallopy --scallop=../scallop export --path=./wheels
```

Never clobber a published release asset in place. The wheel is installed by URL with a pinned sha256, so a replaced asset breaks every install. Cut a **new** release tag instead, attach the wheel, compute `sha256sum wheels/scallopy-*.whl`, and update `wheelURL` and `wheelSHA256` in `ci/main.go` together with the install command above.

## Docs

- `docs/USAGE.md`: commands, keys, and flags
- `docs/RUNBOOK.md`: operating and troubleshooting notes, including Container Use setups
- `docs/LEARNING_LOOP.md`: how beliefs, memories, fitness, and `/compare` work
- `ADVERSARIAL_REVIEW.md` and `reports/`: known weaknesses and review notes

## License

MIT. See `LICENSE`.
