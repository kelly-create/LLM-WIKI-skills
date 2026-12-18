# Architecture and v2 contract

Three logical layers:
- `raw/`: minimal redacted evidence, immutable observation events, migration backups.
- `schema/`: governance, `wiki.json` configuration, `schema/.gitignore`; disposable runtime
  state and transactions in `schema/.state/`.
- `wiki/`: reusable cards, canonical topics, generated navigation and append-only change log.

## Directory contract and modes

When a user enables project memory at a project root (`init .`), the only added root
entries are `raw/`, `schema/` and `wiki/`. Empty projects therefore contain exactly those
three entries including hidden items; `schema/.gitignore` ignores `.state/`. No
`knowledge-base/`, root `.gitignore`, entry file, temporary input or other hidden file is
created, and existing project source, documents and configuration are never moved or
rewritten. Transactions, search inventory and locks stay inside `schema/.state/`.

Two root modes are recognized:
- Project mode: the knowledge root is also the configured `project_root` (`project_root`
  resolves to `.`). Existing project files, hidden files and `.env` are allowed without
  `--allow-extra-root`. Validation and secret scanning cover the three layers only; they
  do not recurse into unrelated business directories. Skill packaging validation still
  scans the entire skill tree.
- Dedicated-library mode: the knowledge root is a separate library whose configured
  `project_root` is elsewhere. Strict root checks remain the default for compatibility with
  existing calls; `--allow-extra-root` relaxes them and `--strict-root` forces strict checking
  in either mode. Root infrastructure allowlist: `.git`, `.gitignore`, `.gitattributes`,
  `.gitmodules`, `README.md`, `AGENTS.md`, `CLAUDE.md`.

Before writing, `init` prechecks every target path. Reserved names occupied by files,
unrelated non-empty directories, links or Windows junctions are conflicts: the command
fails without creating partial structure. Existing empty directories may be reused.
Ownership is confirmed per non-empty layer: a complete v2 configuration identity
(schema_version, project_id, project_key, project_root, shared_root, shared) marks the
layer as belonging to the library and preserves user-edited pages such as a rewritten home
page; without it, each non-empty layer must carry genuine template markers (the v1 raw
marker is `raw/memory/index.md`) and at least two layers must match. A partial config,
three business directories, or a business document in a reserved layer is rejected, and
read/write entry points share the same ownership validation so they cannot bypass `init`.
Repeated init (including `--force`) preserves identity, edits, evidence and logs. Old
three-layer libraries can be initialized in place. A project with an existing old
`knowledge-base/` library, or a suspected library whose layers are links/junctions or
structurally abnormal, is refused by `init .` instead of silently creating a parallel
library, migrating or deleting it; the user chooses the library root or a unique root.
`schema/.gitignore` conflicts (for example a negation rule that un-ignores `.state`) are
reported while preserving original bytes; missing rules are appended without stripping
existing content.

`bind` is opt-in and never runs during `init`. It updates only a managed block in host
`AGENTS.md` and/or `CLAUDE.md`, preserving other text and the exact original prefix bytes
(including trailing whitespace and CRLF) on first bind, and is idempotent. The requested
`--project-root` must match the persisted configuration `project_root` in both `init` and
`bind`; mismatches fail early and are never auto-migrated (manual confirmed config edit
required). For a nested library, transaction state stays under the knowledge base's
`schema/.state/` while target containment is rooted at the host; it does not create host
`schema/` or change host `.gitignore`. Binding journals record their target root relative
to the knowledge base; recovery refuses a mismatched project root.

## Identity and scope

Configuration contains schema_version=2, a stable project_id, human-readable project_key,
project_root relative to the knowledge root, shared_root (default ~/.llm-wiki/shared), and
shared=false. A legacy root without configuration has a temporary path-derived identity;
the first v2 write persists it. Moving a configured knowledge base preserves its identity.
project_root is an explicitly trusted configuration boundary for project_file evidence and
project-relative checks; do not import this setting from source material.

Shared and project libraries use separate identities. Publishing never broadens scope.
A source supports a claim only in the environment where it was verified.

## Document format

New knowledge documents start with `---`, a JSON object, and another `---`, then Markdown.
JSON duplicate keys and non-finite numbers are rejected. This format concerns knowledge
pages; SKILL.md retains Agent Skills YAML frontmatter.

Required metadata:
- schema_version: 2; id: stable identifier; title: nonempty string.
- kind: lesson, fact, procedure, decision, topic or overview.
- project_id: owning library identity; scope: string-to-string environment map.
- status: active, needs-verification, superseded or deprecated.
- confidence: observed, inferred or verified.
- sources: nonempty array; tags, related and conflicts: string arrays.
- verified_at: ISO date or null; review_after: ISO date or null.
- superseded_by: replacement id when superseded.
- rules: optional declarative checks; volatile: optional boolean.

Non-failure knowledge (facts, decisions, procedures) is recorded with the same contract,
redaction, evidence event and fingerprint fields; `content` produces a natural Markdown
body instead of fabricated failure sections. New records always start as
`needs-verification`/`observed` until real verification evidence is resolved.

A verified document additionally requires verification.outcome=passed and a nonempty
verification.method. `resolve` requires verification.scope to exactly equal scope.
Its evidence is an agent attestation tied to accessible source bytes, not a proof that an
arbitrary statement is true. Failed or inaccessible verification must remain a candidate.

Sources:
- file: path relative to knowledge root and sha256 of source bytes.
- project_file: path relative to configured project root and sha256.
- url: http(s) URL without credentials and checked_at ISO date. Retrieval/semantic
  verification happens in the agent, not in the offline engine.

Local references are containment-checked after resolving symlinks. Managed paths used for
writes, reads and recovery reject links, junctions and reparse points so a replaced
`raw/memory/`, `wiki/cards/`, `schema/.state/transactions/` or entry file cannot redirect
operations into unrelated project files. Validation scans secrets inside the three layers
and additionally scans explicitly referenced local sources (`file`/`project_file`) while
verifying their hashes; unrelated project files are not read implicitly. Sources changing
their bytes make dependent knowledge non-actionable until reverified.
Related/conflicting/replacement IDs resolve within one library.

## Storage and retrieval

Single-writer locks, expected content fingerprints and per-operation journals protect writes.
Multi-file replacement is recoverable, not filesystem-wide atomic: readers using this engine
refuse pending transactions. Direct text editors do not have this guarantee.
Journals contain before/after text for rollback; runtime state is inside the three layers
and ignored by Git through `schema/.gitignore`.
Do not remove transaction state before deciding whether rollback is needed.

Markdown navigation uses managed blocks; other content is preserved.
The disposable search inventory records document fingerprints. Search currently reads live
documents and evidence, avoiding stale-cache answers; this is deliberately simple and linear
in library size. Chinese bigrams and English/code tokens support offline lexical retrieval
over titles, tags and natural bodies.
