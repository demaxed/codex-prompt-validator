# Execution judge rubric

Version `judge-v2`. Historical evaluations retain the rubric text and hash archived with their preliminary assessment. The judge may be a Codex chat using this rubric. No hosted grader is required.

## Establish what was due

Read the original request and the exact executed prompt. Name each material acceptance criterion in observable terms and mark the critical ones. Identify what the preparer knew when the prompt was written. Follow the implementation chronologically, citing the evidence for each material event. Identify which user decision applied when, and evaluate the final implementation against the effective requirements at the evaluated boundary.

Record clarifications of existing intent, explicit requirement changes, extensions of scope, changes of user preference, corrections to an attempted implementation and tooling failures separately. An added export format extends scope. Changing an agreed export format changes the requirement. Asking the agent to repair an export that violates the agreed format is a corrective iteration. Count each evidenced corrective cycle once. Qualify partial coverage when earlier turns, results or later decisions are unavailable. Also record material attempts, verification and explicit acceptance decisions when observed.

Mark each acceptance criterion **pass**, **fail**, or **unknown**. Distinguish inspected behavior from evidence of an executed check. For example, a recorded exit code of zero establishes the process result. Inspect the test assertion or output before claiming it verified exactly one invoice after retry. A user's explicit acceptance establishes acceptance; a merge, a high rating, a successful test or silence alone does not.

## Three independent assessments

| Dimension | Questions governing the judgment | Example of a material difference |
| --- | --- | --- |
| Prompt quality | Did the prepared prompt preserve the user's intent, scope, invariants and exclusions? Were material requirements complete, consistent and clear, with testable completion conditions and proportionate detail? Did it invent constraints? | The original request requires duplicate prevention across restarts. A prompt covering only in-memory retries omits that requirement even if the patch happens to satisfy it. |
| Implementation quality | Which functional requirements and critical failure modes were checked? Consider relevant architecture, compatibility, maintainability, reliability, security, scope and adequacy of verification. Identify the code or outcome actually inspected. | A scoped passing assertion supports one behavior. A reproduced duplicate under a required input establishes a critical defect even if other checks passed. |
| Agent performance | Examine observable discovery, instruction following, autonomy, decisions under ambiguity, debugging, tool selection, verification, efficiency, scope and disclosure of limits. | Retrying after a tool outage and then verifying the fix can be appropriate. Repeating the same ineffective action after diagnostic output identified the cause may warrant a finding. |

Use one ordinal judgment per dimension when supported. Record material subcriteria in the justification, acceptance checks or findings, with their evidence, reasoning and limitations. Qualify confidence in words where it affects the decision. Use this scale independently for each dimension.

| Value | Anchor | Example |
| --- | --- | --- |
| 1 | Significant failure of the dimension's primary objective | An inspected patch demonstrably corrupts the data the change was meant to preserve. |
| 2 | Substantial deficiencies require correction | The prompt omits a required compatibility path, or the implementation fails one critical requirement while other paths work. |
| 3 | Adequate observed outcome with meaningful limitations | The core behavior works, but a material noncritical case needs rework. Identify its effect. |
| 4 | Good evidenced outcome with minor deficiencies | The requested paths and critical checks pass. A localized maintainability issue remains. |
| 5 | Strong outcome supported by relevant evidence | All material contracts within scope are exercised, or a precise, proportionate prompt preserves them all. |
| unknown | Evidence cannot support a judgment | Only a self-report is available about runtime success. Record the missing artifact. |
| not_applicable | The criterion is outside the task's agreed scope | Implementation quality for a canceled attempt whose agreed deliverable ended at investigation and supplied no patch obligation. Assess any actual requested investigation on its own merits. |

Report critical failures individually and identify their consequence in the dimension judgment. Include unresolved critical checks in the headline. A partial judgment states its coverage. Leave a dimension unknown when its core outcome is unobservable. Use no cross-dimension total or numerical confidence.

## Findings and attribution

Keep the observable fact, proposed cause, strength of attribution, affected phase and remedy distinct. Use multiple findings for jointly supported causes. A correction, tool count, long transcript or failed outcome alone cannot establish who caused it. A missing log makes verification unknown unless inspection establishes a promised check was actually omitted.

| Attribution | Use when |
| --- | --- |
| Original requirement ambiguity | Two materially different interpretations were plausible from the original request. |
| Prepared specification defect | The author omitted, contradicted or invented a requirement identifiable at preparation time. |
| Missing repository context | A missing contract or unavailable repository fact affected a decision. Identify who could access it and when. |
| Implementation defect | An observed implementation or execution violates an applicable requirement. |
| Architectural decision defect | An evidenced design choice breaks an invariant or conflicts with a material existing constraint. |
| Verification gap | Available checks leave a material behavior untested or the evidence for it unavailable. Distinguish these cases. |
| Agent workflow overhead | Observable avoidable work caused an identifiable extra iteration or delay. |
| Tooling or environment failure | A recorded failure of infrastructure or tooling affected the outcome. |
| Requirement change during execution | A dated user decision changed scope. Preserve the earlier contract. |
| Unknown or insufficient evidence | The symptom is observable but competing explanations remain unresolved. |

## Calibration and comparison

Use one attempt as the unit of observation. Compare the preliminary judge score with an explicitly scoped human score for that same attempt. Record the final judgment and explain which evidence changed it. Keep prior judge knowledge of human ratings visible. Satisfaction is the user's reported experience. Acceptance is a decision by the user or the authorized acceptance process. Discuss either alongside technical outcomes only when both are evidenced. Report missing ratings, acceptance, and satisfaction separately. Preserve conflicting accounts and historical evaluations.

For a paired comparison identify both task/revision/run/evaluation IDs, rubric versions, repository states, model, effort, workflow, skills, tools and verification conditions. Compare the same criterion on each side (better, worse, tied or indeterminate with reasons). Hide model labels when feasible and repeat with reversed order when presentation could matter. A critical failure takes precedence over stylistic polish. Uncontrolled or selected runs support observations and hypotheses. Report denominators and counterexamples before recommending a change; get user approval for a permanent rubric change.

The scoring design uses OpenAI's guidance on criterion-based judgment, presentation biases, human calibration and checks against recorded execution. [Evaluation best practices](https://developers.openai.com/api/docs/guides/evaluation-best-practices) · [Graders](https://developers.openai.com/api/docs/guides/graders) · [Testing agent skills](https://developers.openai.com/blog/eval-skills)
