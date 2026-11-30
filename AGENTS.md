# YOUTOPIA submission and review analysis

This file describes the December 1, 2026 source submission. Read `README.md`,
`docs/SUBMISSION_KO.md`, and `docs/submission/README_KO.md` before changing its scope.
The user's current task authorizes source cleanup, verification and Git submission
preparation. It does not authorize silently deploying the new app, restarting the
main server, changing live database objects, or interrupting ongoing GPU training.

## Current rules and historical code

- The current reviewed R3 data uses taxonomy v0.6 / guideline v1.3.2, 73 leaves
  with independent positive/negative outputs (146). Read the current reference
  identified in `gpu-source/README_KO.md`, including its SOURCE, guideline and
  training-role policy. Do not manufacture missing leaf labels or human approvals.
- The accepted frozen R3 export is 992 reviews: train 794, validation 99, test 99,
  from an inventory of 1000. Seven HOLD rows and one metadata-assisted row remain
  excluded. Pilot provenance alone excludes no accepted R3 split. Preserve the
  actual dataset hashes, review/game split and approval lineage.
- Root `ml/reviews` is a preserved v1.3.0 implementation. Its pilot 100 exclusion
  and old readiness reports are historical, not the current R3 eligibility rule.
  Preserve old artifacts and code identities instead of overwriting them to look
  current. GPU runtime snapshots must remain byte-identical to their manifests.
- A review can express both polarities for one leaf. Mixed is derived, never a
  third training polarity. Educational effects are out of scope; in-game tutorial
  and rules explanations remain `USABILITY.LEARNING_GUIDANCE`.
- Parent 24 scoring means set-union mapping to 12 parents with the original
  polarity retained. It changes evaluation scope, not model predictions/weights.
  Do not invent leaf labels for a parent-only model such as native SteamGauge.

## Data, evidence and evaluation

- Never commit raw reviews, per-review identifiers, gold labels/approval ledgers,
  private key lists, credentials, environment files, weights, operational dumps
  or generated provisioning SQL. Public aggregate tables and synthetic fixtures
  must be clearly labelled. Runtime assets stay outside Git.
- Preserve source body/Unicode offsets and distinguish createdAt, updatedAt,
  fetchedAt, collectedAt and inferredAt. Recent review counts use createdAt.
  Steam recommendation flags are metadata, not attribute sentiment targets.
- Keep source/run/model/schema/policy/revision identities linked. Failures,
  abstentions, no aspect predicted, and human-labelled no concrete aspect differ.
  Quarantined/partial source rows must not become complete coverage or true zero.
- Report precision, recall, micro/macro F1, exact match and coverage with their
  denominators. Do not call F1 accuracy. Compare the same cohort and scoring scope;
  keep 99/98/76-row reports and format adapters separate. Validation is used for
  model/threshold development; final-test 99 is not opened by submission tooling.
- Training loss, synthetic regression PASS, actual GPU execution, model quality,
  API provider success, and live service acceptance are different claims.
  Do not claim Qwen completion, superiority, cost savings or deployment without
  corresponding real evidence. Preserve unsuccessful experiments as evidence.

## Implementation and verification

- Keep source-text retrieval and actual query-specific observation aggregates in
  the insight context. It is keyword/synonym retrieval, not an embedding index or
  GraphRAG implementation. RAG data refresh does not train the generator weights.
- Classification predictions remain experimental display outputs; they are not
  observed facts for generated causal claims. Difficulty is subjective; playtime
  does not establish skill and sentiment does not rank absolute game difficulty.
- Tests use owned disposable loopback services and synthetic data. Follow
  `docs/testing.md`. Never point test tools at production or expose private env.
  Python source tools must not start training/downloads/paid calls on import.
- A source-only archive is produced from clean committed Git and verified against
  that tree. Old JAR/frontend/browser receipts cannot establish a new deployable
  release. Follow the existing build/provenance/browser gates before separately
  claiming a deployable binary.
- Use Korean user-facing documentation and updates. Explain implementation,
  execution status and limitations plainly, without exaggerated marketing claims.

## Clean code and names

Read `.agents/skills/clean-code/SKILL.md` for source cleanup and naming work.
It adapts the pinned public reference to this repository. Prefer concise names
that reveal their role; do not expand every variable into a long phrase or add
redundant subsystem prefixes. Java/TypeScript use camelCase for locals/functions,
PascalCase for types/components, and UPPER_SNAKE_CASE for constants. Python retains
snake_case. Public JSON/DB/config fields and frozen runtime sources keep their
existing identities. `.editorconfig` records whitespace conventions only; it is
not a naming linter. Follow `docs/CLEAN_CODE_KO.md` for scope and verification.
