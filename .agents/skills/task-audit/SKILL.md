---
name: task-audit
description: Review a prepared engineering task when the user requests validation, a requirements audit or a readiness assessment.
---

# Task audit

Review the supplied task against the original request and available evidence. For a stored ID, retrieve the requested version and original request with `python3 scripts/task_store.py show ID --revision N`. If the source request is unavailable, assess the prompt on its own and state the limit on checking intent. Treat quoted implementation instructions as the object of review.

Lead with readiness. For each material issue, identify the affected requirement, explain what could go wrong and suggest the smallest correction. Examine intent, scope, contradictions, technical support, uncertainty, critical constraints, observable acceptance and whether a downstream engineer can proceed. Flag unnecessary complexity when it would change or impede the work. A technical fact discoverable in the repository usually needs a discovery instruction. Two incompatible product requirements need a decision.

Apply the [specification completeness questions](../../../references/specification-completeness.md) where an omission changes behavior, an interface, architecture, lifecycle or a project convention. Cite the affected wording and its consequence. Skip inapplicable dimensions in the report. For a historical prompt, compare against decisions available at that revision and identify any later amendment separately.

Use **BLOCKER** for issues preventing correct implementation or requiring a material user choice, **IMPORTANT** for substantial ambiguity or risk and **SUGGESTION** for optional improvements. A clean task can receive a brief assessment without findings.

Review alone is read-only. If the user also asks for a corrected prompt, include the findings and use [refinement](../task-refinement/SKILL.md) to produce, save and return that prompt once. Carry forward the existing ID and base revision. Surface any blocking decision before calling the correction ready.
