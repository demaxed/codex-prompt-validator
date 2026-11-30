# Implementation task template

Select the headings that help someone act in the target repository. For a local fix, a title and a paragraph with the trigger, expected behavior and verification often suffice. For a risky change, use the sections that carry distinct decisions or evidence. Replace these notes with content in the user's language.

## Task

Name the change or investigation.

## Objective

State the requested result and who benefits. For analysis-only work, specify what the report should establish.

## Context

Include the reported symptom, example or inspected evidence that the reader needs to understand the change. Label material assumptions.

## Requirements

Preserve binding behavior, explicit decisions and exact identifiers.

## Constraints

Capture applicable compatibility, architecture, performance, data integrity, privacy or operational limits.

## Scope

Identify the affected behavior and authorized deliverable.

## Non-goals

Include explicit exclusions that could otherwise be missed.

## Repository Discovery

Name the unknown the implementer can resolve locally and explain how it bears on the change. Include relevant contracts or examples directly in the handoff.

## Development Workflow

For a change to a durable contract, identify the invariant and the target project's existing specification or design convention to reconcile. Leave the design and mechanism to the implementation repository. A localized change can proceed directly.

## Acceptance Criteria

Describe what a user, caller or operator could observe. Include a relevant failure or recovery case when correctness depends on it.

## Verification

Use the target repository's conventions to establish those conditions. Ask for the checks performed, their results and material evidence gaps.

## Implementation Evidence

For a consequential decision, ask for the chosen design, material alternative or tradeoff, affected specification, verification results and any residual risk or assumption that the checks could not settle. Combine this with Verification when that is clearer.

## Open Questions

Reserve for blocking product decisions in a requested interim draft. Resolve them with the user before a final handoff.
