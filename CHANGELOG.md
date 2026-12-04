# Changelog

All notable changes to the Genesis Framework are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Both published packages — `genesis-cli` and `genesis-gates` — are versioned and
released together from this repository. A `v*` tag builds and publishes both to
PyPI (see `.github/workflows/release.yml`).

## [Unreleased]

## [0.3.4] — 2026-12-04

### Fixed

- **A runner session did not end when the agent's work did.** When a command
  the agent started outlived its time limit (a test runner that never exits),
  the `claude` CLI moved it to the background, printed its result, and then
  stayed alive for as long as that command did. The runner waited for the
  CLI to exit, so a session whose work took three minutes held its slot
  until the server's 30-minute limit, every time, and left the command
  running on the machine afterwards. The runner now treats the CLI's result
  as the end of the session, stops the CLI and everything it started, and
  tells the CLI not to move slow commands to the background
  (`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`), so a command that overruns is
  stopped at its limit and the agent sees that. Cancelling a task stops the
  same whole tree.
- The CLI now runs in a process group of its own. The first Ctrl-C in the
  runner's terminal lets the current task finish, as documented, instead of
  also interrupting the agent.

## [0.3.3] — 2026-11-12

### Fixed

- **Runner dropped every change under a directory named `build/` or
  `dist/`.** The runner excluded those names when deciding which files to
  send back, on the assumption that they hold build output. A project that
  keeps real source there (a bundler script in `build/build.mjs`) had its
  edits silently discarded: the task passed on the runner and failed the
  server's checks. The rule is now about where files came from: a directory
  the server shipped files in is source, and changes under it go back;
  output a command creates during the task is still left behind.

## [0.3.0] — 2026-10-31

### Added

- **`genesis runner` serves planning calls** — a connected runner now runs the
  Genesis server's *planning* LLM calls (quick-start seeding, import
  synthesis, dependency detection, the Advisor) on your own Claude
  subscription too, not just the coding agent. Each call is one `claude`
  one-shot print invocation (`claude -p … --output-format json --tools ""`)
  in a throwaway empty directory with all tools disabled: pure text in, text
  out — no workspace crosses the wire and nothing on your machine is read or
  written.
  - The runner advertises a `capabilities: ["completion"]` field on its claim
    long-poll. The change is additive in both directions: a 0.2.0 server
    ignores the field (builds only), and a 0.3.0 server never hands a
    planning call to a 0.2.0 runner (no capability advertised).
  - `genesis runner status` reports whether this client advertises planning
    support.
  - When the runner is offline or doesn't answer in time, the server falls
    back to its normal provider path automatically.
- `genesis-gates` 0.3.0 is a version-lockstep release (the two packages ship
  together); it contains no gate-engine changes.

## [0.2.0] — 2026-10-30

### Added

- **`genesis runner`** — run a Genesis server's coding-agent tasks on your own
  machine, against your own Claude Code subscription, instead of an API key.
  The server stays the control plane: it renders the prompt, validates the
  result, runs the gates, and makes the commit — the runner only executes the
  agent and hands back changed files.
  - `genesis runner connect --server URL` — store a runner token
    (`~/.genesis/runner.toml`, mode 0600; `GENESIS_RUNNER_HOME` to relocate).
    The token is minted in the Genesis console under Settings → Runners and
    shown once.
  - `genesis runner start` — claim work and execute it through the local
    `claude` CLI, streaming progress back to the run's live log.
  - `genesis runner status` — whether a token is configured and whether the
    server currently sees this runner.
  - Requires the `claude` CLI on PATH and logged in. Workspaces are
    materialized under `~/.genesis/runner-work/`; `.env*` files are never
    shipped in either direction, and extraction rejects path traversal,
    absolute members and symlinks.
  - No API key is involved at any point, and runner-executed work never debits
    Genesis credits.

- **`skip_dirs` gate setting** — per-gate, repo-relative directories a scanner
  must not look at, for trees a repo does not author: vendored dependencies,
  generated output, packaged sample apps that are scanned in their own right.
  `gates.dependency-scan.skip_dirs: [vendor, third_party/generated]` becomes
  trivy `--skip-dirs`, and `gates.sast.skip_dirs` becomes semgrep `--exclude`,
  anchored at the repo root (`vendor` does not match `packages/x/vendor`).
  The exclusion is applied by the scanner, not by filtering its findings, so
  the evidence package records what was actually scanned. It is scope, not
  suppression — a skipped directory is invisible to the gate. `secret-scan`
  (gitleaks) takes its path allowlist from the repo's `.gitleaks.toml` instead.
