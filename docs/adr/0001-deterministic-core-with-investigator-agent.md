# 1. Deterministic core with an investigator agent

- Status: accepted
- Date: 2026-12-27

## Context

An invoice that does not match its order needs two kinds of work. Finding the mismatch is
arithmetic with fixed rules. Explaining it means reading contracts and emails whose content
cannot be predicted. Mistakes affect payments.

## Decision

Matching rules are plain code, and no model does arithmetic or decides about money. When the rules
find a discrepancy, an agent with read-only tools looks for the cause and returns a cause, quoted
evidence and an action from closed lists. A person makes every decision.

A simpler flow, one model call with a fixed set of documents, is built first and kept as the
baseline. The agent has to beat it to become the default.

## Alternatives

- **Fixed flow only.** Cheaper and predictable, but it only sees the documents chosen in advance.
- **Agent in charge of everything.** Less code at first, but arithmetic becomes unreliable and
  runs become harder to repeat and test.

## Consequences

- Detection and investigation are measured separately, so a failure can be traced to one of them.
- Two investigation paths must be maintained, sharing one output format.
- If the agent does not win, that result is published and the simpler flow ships.
