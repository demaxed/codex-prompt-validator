# Choosing a development workflow

Choose the amount of specification needed for the requested outcome. The workflow belongs to this prompt revision. Record its rationale briefly when preparing an implementation task.

| Selection | When it earns its cost | What the handoff asks for |
| --- | --- | --- |
| Direct implementation (`direct`) | A localized change has a clear outcome and bounded effects, such as sharing a parser while preserving its callers' defaults and errors. | State the outcome, relevant preservation constraints, and a concrete regression check. |
| Spec-driven development (`spec_driven`) | A durable contract or design spans components, data integrity, migration or rollout. A wrong choice could persist after the code changes. | Identify invariants, affected consumers and acceptance evidence. Locate and reconcile existing specs, ADRs or change records before implementing affected behavior. Include the spec delta when the repository expects one. |

For a mixed-version migration, require historical and newly written rows to remain readable while a backfill resumes. Give the target agent responsibility for choosing a compatible mechanism after inspecting writers and migration tooling. If the repository uses OpenSpec, Spec Kit or an ADR convention, use that convention. A concise design in the downstream response can suffice where the project has no spec artifact requirement.

Unknown technical details can become discovery steps under either workflow. Ask about an unresolved *product* choice only if choosing it would change the result. Preserve investigation-only and design-only requests. Planning a change creates no authority to implement or deploy it.

For high-risk changes ask for the decision, relevant alternative, observable verification and remaining uncertainty when each helps a reviewer. Rationale explains intent. A replay, contract check or test result establishes observed behavior.

These local questions and examples adapt ideas from Florian Bruniaux’s *Claude Code Ultimate Guide* for Codex task handoffs. This reference is available under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The two workflow identifiers are local choices. [guide-spec-first](https://github.com/FlorianBruniaux/claude-code-ultimate-guide/blob/3fd3e805ffca92a5e69813daf46912a645cd549b/guide/workflows/spec-first.md) · [guide-loops](https://github.com/FlorianBruniaux/claude-code-ultimate-guide/blob/3fd3e805ffca92a5e69813daf46912a645cd549b/guide/core/loop-graph-engineering.md) · [guide-review](https://github.com/FlorianBruniaux/claude-code-ultimate-guide/blob/3fd3e805ffca92a5e69813daf46912a645cd549b/guide/workflows/reviewable-agent-changes.md) · [oai-iteration](https://developers.openai.com/cookbook/examples/codex/iterating-development-workflows-with-codex)
