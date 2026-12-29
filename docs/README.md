# Documentation

**[H3 短剧工作台 · 核心产品设计](PRODUCT_DESIGN.md)** · 四个阶段的职责、用户选择、交付成果与返工路径。

Start with the page that matches what you are doing now. You do not need to
read the implementation references to run a normal workflow.

## New here

1. [Getting started](GETTING_STARTED.md) — install, open an example, render,
   review, and find the result.
2. [Workflow catalog](../example_workflows/README.md) — choose the smallest
   example for your task.
3. [Node guide](NODE_REFERENCE.md) — understand the visible nodes, sockets, and
   disabled-node notation.

## Guides by task

| I need to… | Read this |
|---|---|
| Turn source material into a reviewed storyboard and render a multi-shot short | [Storyboard production playbook (Chinese)](STORYBOARD_PRODUCTION_PLAYBOOK.md) |
| 从点子复盘三条实拍短剧的改稿、分镜、选角和生成过程 | [大鱼小鱼、口气有问题、红豆派](IDEA_TO_VIDEO_CASES.md) |
| Check a script before casting and hand off its production requirements | [剧本资产交付标准](SCRIPT_DELIVERY.md) |
| Review story timing, simultaneous actions and dialogue before implementation | [节拍方案二审决策与执行基线](plans/2026-12-15-script-beats-decisions.md) · [一审提案](plans/2026-12-15-script-beats-review.md) |
| Plan how a script requests optional references and reuses them across shots | [Asset slots and production choices · design proposal (Chinese)](plans/2026-12-12-script-asset-slots.md) |
| Reproduce the red bean pie comedy, from source screenshot to the five accepted takes | [Full production record with shot and actor tables (Chinese)](RED_BEAN_PIE_PRODUCTION_RECORD.md) |
| Decide which continuity features Tela can take over | [Local Tela multi-shot results and acceptance criteria (Chinese)](TELA_MULTISHOT_ACCEPTANCE.md) |
| Export one ordered H3 Production Plan for Tela Loop | [Wiring, cut rules and two offline examples (Chinese)](TELA_PRODUCTION_PLAN.md) |
| Write or reorder scenes | [Scene authoring](SCENE_AUTHORING.md) |
| Manage pictures, video, audio, and Source-track assets | [Project Asset Carousel](PROJECT_ASSETS.md) |
| Choose continuity or audio behavior | [Audio and continuity](AUDIO_AND_CONTINUITY.md) |
| Use image, video, motion, or audio references | [Scheduled references](SCHEDULED_REFERENCES.md) |
| Review takes, resume, recover, or assemble | [Runs and recovery](RUNS_AND_RECOVERY.md) |
| Review a live Gate from another canvas or remote session | [Review Gate Relay](REVIEW_RELAY.md) |
| Switch working Plans, fork, or start a fresh set | [Working branches](WORKING_BRANCHES.md) |
| Choose recursive execution or optional top-level requeue | [Execution modes](MAINTAINED_WORKFLOW.md) |
| Inpaint, outpaint, extend, or bridge video | [Masked editing](MASKED_EDITING.md) |
| Extend an existing video or use special context | [Advanced workflows](ADVANCED_WORKFLOWS.md) |
| Fix a missing-node or runtime compatibility problem | [Compatibility](COMPATIBILITY.md) |
| Move an older workflow to the current contract | [Migrating to 0.7](MIGRATING_TO_0_7.md); [older 0.5 migration](MIGRATING_TO_0_5.md) |

## Reference material

These pages are useful when you need exact behavior rather than a first-run
explanation.

| Reference | Contents |
|---|---|
| [Complete Plan format](../H3_CHAIN_FORMAT_GUIDE.md) | Every Plan and per-scene field, exact timing, prompt syntax, and JSON forms |
| [Version 0.5 architecture](V0_5_ARCHITECTURE.md) | Frozen Source Timeline, policy, dependency, migration, and preflight contracts |
| [Current storage layout](SIMPLE_CHAIN_LAYOUT.md) | New-project folders, retained legacy layouts and optional copy-only conversion |
| [Chain storage audit](STORAGE_LAYOUT_AUDIT.md) | September 10 baseline audit and the earlier simplification proposal |
| [Storage migration plan](STORAGE_MIGRATION_PLAN.md) | Compatibility invariants, feature tests, phased implementation, existing-folder migration and rollback gates |
| [Storage Inspector](STORAGE_INSPECTOR.md) | Read-only disk inventory, report format, consumer baseline and remaining migration gates |
| [Reference Video Fade](REFERENCE_VIDEO_FADE.md) | Experimental denoising-time control of Ref2VA video influence |
| [Visual-context drift research](VISUAL_CONTEXT_DRIFT_RESEARCH.md) | Evidence, experiments, and validation protocol for recursive drift |
| [Feature traceability](FEATURE_TRACEABILITY.md) | Origins, upstream links, implementation files, and commit evidence |

## Project information

- [Changelog](../CHANGELOG.md)
- [0.7 release summary](../RELEASE_NOTES_0_7.md)
- [0.6 → 0.7 shareable improvements table](0.7-major-improvements.md)
- [0.7 release validation and remaining gates](RELEASING_0_7.md)
- [Third-party credits and licenses](../THIRD_PARTY_NOTICES.md)
- [Contributing](../CONTRIBUTING.md)
- [Example asset licenses](../example_workflows/assets/README.md)
- [Dormant Prompt Assistant design study](../AGENT_PROMPT_ASSISTANT_STUDY.md)

### Terms used in these docs

- **Scene** — one planned H3 generation.
- **Run** — one named production and its saved checkpoint history.
- **Segment** — the delivered media saved for one scene.
- **Manifest** — the verified list of selected segments used for recovery or
  final assembly.
- **Muted node** — present in the workflow but not executed.
- **Bypassed node** — present, but forwarding a compatible input instead of
  applying its normal operation.
