---
name: task-refinement
description: Prepare or rewrite an engineering task for handoff to another Codex project.
---

# Task refinement

Write the task as the downstream engineer's first look at the problem. Include the desired outcome, supplied evidence, binding constraints and a way to tell when the work is done. Preserve the user's choice of implementation, investigation or design. A localized change often fits in a paragraph. Use the [template](../../../templates/implementation-task.md) when several decisions or verification steps need structure.

Decide which reported facts can travel with the prompt. Attribute user observations, distinguish confirmed contracts from inspected repository evidence, and label consequential assumptions. Keep optional ideas optional. If the repository is unavailable, delegate the smallest discovery that resolves an implementation choice. Include the relevant invariant, contract or example in the handoff itself. For changes spanning boundaries, consult [context selection](../../../references/context-engineering.md).

Choose direct implementation for a localized change with a known outcome. For durable contracts, cross-component decisions, data integrity or rollout risk, describe the behavior and checks the implementer should reconcile with the target's existing specification or ADR process. Keep design decisions that depend on the target there. [Workflow selection](../../../references/development-workflows.md) gives examples for borderline cases. An investigation or design request keeps its original deliverable.

Before finalizing, compare the handoff with the source request. Preserve caller-visible behavior and explicit exclusions. If the user says to keep existing behavior, verify it against the target. A button label alone cannot establish what its handler does. Give the implementer room to discover mechanisms and choose a compatible fix. Include a failure case when it changes what a correct result looks like. For example, a resumable migration needs an observable interruption-and-resume check. Ask a focused question when an unresolved product choice blocks the handoff. Label requested interim drafts and save them separately only on request.

## Finish the handoff

Use the local helper from the architect root. Prepare sanitized UTF-8 input files. For a new task, run `python3 scripts/task_store.py create --title TITLE --request REQUEST_FILE --prompt PROMPT_FILE`. For implementation work, pass `--workflow direct` or `--workflow spec_driven` together with `--workflow-rationale "reason"` on create or revise. Omit both when inapplicable. Include known repository or category when useful. Pass the actual preparation model and effort when available. The helper captures the original Architect chat from CODEX_THREAD_ID or an explicit --origin-thread. For an existing task, inspect its request and base revision and run `revise ID --based-on N --prompt PROMPT_FILE --summary SUMMARY` with relevant `--feedback-id` values. Resolve ambiguous matches before writing.

One finalized prompt gets one save, including when audit or feedback calls this workflow. Read the selected revision back with `show ID --revision N`. Compare its body with the intended handoff. Return `handoff_prompt` from this verified record verbatim in one copyable block, including the store-generated final two lines `Task ID: …` and `Task revision: vN`. Put the storage receipt and path outside the block. When reissuing an older unmarked prompt, the helper adds its verified identity to the transferable copy. The archived revision keeps its original bytes. The user copies the prompt to the execution chat, then returns here with its deep link for `$task-judge`. For revisions, explain significant changes or identify an unchanged version. If a write fails, preserve the prompt and report the verified state before retrying. Consult [storage](../../../references/task-storage.md) for schema details, optional fields and recovery.
