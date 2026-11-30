# Prompting principles

Use this reference when maintaining prompt or skill instructions for GPT-6.2 Astra and Sol. Model selection belongs to the client. The [source registry](sources.yaml) records review dates and limitations for `oai-model`, `oai-astra`, `oai-skills`, `oai-instructions` and `oai-eval`.

## Official recommendations

### Clear outcomes, context, autonomy, and coding constraints

State the desired completed outcome and the decisions needing user input. Allow reasonable, reversible assumptions within authorized scope. Give readers enough context to understand the final artifact independently. Describe repository conventions and behavior callers rely on; favor readable code, existing logic, and necessary changes over extra abstractions. Verification should establish completion, and new tests should address a request, repository requirement, or uncovered regression. These are adapted from [GPT-6.2 prompting guidance](https://developers.openai.com/api/docs/guides/latest-model#prompting-best-practices).

### Focused skills and proportionate instructions

Keep skill descriptions narrow enough to distinguish their workflows. Revisit accumulated instructions as models improve: long mandatory reading lists and elaborate itineraries can waste context or constrain useful judgment. Load supporting detail only when relevant. Define completion and decision boundaries without inserting routine approval stops. The article also cautions that guidance useful to one model can overconstrain another. See [Rethinking skills and prompts for GPT-6 Astra](https://developers.openai.com/blog/rethinking-skills-and-prompts-for-gpt-6-astra).

### Project conventions and progressive disclosure

Repository skills live under `.agents/skills`; each requires `SKILL.md` with YAML `name` and `description`. Codex uses the description for selection and loads the body when needed. Supporting resources and UI metadata are optional. See [Build skills](https://learn.chatgpt.com/docs/build-skills) (the current destination of the [Codex skills documentation](https://developers.openai.com/codex/skills)).

Codex discovers project `AGENTS.md` guidance along the path to the working directory, with more specific guidance taking precedence. Keep this project's permanent rules at its root and task-specific procedures in the selected skill. See [Custom instructions with AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md).

### Evaluate behavior

Define success before iterating. Capture actual inputs, runs, and artifacts; combine structural checks with qualitative review. Test whether a skill triggers when appropriate and stays out of unrelated work. Start with a small set of meaningful checks, then expand from observed failures. See [Testing Agent Skills Systematically with Evals](https://developers.openai.com/blog/eval-skills).

## Project-specific design decisions

These are local choices, not claimed OpenAI requirements:

- Separate task creation from explicit audit so a request for feedback does not silently authorize a rewrite.
- Define completion per request. Refinement delivers the verified saved prompt and receipt. An audit delivers a readiness assessment. Explicit architect-maintenance requests include the requested repository edits and checks.
- Treat user statements as supplied context, not independently verified evidence. With no repository, turn technical unknowns into discovery instructions; never fill gaps with invented files, schemas, versions, or coverage.
- Resolve material product decisions with the user. Let the target agent investigate repository facts and choose mechanisms compatible with confirmed constraints.
- Keep optional recommendations visibly optional. Requirements must come from user intent, confirmed constraints, or the correctness of the requested behavior.
- Use a flexible output template and manual transfer. A Python standard-library helper persists tasks locally. Detailed storage guidance is consulted for the operation at hand.

## Heuristics requiring empirical validation

- A few paragraphs often suffice for a localized fix; migration or concurrency work usually benefits from explicit invariants and failure cases. Judge sufficiency from downstream outcomes, not word counts.
- Acceptance criteria framed as observable behavior should leave more implementation flexibility than unverified algorithms. Compare actual handoffs to see whether that reduces rework.
- One focused question can be more useful than a long intake questionnaire. Track unnecessary questions as well as missed blockers.
- Review short prompts for missing context and long prompts for invented obligations. Neither brevity nor length proves quality.
- Manual dry runs are useful initial evidence, not a model benchmark. Repeat representative cases on the models actually used, record configuration and limitations, and add regressions when a real handoff fails.

Use [the evaluation cases](../evals/cases.md) to test these heuristics. No chain-of-thought transcript or artificial reasoning template is required.
