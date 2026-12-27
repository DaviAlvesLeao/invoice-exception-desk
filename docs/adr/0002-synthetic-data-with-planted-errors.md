# 2. Synthetic data with planted errors

- Status: accepted
- Date: 2026-12-27

## Context

Measuring an investigation needs invoices whose true cause is known, together with their orders,
receipts, contracts and emails. Companies do not publish such data, and public invoice datasets
contain only the invoice.

## Decision

Generate whole purchase stories from a fixed seed. Each story starts clean, then one known error
is planted and the answer is recorded at the same moment. The answer key is stored apart from
everything the system can read.

Some stories are built to mislead: a price increase the buyer refused, a cancelled invoice that
looks like a duplicate, emails that contradict each other, and instructions aimed at the model.

## Alternatives

- **Label real invoices by hand.** More realistic, but private, slow, and missing the emails.
- **Ask a model to write the data.** More varied text, but labels would need checking one by one,
  and the same kind of model would write and solve the test.

## Consequences

- Labels are exact, runs are repeatable, and the data can be published.
- A system could learn the generator's habits. A reserved `test` split and 20 handwritten invoices
  reduce that risk but do not remove it.
- Scores describe this dataset. They do not predict accuracy at a real company.
