# Choosing context for a handoff

Use this reference when relevant facts span files or components, or when auditing instruction scope. Start with the decision the next engineer must make. Include information that changes that decision and identify its source.

| Situation | Carry into the prompt |
| --- | --- |
| User reports an unexpected result | Trigger, observed result, intended result and which parts have been reproduced. Keep attribution where reproduction is pending. |
| Repository is readable | Inspect relevant instructions, call sites, contracts, tests and documentation. Retain exact identifiers and the narrow fact each supports. A passing command needs its actual result. |
| Repository is unavailable | Name the first discovery that resolves the uncertainty and what to preserve. For a public endpoint, locate its existing representation and compatibility checks. Leave unknown paths and commands open. |
| Change crosses components | Identify the shared invariant, where inputs enter, where state becomes durable and how a caller can observe success. Include compatibility, dependencies and failure evidence that affect the decision. |

For example, if duplicates are reported after redelivery, include the observed duplicate side effect and the retry invariant. Ask the implementer to find the acknowledgment and commit boundaries. A guessed broker adds a dependency the user never supplied.

In a configuration audit, trace the same request through the instructions in scope, skill routing and optional references. A long on-demand migration guide can cost an ordinary typo request nothing. An unconditional reference to it can impose work on every request. Verify relative links on disk. Report client selection or execution only if observed.

Official Codex instruction discovery and skill loading govern configuration claims. The community guide contributes the questions about information placement, duplication and staleness. These local questions and examples adapt ideas from Florian Bruniaux’s *Claude Code Ultimate Guide* for Codex task handoffs. This reference is available under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). [oai-instructions](https://learn.chatgpt.com/docs/agent-configuration/agents-md) · [oai-skills](https://learn.chatgpt.com/docs/build-skills) · [guide-context](https://github.com/FlorianBruniaux/claude-code-ultimate-guide/blob/3fd3e805ffca92a5e69813daf46912a645cd549b/guide/core/context-engineering.md) · [guide-context-audit](https://github.com/FlorianBruniaux/claude-code-ultimate-guide/blob/3fd3e805ffca92a5e69813daf46912a645cd549b/tools/context-audit-prompt.md)
