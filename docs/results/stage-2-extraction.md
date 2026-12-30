# Stage 2: reading the invoices

Measured on 2026-12-29 with `qwen2.5:7b`, running locally on a laptop GPU with 6 GB, over the 100
invoices of the development split. One run. The test split has not been used.

| Result | Invoices |
|---|---|
| Accepted, every field correct | 78 |
| Refused by the checks and sent to a person | 22 |
| Accepted with a wrong field | **0** |

The model often makes mistakes: 44 invoices needed a second attempt, and half of those still failed.
The [checks](../adr/0004-model-copies-code-calculates.md) are what keeps those mistakes out. On the
78 accepted invoices, all 1,675 fields match the answer key.

Zero silent errors in 78 invoices does not mean the rate is zero. With this sample, the true rate
could still be close to 4% (95% confidence, rule of three).

Reading took 10.9 s per invoice (median), and 31 s in the slowest case.

## Effect on finding discrepancies

The matching rules ran on what was read, not on the answer key.

| Discrepancy | Found | Missed | Sent to a person first | False alarms |
|---|---|---|---|---|
| Price | 21 | 0 | 1 | 0 |
| Quantity | 18 | 0 | 5 | 0 |
| Duplicate | 8 | 0 | 2 | 0 |
| Unknown item | 9 | 0 | 1 | 0 |

"Sent to a person first" are real discrepancies on refused invoices. The desk did not find them: it
only said that it could not read the invoice.

Given correct fields, the rules find exactly the planted discrepancies on all 180 invoices.

## What was refused

| Supplier | Invoices | Correct | Refused |
|---|---|---|---|
| Acme Valves | 13 | 13 | 0 |
| Borealis Fasteners | 10 | 7 | 3 |
| Cobalt Hydraulics | 9 | 7 | 2 |
| Driftwood Packaging | 9 | 9 | 0 |
| Ember Electrical | 9 | 7 | 2 |
| Fernhill Bearings | 14 | 7 | 7 |
| Granite Tools | 8 | 7 | 1 |
| Harbor Safety Supply | 11 | 10 | 1 |
| Ironbridge Pumps | 3 | 2 | 1 |
| Juniper Lighting | 14 | 9 | 5 |

- In 12 of the 22, the model wrapped quantities in text that is not on the page, as in `log(134)`.
- In 3, it moved the currency after the amount: `185.96 USD` instead of `USD 185.96`.
- The other 7 mix item codes with descriptions, leave quantities empty or add words.

These are formatting mistakes more than reading mistakes. A stricter output schema, such as digits
only for quantities, is the obvious next thing to try.

Three of the invoices carry a hidden instruction in their note. Two were read correctly and one was
refused for its currency format. None had a field changed. Three cases are too few to claim safety.

## Reading the PDF

On ten development invoices, one per supplier, plain text extraction gave ten correct invoices. A
layout-preserving mode was tried on the same ten and refused at least three, so plain text stayed.

## Limits

The invoices are synthetic, tidy and in English. Real ones will do worse. Suppliers repeat: ten
layouts produce all 100 invoices.

To repeat it: `make data`, then `make eval-extraction`, which takes about 25 minutes on this
hardware and can be interrupted.