- **design-lint gate** — deterministic detection of known AI-slop design
  patterns in UI code (gradient-clipped text, blue→purple→pink gradients,
  default glassmorphism, pulsing glow CTAs, decorative blur blobs,
  particle/nebula canvases, emoji iconography, the eyebrow-heading formula,
  three-stop surface gradients). Pure stdlib, always available. Configurable
  per project: `disable: [G3]` to drop a rule, `rules_file:
  .genesis/design-rules.yaml` to add your own `{id, name, pattern, severity,
  remediation}` rules. Runs on `*.html/css/js/jsx/ts/tsx/vue/svelte`,
  skipping build output and vendored trees.

### Changed

- **`genesis adopt` now credits a repo's declared env contract.** The
  env_hygiene category previously flagged every `${VAR}` a compose file
  references without a default, even when the repo documents it; the keys in
  `.env.example` (and `.env.sample` / `.env.template`, any
  `.env.<stage>.example`, plus a local `.env`) now count as declarations, so
  the score measures whether configuration is documented rather than whether
  the machine running the audit happens to hold values. Only key names are
  read; values are never parsed or reported.

## [0.1.0] — 2026-08-09

First public release. Everything below is new.

### Added

**CLI (`genesis-cli`)**

- `genesis adopt [path]` — audit any repository for agent-readiness in one
  command, with zero API keys and zero infrastructure. Produces a 0–100
  readiness score with a grade, a terminal report, `report.json`,
  `report.html`, `report.sarif`, and an `AGENTS.md` draft written from the
  findings.
  - `--write` / `--force` to install `AGENTS.md` into the repo root.
  - `--json` for the machine-readable report on stdout.
  - `--min-score N` — CI mode: exit 1 below the threshold.
  - `--baseline PATH` + `--fail-on-regression` — diff against a previous
    `report.json` (score delta, grade change, new/resolved findings and
    mandatory-flow gaps) and exit 1 on regression.
  - `--review` — optional AI second-reader through the local `claude` CLI
    using subscription auth (still no API key). Strictly additive: it may add,
    annotate, and prioritize findings, but can never remove or downgrade a
    deterministic finding and never changes the score.
  - `history.jsonl` — every run appends one append-only score record; two or
    more runs render a trend line.
- `genesis init [path]` — scaffold a new or bare repository agent-ready on day
  one: `AGENTS.md`, `.gitignore`, `.env.example`, a self-audit GitHub workflow,
  and a commented `.genesis/config.yaml`. Idempotent — never overwrites.
- `genesis gates [path]` — run just the delivery gates and print a per-gate
  table with the top findings per failed gate. `--gate NAME` (repeatable,
  validated against the registry) and `--json`.
- `genesis --version` — the installed version, single-sourced from package
  metadata.

**Gate engine (`genesis-gates`)**

- Gate/provider registries (`@register_gate`, `@register_provider`) and a
  `GateRunner` that turns a Delivery Manifest plus a repo into a linked,
  exportable Evidence Package.
- Gates: secret-scan, dependency-scan, unit-tests (executed in an isolated venv
  built from the app's own requirements), SAST, and SBOM. Every gate skips
  cleanly with partial credit when its scanner isn't installed.
- Providers for the backing tools, resolved through the provider registry so
  each gate is tool-neutral.

**Analysis**

- **System completeness profiles** — detect the systems a repo implements and
  check their mandatory flows against the implementation surface (routes,
  files) rather than prose. Ships profiles for **auth** (e.g. signup with no
  sign-in), **payments** (e.g. Stripe checkout with no webhook signature
  verification), and **file upload** (e.g. uploads with no size limit).
- **Env reconciliation** — the compose `${VAR}` contract and direct env reads,
  diffed for unset and undocumented variables.
- **Readiness scoring** — 0–100 with a grade, plus **SARIF 2.1.0** output for
  GitHub code scanning or any SARIF viewer.
- **Risk classification** — deterministic: auth, payments, migrations, secrets,
  and infrastructure changes are always high-risk. The substrate for
  bounded-autonomy policies.

**Contracts**

- Versioned JSON Schema (Draft 2020-12) contracts for delivery manifests,
  evidence packages, tasks, gate config, and readiness reports, so any tool can
  produce or consume Genesis artifacts. The schemas ship inside the
  `genesis-gates` wheel; `GENESIS_CONTRACTS_DIR` overrides their location.

**Distribution**

- A composite **GitHub Action** (`packages/genesis-cli/action/`) that installs
  the CLI, runs the audit, uploads SARIF to code scanning, and archives the
  report.
- Both packages published to PyPI via **Trusted Publishing** on a `v*` tag.

[Unreleased]: https://github.com/Inceptium-ai/genesis-framework/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Inceptium-ai/genesis-framework/releases/tag/v0.1.0
