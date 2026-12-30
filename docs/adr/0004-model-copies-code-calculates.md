# 4. The model copies, the code calculates

- Status: accepted
- Date: 2026-12-29

## Context

Suppliers print amounts and dates in different ways: `13.902,42`, `USD 1,359.08`, `27-Mar-2026`. A
language model can find them on any layout, but it can also convert a number wrongly or invent one,
and the result looks just as confident.

## Decision

The model returns every field as text, exactly as printed. Code does the rest:

1. Each value must be printed on the invoice. `PO-1804` is refused when the page says `PO-18047`.
2. Code converts amounts and dates, and refuses the ones with two readings, such as `1.234`.
3. Quantity times price must give each line total, and the lines must add up to the total.
4. An amount next to a minus sign, a bracket or another currency is refused, so a credit note or an
   invoice in euros is not read as a charge in dollars.
5. An item code with a space is refused. A small model tends to add the description to it, and the
   arithmetic cannot notice.

An answer with problems gets one more attempt, with the list of problems. After that the invoice
goes to a person, with the reasons.

## Consequences

- The same checks apply to any model, so a weaker one mostly sends more invoices to a person.
- The checks cannot see everything. A value printed elsewhere on the page, or a missing prefix on
  the invoice number, can pass. So can `359,08` copied from `1 359,08`, when thousands are separated
  by a space and every amount is cut the same way. The synthetic invoices contain neither signs nor
  such spaces, so the results say nothing about them. The measured rate is in the results.
- Real item codes with spaces would always go to a person.
- Scans are not supported, because they have no text to check against.
