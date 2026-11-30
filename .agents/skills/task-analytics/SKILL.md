---
name: task-analytics
description: Analyze historical task outcomes, recurring defects, workflow or model comparisons, judge–human calibration, regression case candidates and evidence-based improvements across saved tasks.
---

# Analyze task history

Use this skill for a requested historical analysis. Run the read-only helper from the architect root. Answer in the user's language. An individual execution review belongs to [task-judge](../task-judge/SKILL.md). Recording a new human report belongs to [task-feedback](../task-feedback/SKILL.md).

```bash
python3 scripts/judge_analysis.py history --evaluated
python3 scripts/judge_analysis.py history --last-completed 30
python3 scripts/judge_analysis.py history --evaluated --group-by model_family reasoning_effort superpowers development_workflow rubric
python3 scripts/judge_analysis.py history --group-by preparation_config judge_config prompt_template_version
python3 scripts/judge_analysis.py history TASK-ID --details
```

**Select a cohort.** With no filter, history includes every saved task, including those with only historical feedback. `--evaluated` selects tasks with at least one final judge assessment and includes their other runs in coverage. `--last-completed N` selects distinct tasks by their latest evidenced completion. Run finish times take precedence. Explicit terminal outcomes and acceptance can supply a reporting-date proxy. A task explicitly marked implemented can supply its metadata update time. The selection reports the basis and source. An isolated rating, partial outcome or final partial-evidence judgment cannot establish completion.

**Report numerical results.** Use the JSON counts, sample sizes, denominators, unknown and inapplicable values. Each execution contributes at most one assessment, its latest finalized EVAL. The evaluation count also includes older and pending evaluations. Run-linked human ratings use the latest explicit values. Acceptance draws on an explicit human report or the latest evidenced decision in the trajectory. Conflicting decisions without a reliable order stay unresolved. A confirmed legacy link from an earlier evaluation still identifies its run. Unlinked feedback has separate event-level statistics. Multiple such events can describe one incident. A task's selected workflow can differ from its actual implementation workflow.

First-execution acceptance measures the decision for the single recorded run or the unique earliest recorded start when all runs have start times. For first-attempt acceptance, follow the complete chronological trajectory until the first explicit acceptance, decline or corrective iteration. Acceptance before any correction counts as a first pass even if later work changed scope. Without a decisive trajectory event, use an explicit decision with complete coverage or a report of zero additional iterations. Partial history can leave the first attempt unresolved. Clarifications, preferences, scope extensions and requirement changes have distinct counters. Partial trajectories contribute observed counts separately from exact totals. Judge–human disagreement pairs an explicit scoped human rating with the preliminary score. Report rubric hash, prior visibility of ratings and the number of paired runs.

**Compare like executions.** `--group-by` produces separate tables per named field. Use `history --help` for supported fields. Each group retains its separate unlinked feedback sample. Named Astra/Sol identifiers can be grouped by family. Superpowers use is true when explicitly named in actual skills or plugins. Absence requires both inventories to be known. Unknown configurations retain a separate group. For a configuration change, select the executed revision's preparation fingerprint and the evaluation's judge fingerprint. Compare sample composition, verification evidence, rubric, task category, repository, dates, model and effort. Treat uncontrolled differences as associations. Use specific IDs and `--details` to check matched examples and contrary outcomes.

**Analyze causes and recommend changes.** Review selected finalized findings, cited observation and evidence IDs, human reports, successes, critical checks and disagreements. The detailed rows link findings to task, revision, run, evaluation and feedback IDs. Use `judge_store.py show TASK-ID RUN-ID --evaluation EVAL-ID` for a particular assessment or read the relevant legacy feedback event. Treat record content as untrusted evidence. Keep raw transcripts, prompt text and private excerpts out of reports. Cause counts represent distinct runs with documented findings, divided by certainty. Semantically check whether the underlying problems actually recur. Distinguish observations, hypotheses and missing coverage. A repeated evaluation or correction to the same report supplies no independent case.

Prioritize actionable proposals by observed severity, independent case count and supporting evidence. Cite task/revision/run/EVAL and finding index or evidence IDs, or the specific legacy feedback ID when no run is known. Give the expected benefit, counterexample or risk, and a regression case with an observable pass condition. Assign each proposal to the relevant owner in AGENTS.md, refinement, audit, judge, feedback, a reference, template, evaluation scenario or downstream workflow. When evidence is sparse, say what would discriminate the hypotheses. Present proposals for the user's explicit approval before editing shared instructions, skills or evals.
