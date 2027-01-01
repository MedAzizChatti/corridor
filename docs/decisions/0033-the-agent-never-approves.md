# 0033. The agent never approves, not even for a manager

- **Date:** 2027-01-01
- **Status:** Accepted (makes [0010](0010-durable-runs-proposals-exactly-once.md) and [0014](0014-agent-acts-with-user-permissions.md) precise)

## Context
ADR 0014 says that the agent works with its user's rights, and a manager may approve. ADR 0025 says that a hijacked model must do no harm. Together they leave a hole: text hidden in an order note could make a manager's agent approve something. The manager has the right, so a role check alone would let it through.

## Decision
- `approve_transfer_order` exists and needs the role `manager`. A dispatcher is refused by the registry, in code.
- For a manager, it lists what is waiting and points at the Approve button. It never approves.
- Every tool must declare its role. There is no default, so a new tool cannot forget it.
- The login cookie only says who the user is. The role is read from the database for every request and every run, so a changed role counts at once.
- A manager sees all waiting proposals. A dispatcher may withdraw their own.

## Alternatives considered
- **Let a manager's agent approve:** convenient, but one poisoned note would be enough to move trucks.
- **Hide the tool:** the model would have to invent a reason why it cannot approve. A clear refusal gives it the true one.

## Consequences
- An approval is always one click by a logged-in person, outside the conversation.
