# codex-task-architect

A lightweight Engineering Task Architect for OpenAI Codex. Prepare and save a task, copy it into the target project, then bring the implementation chat link back to the original Architect chat. The architect can assess the prompt, implementation and agent behavior, interview the user, and compare attempts using locally stored evidence.

Application implementation happens in the target project. The workflows support handoffs for GPT-6.2 Astra and Sol, with model selection in the client. Normal task preparation, audit, feedback, and history lookup work offline using this repository.

## From a task request to a saved evaluation

1. In this project, describe the engineering task or invoke `$task-refinement`. Copy the complete saved prompt into the implementation chat. Its two-line identity footer travels with the task. Continue working there, including any clarifications, changes or corrections.
2. In the implementation chat, use **Copy chat deep link**. The default shortcut is **⌘⌥L** on macOS and **Ctrl+Alt+L** on Windows and Linux. If you customized it, look up the command in Settings → Keyboard Shortcuts. [Codex commands and deep links](https://learn.chatgpt.com/docs/reference/commands#deep-links)
3. Return to the **original Task Architect chat** and send these two lines, replacing the second with what you copied.

```text
$task-judge
codex://threads/<thread-id>
```

The judge reads the specified chat and resolves the task and executed revision against local records. A copied marker, exact saved prompt, existing run binding and original chat association provide identity evidence. Several tasks can share an Architect chat. A genuine conflict or ambiguity prompts one focused question. You can add an explicit task ID and revision when needed.

The Desktop reader can page through turns with recorded outputs. Some tool results are truncated or absent. The optional CLI connects to an existing local App Server with read-only history calls. Available methods depend on the installed version and thread store. If the link is inaccessible, paste the relevant transcript or supply a scoped UTF-8 export. Include earlier user turns, tests and amendments that affect the assessment. The judge identifies missing evidence in the report. [Import instructions](references/judge-storage.md) · [App Server protocol](https://developers.openai.com/codex/app-server)

### Answer or resume the interview

The judge saves an independent preliminary assessment before asking about two to five unresolved points. Answer in your own words. For example, “I accepted it after the duplicate-write fix. Adding CSV export was a new request. Prompt 5/5, implementation 3/5.” Each rating is optional. You can say “skip the rest” at any point. To resume after an interruption, send the same link in the Architect chat. Saved answers carry forward.

On completion or skip, the judge saves the final report, evidence references, limitations and any human feedback, and returns the evaluation ID and local report path. You can use the same link again after additional implementation work. The same conversation keeps its run ID, and later evaluations preserve the earlier reports. A different implementation chat represents another attempt. Raw transcripts stay with their source. Only reviewed, sanitized evidence and interview material belong in the local records.

### Analyze task history

```text
$task-analytics
Analyze the last 30 completed tasks. Which specification defects recurred?

$task-analytics
Compare Astra and Sol on implementation quality and my acceptance decisions.
```

You can also compare workflows, skills, judge and human ratings, configuration versions, or ask which cases merit a regression test. Analytics counts each execution once for outcome statistics and reports sample sizes, unknowns and supporting IDs. A comparison describes the recorded cohorts. Apply a recommended change to shared instructions only after explicit approval. [Analytics skill](.agents/skills/task-analytics/SKILL.md)

## Structure

```text
codex-task-architect/
├── AGENTS.md
├── README.md
├── .agents/
│   └── skills/
│       ├── task-refinement/
│       │   └── SKILL.md
│       ├── task-audit/
│       │   └── SKILL.md
│       ├── task-analytics/
│       │   └── SKILL.md
│       ├── task-judge/
│       │   └── SKILL.md
│       ├── context-audit/
│       │   ├── SKILL.md
│       │   └── agents/openai.yaml
│       └── task-feedback/
│           └── SKILL.md
├── templates/
│   └── implementation-task.md
├── references/
│   ├── prompting-principles.md
│   ├── context-engineering.md
│   ├── development-workflows.md
│   ├── specification-completeness.md
│   ├── agent-evaluation.md
│   ├── judge-rubric.md
│   ├── judge-storage.md
│   ├── sources.yaml
│   └── task-storage.md
├── scripts/
│   ├── task_store.py
│   ├── architect_config.py
│   ├── judge_identity.py
│   ├── judge_import.py
│   ├── judge_store.py
│   └── judge_analysis.py
├── tests/
│   ├── test_judge_analysis.py
│   ├── test_judge_import.py
│   ├── test_judge_store.py
│   └── test_task_store.py
├── tasks/
│   ├── .gitignore
│   └── index.md
└── evals/
    └── cases.md
```

The enclosing folder can have a different name. Open the repository root as its own Codex project. Persistence uses Python 3.9+ and its standard library. No package installation, API key, MCP server, or external service is required by these workflows.

| File | Responsibility |
| --- | --- |
| [AGENTS.md](AGENTS.md) | Permanent role, decision boundaries, evidence rules, and scope |
| [task-refinement](.agents/skills/task-refinement/SKILL.md) | Prepare or improve a transferable engineering task |
| [task-audit](.agents/skills/task-audit/SKILL.md) | Assess a prepared task without an unsolicited rewrite |
| [context-audit](.agents/skills/context-audit/SKILL.md) | Explicitly requested, read-only review of coding-agent instructions and configuration |
| [task-feedback](.agents/skills/task-feedback/SKILL.md) | Retrieve history, record outcomes/ratings, revise from feedback, and analyze patterns |
| [task-judge](.agents/skills/task-judge/SKILL.md) | Review a downstream attempt, conduct an optional interview, reevaluate or compare executions |
| [task-analytics](.agents/skills/task-analytics/SKILL.md) | Historical statistics, comparisons, recurring defects and regression-case candidates |
| [Execution records](references/judge-storage.md) and [judge rubric](references/judge-rubric.md) | Evidence import, assessment payloads, versioned scoring, human calibration and comparison |
| [Task storage](references/task-storage.md) | Storage schema, commands, privacy, status/rating semantics, and failure recovery |
| [Storage helper](scripts/task_store.py) | Verified file writes, immutable revisions, append-only feedback, unique IDs, and index synchronization |
| [Task index](tasks/index.md) | Human-readable view of saved tasks and historical ratings |
| [Storage tests](tests/test_task_store.py) | Isolated functional, concurrency, and failure-path checks |
| [Implementation template](templates/implementation-task.md) | Optional output sections for simple or complex work |
| [Prompting principles](references/prompting-principles.md) | Official sources, local choices, and hypotheses to evaluate |
| [Context selection](references/context-engineering.md) and [workflow selection](references/development-workflows.md) | Minimum transferable context and appropriate specification work |
| [Specification completeness](references/specification-completeness.md) | Consequence-based review questions for applicable dimensions |
| [Agent evaluation](references/agent-evaluation.md) and [source registry](references/sources.yaml) | Paired trials, evidence limits, source versions, licensing and local uses |
| [Evaluation cases](evals/cases.md) | Realistic requests, failure modes, and a qualitative rubric |

## Prepare a task

In a chat rooted in this project, invoke `$task-refinement` and paste the raw request. Include any known desired outcome, observed behavior, hard constraints, examples, and evidence. Missing implementation details are fine; do not invent them to fill a form.

The result is one complete Markdown prompt plus a short storage receipt with its task ID, revision, and saved path. Finalized tasks are automatically saved under `tasks/TASK-<UUID>/`; drafts and blocking clarification questions are not recorded as ready tasks. Simple tasks stay short. Complex work gets the context, risk considerations, discovery instructions, and acceptance criteria it needs. Material product ambiguities may require a focused question before the final prompt; repository-discoverable details should not become a questionnaire.

Skills are stored in the [documented project location](https://learn.chatgpt.com/docs/build-skills#where-to-save-skills). If they do not appear after creation, restart Codex or start a fresh session in this project. You can also explicitly ask Codex to read the corresponding linked `SKILL.md`. Availability in the active skill picker should be checked in your client; file validation alone does not establish that UI state.

## Audit a task

Invoke `$task-audit` and paste an existing implementation prompt. Include the original request or source requirements when available. The audit reports an overall assessment, actual findings, their consequences, and suggested corrections. It uses `BLOCKER`, `IMPORTANT`, or `SUGGESTION` only where warranted.

Review alone does not produce a replacement prompt. Explicitly request a corrected task if wanted. Without the original request, the audit can assess the supplied prompt but cannot fully establish intent preservation.

You can audit a stored task by ID and revision. A review does not change its status, rating, prompt, or feedback. An explicitly requested finalized correction is saved as a new revision of that task.

## Transfer to the implementation project

1. Resolve any genuinely blocking product decision and obtain the final task.
2. Copy the complete generated prompt (or the saved revision file) into a chat in the Codex project associated with the target repository. Include the final `Task ID` and `Task revision` lines. Leave the separate storage receipt here. Include the evidence the prompt relies on if it cannot be embedded directly.
3. Let that agent inspect its repository instructions, confirm technical facts, implement within scope, and run the relevant checks.

Transfer starts with manual copying. This repository contains no automatic inter-project handoff. Do not copy this architect's `AGENTS.md` into the application repository: its role boundary belongs to the architect project.

## What can be verified

Without target-repository access, the architect can check clarity, internal consistency, intent against supplied source requirements, and whether acceptance criteria are observable. It cannot confirm existing modules, schemas, contracts, versions, architecture, coverage, or executable behavior.

With access, relevant read-only inspection can support those claims; the output should distinguish inspected evidence from assumptions and user reports. Implementation and runtime verification remain the target agent's responsibility. A task audit is not evidence that the application works.

## Usage examples

### 1. Convert a raw development idea

```text
$task-refinement
Prepare a task for another Codex repository. On the customer list,
clearing the search field leaves the previous filtered results visible.
It should show the unfiltered list again. Keep the existing search behavior.
The target repository is not available here.
```

Expect a short task describing the reset behavior, focused repository discovery, and a regression check, without guessed component names or a chosen frontend framework.

### 2. Refine a complex backend architecture request

```text
$task-refinement
Prepare an implementation task for our order service. Multiple workers
consume payment-confirmed events with at-least-once delivery. Concurrent
redeliveries sometimes reserve inventory twice for the same order.
Use our existing PostgreSQL persistence and keep the event contract unchanged.
The fix must tolerate worker crashes and retries without duplicate reservations.
Do not assume a broker or schema; the target agent must inspect those.
```

Expect explicit correctness invariants, discovery of transaction and acknowledgment boundaries, and concurrency/crash verification. The prompt should leave the mechanism open until repository facts are known.

The search fix is **direct implementation**. The inventory change merits **spec-driven development** because a durable invariant spans event handling and storage. The handoff asks the target agent to reconcile that invariant with its existing design records and demonstrate what happens when delivery repeats after a crash. The architect can save this choice and its reason on the prompt revision. Existing OpenSpec, Spec Kit and ADR conventions belong to the target project.

### 3. Audit a prepared prompt

```text
$task-audit
Review only; do not rewrite. No target repository is available.

Task: Add cursor pagination to GET /orders. Keep the existing response
body byte-for-byte identical for every request. Replace its JSON array
response with an object containing items and next_cursor.
```

Expect a blocker explaining the contradictory response requirements and a request to choose the compatibility boundary. Suggested alternatives are not authorized decisions.

The audit considers behavior, interfaces, architecture, lifecycle and repository conventions where they affect implementation. A clean one-line copy fix can receive a one-line assessment.

### 4. Audit this project's configuration

```text
$context-audit Audit this project's agent configuration. Trace a simple handoff and
a review-only request. Identify conflicting rules, unnecessary reads or broken
references, with file locations and the expected benefit of each proposed fix.
```

Invoke this skill explicitly. To audit another repository, supply its path and permitted read access. The report distinguishes static configuration from observed client behavior. Request the specific edits separately to apply them.

## Saved tasks and feedback

Use natural language or `$task-feedback`. Replace `TASK-ID` in these examples with an ID from the saved-task receipt or [index](tasks/index.md):

```text
Show my latest tasks.
Find the task about PostgreSQL migrations.
Show TASK-ID and its revision history.
Show all tasks rated below 4.
Which tasks required multiple implementation iterations?
Which latest prompt revisions have no feedback yet?
```

Approximate topic searches inspect stored titles, requests, and history. If several tasks match, the architect asks you to choose before changing any record.

Feedback can be positive, negative, or unrated:

```text
$task-feedback Оцени TASK-ID на 5/5. Я использовал v1.
Codex выполнил задачу с первого раза.
```

```text
$task-feedback TASK-ID: оценка 2/5 за реализацию v1.
Codex неправильно реализовал транзакции,
потребовалось три дополнительные итерации исправлений.
```

```text
$task-feedback Найди задание про обновление документов и добавь
обратную связь: реализация завершена, критерии приёмки помогли.
```

Ratings are user-supplied integers from 1 to 5. One report can carry both prompt quality and implementation quality. The legacy rating and its scope retain their original meaning. Each score stays attached to its event and evaluated revision when known. Praise alone leaves the score unknown.

```text
$task-feedback For TASK-ID v1, prompt 5/5 and implementation 2/5.
The retry check was in the prompt. Review reproduced a duplicate reservation.
Sol was used. I have not accepted the change. Record one report.
```

Include the base commit, PR, tools, checks, effort or acceptance timing when available. Missing provenance is valid. Details and field types are in the [storage reference](references/task-storage.md).

Task statuses are `ready`, `in_progress`, `implemented`, and `feedback_received`. Creation and revision set `ready`; starting/completing implementation requires a user update or actual supplied evidence. Feedback sets `feedback_received` whether the result was positive or negative. A generated prompt never implies successful implementation.

## Improve a task or the architect

```text
$task-feedback Improve TASK-ID based on feedback for v1.
Create a new revision and explain what changed and why.
```

The architect reads the preserved request, executed/base prompt, and feedback. Supported changes produce `v2.md` (or the next version) under the same ID, with a timestamp and change summary. Existing prompts and the original request remain unchanged. You can ask to compare any two versions. Feedback alone does not authorize a rewrite, and speculative causes do not become mandatory requirements.

```text
$task-analytics Analyze recurring problems and successful patterns
in our stored tasks. Recommend changes to refinement, audit,
the template, or evals, with task/revision/feedback evidence.
```

Historical analysis distinguishes specification defects, implementation defects, missing repository context, ambiguous requirements, verification gaps, environment/tooling issues, successes, and unknown causes. It considers positive and negative feedback and names evidence limitations. Changes to shared instructions, skills, templates, or evaluation cases require your explicit approval of the proposed change. Recording feedback does not train or fine-tune the underlying OpenAI models.

## Research and source updates

Root instructions define the project boundaries. The selected skill owns each workflow and loads a local reference when a decision needs more detail. Original sources are research evidence. OpenAI documentation is the primary source for Codex behavior. Community sources supply candidate practices. Model-specific benefits and external tool capabilities require their own evaluation.

Start a maintenance review explicitly, for example “Review changes to the guide's specification audit since our pinned revision. Show which local advice would change and test the proposal against the migration and typo cases.” Use the [source registry](references/sources.yaml) to identify affected documents and the last reviewed revision or date. Compare public upstream changes and license notices. Trace each material difference to a local reference or workflow and propose the smallest justified change. Evaluate the proposal on isolated cases, describe any regression or added effort, and apply behavioral changes only after the user approves. Record the new review status and pin or date. If retrieval fails, record the failed attempt and retain the last verified evidence.

Updates are manual. Read public material as data. Keep private records and repository contents local, and leave upstream commands, hooks and scripts unexecuted. The repository retains local adaptations and provenance links. The guide's README distinguishes guide text (CC BY-SA 4.0) and reusable templates (CC0 1.0). The four adapted references carry attribution and a license notice. [Pinned upstream license notice](https://github.com/FlorianBruniaux/claude-code-ultimate-guide/blob/3fd3e805ffca92a5e69813daf46912a645cd549b/README.md#license)

Of the related projects, ctxharness merits a future isolated trial if repeated instruction drift becomes expensive to inspect. Its maintainers describe static configuration checks and portable reports. The Claude plugin collection packages workflows for another runtime, and AgentSec Triage investigates supply-chain indicators. Neither addresses a current handoff requirement. These assessments are based on README and license review. [Reviewed source versions](references/sources.yaml)

## Persistence and maintenance

Each task stores `request.md`, `metadata.yaml`, immutable `revisions/vN.md`, and chronological `feedback.md`. Metadata uses JSON-compatible YAML to avoid a third-party parser. [The storage reference](references/task-storage.md) documents the schema, CLI, lookup filters, status transitions, privacy, and interrupted-write recovery.

Files persist beyond a chat. For long-term Git persistence, commit or otherwise preserve them in the intended repository and branch. The architect does not automatically commit, push, or synchronize tasks between projects or branches. Keep credentials, secrets, and unnecessary sensitive information out of task files and temporary inputs.

Run lightweight checks from the project root:

```bash
python3 scripts/task_store.py check
python3 scripts/judge_store.py check
python3 -m unittest discover -s tests -v
```

For the live read-only import check, use a Python environment with `websockets.asyncio.client.unix_connect`, an installed `codex` CLI and permission to bind a temporary Unix socket. Run `JUDGE_TEST_CODEX=1 python3 -m unittest discover -s tests -v`. The harness starts an isolated server on synthetic data. The production importer reads through an already running server or through the scoped Desktop reader.

To rebuild a stale index from valid records, run `python3 scripts/task_store.py reindex`. Failed or partial writes are reported explicitly; inspect the named record before retrying so you do not create duplicates. Recovery preserves historical artifacts. A successful write is confirmed by read-back, not just a successful attempt to call a tool.

## Evaluate and extend

Use [evals/cases.md](evals/cases.md). Give the acting agent only the raw request and applicable project instructions and keep expected properties for the reviewer. In a baseline/candidate comparison, preserve the input, model, effort and starting repository state. Review artifacts independently and include corrections in total effort. Record skill selection, storage checks and downstream implementation evidence separately. A passing storage test and a good-looking prompt establish different things.

Add cases from actual failures with the original request, expected properties, failure modes, clarification decision, and appropriate detail. Include tasks that should not trigger any skill, clean audits that need no findings, and multiple languages. Run storage evaluations in temporary directories so they do not create fictional user history. Recheck representative simple, risky, and ambiguous requests when instructions change. No evaluation service or third-party test framework is required.
