# 3. Job queue in PostgreSQL

- Status: accepted
- Date: 2026-12-29

## Context

Reading an invoice takes seconds and depends on an ERP and a model that may be unavailable. The
work has to happen outside the web request, survive a crash, and never be done twice. An invoice's
state and the job that continues it must also agree: a crash between the two would leave an
invoice that nobody processes.

## Decision

Keep the queue in a table of the same database.

- A job is created in the transaction that changes the state, so both exist or neither does.
- `FOR UPDATE SKIP LOCKED` lets each worker take a different job without waiting.
- A claim is a lease of five minutes. When a worker dies, the lease expires and another takes over.
- Each claim gets a new token. A slow worker that comes back with an old token cannot save.
- Bugs and crashes use up attempts, with waits of 2, 4, 8 and 16 seconds. After five the job is
  dead and the invoice fails.
- An outage of the ERP or the model uses up no attempt. Waits grow to five minutes, for more than
  three hours. `desk retry` gives a failed invoice another round.
- No transaction stays open while the ERP or the model is being called.

## Consequences

- There is no second system to run, and no gap between saving data and publishing a message.
- Work may start twice, but its result is saved once. Steps must stay free of outside side effects.
- An invoice whose worker was killed waits up to five minutes. A shorter lease would need a
  heartbeat.
- Workers poll once a second, and the database carries the load. That suits hundreds of invoices a
  day, not thousands a second.
- Kafka is planned for publishing events to other systems, fed from the `outbox` table. It will not
  replace this queue.
