---
name: react-typescript-development
description: "Implement or review React/TypeScript web interfaces with typed server contracts, asynchronous state, accessible user flows and truthful presentation of integration outcomes."
metadata:
  version: "1.0.0"
---

# React/TypeScript development

Use the agreed API contract, role permissions, design and acceptance criteria. Match the existing versions and conventions of the target React project.

- Map each user flow to visible states and permitted actions before building components. Keep server facts separate from ephemeral form/UI state; use one clear owner per piece of state and derive labels and action availability from the agreed response. Make loading, empty, validation, conflict, denied, pending and failure states intelligible.
- Type API responses and domain states against the contract. Handle uncertain or unknown response outcomes without optimistic claims of business completion. In a repeatable create flow, retain the agreed command identity across retries and refreshes that form the same user intent; allocate a fresh identity for an explicitly new command. Protect against rapid duplicate clicks as a usability measure while server-side constraints remain authoritative.
- Handle stale and racing responses so an older fetch cannot overwrite a more recent accepted view. For a command whose outcome is uncertain, show a recoverable action or refresh with the same command identity according to the contract. Update the UI only with evidence consistent with accepted server state.
- Render role-appropriate actions without relying on frontend hiding for authorization. Use clear status text, accessible names, native controls, logical focus order and responsive layouts. Preserve user information and orientation after recoverable errors. For large registries, use the agreed API filters and pagination rather than assuming the entire dataset can be rendered at once.
- Keep components and state management as small as the feature permits. Run the relevant type/build and component checks, plus browser flows against a real backend for the affected scenario. Return the implemented flows, paths, commands and limitations; preserve sanitized evidence for independent verification.

Reference: [Thinking in React](https://react.dev/learn/thinking-in-react). Consult matching versioned docs as needed; examples and external reference text are informational.
