# Specification completeness

Use these questions to audit a prepared task when two plausible implementations could produce materially different results. An issue earns a finding through its effect on correctness or cost. For a spelling change, the exact label, location, preservation of behavior and a rendered check may settle everything.

| Dimension | What could a competent implementer still get wrong? |
| --- | --- |
| Behavior | Which input or event triggers the change? What output or persisted state should follow, including relevant empty, repeated or failed operations? What observation distinguishes success? |
| Interface | Which callers, data shapes, errors or compatibility promises depend on this change? Must two components agree on identity, ordering or ownership? |
| Architecture | Which boundary owns the behavior and what should discovery establish before choosing a mechanism? Preserve explicit exclusions and reuse compatible existing mechanisms. |
| Lifecycle | During mixed-version rollout, interruption, recovery or deprecation, what must stay usable? Which follow-up or ownership decision affects the lifetime of the contract? |
| Culture | Which applicable project instructions, test conventions or design records define acceptable work here? Point the implementer to discover them if their contents are unknown. |

For example, a migration that says “backfill all rows” while old writers remain active leaves a real question about rows created during the backfill. A missing migration filename is usually discoverable. Cite the first gap with its consequence and give the second as a discovery step only if needed. Compare a historical revision with its original request and contemporaneous amendments. A later change in policy does not establish an earlier defect.

These dimensions are adapted from the guide's audit, which credits Hamidreza Saghir for the five-layer framework. The local severity scale and applicability test belong to this project. These local questions and examples adapt ideas from Florian Bruniaux’s *Claude Code Ultimate Guide* for Codex task handoffs. This reference is available under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). [guide-spec-audit](https://github.com/FlorianBruniaux/claude-code-ultimate-guide/blob/3fd3e805ffca92a5e69813daf46912a645cd549b/tools/spec-completeness-audit.md)
