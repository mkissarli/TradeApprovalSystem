# Trading Approval System

## Workflow Overview

```mermaid
stateDiagram-v2
    [*] --> Draft
    Draft --> PendingApproval: Submit
    PendingApproval --> Approved: Approve
    PendingApproval --> NeedsReapproval: Update
    PendingApproval --> Cancelled: Cancel
    NeedsReapproval --> Approved: Approve
    NeedsReapproval --> Cancelled: Cancel
    Approved --> SentToCounterparty: SendToExecute
    Approved --> Cancelled: Cancel
    SentToCounterparty --> Executed: Book
    SentToCounterparty --> Cancelled: Cancel
```

## How To Review

1. Install dependencies with `uv sync`.
2. Review the main workflow code, probably in this order.
   - `src/validus_trade/application/trade_workflow_engine.py`: Most of this class are wrappers around `_perform` for the specific action.
   - `src/validus_trade/domain/models.py`: The dumb domain objects with validations. `Trade` has some logic around history too.
   - `src/validus_trade/domain/workflow_rules.py`: The simple transition rules we have.
3. Review the executable scenarios in:
   - `tests/test_workflow.py`
4. All the other files like `__init__.py` and `exceptions.py`. These are mostly boilerplate/very simple.

## How to run

### Installation
We use `uv` for package management. We pick `uv` as its fast and modern. Alternatives include Poetry, which should be drag and drop, or a requirements.txt.

1. **Install uv** (if not already installed):
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   # or on Windows: powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```

2. **Sync Dependencies**:
   Navigate to the project root and synchronize the virtual environment:
   ```bash
   uv sync
   ```

### Running the Library 
Because this is a pure library (i.e. no attached services), the primary way to "run" and verify the workflow is by executing the test suite. The tests act as executable specifications for all case study scenarios.

Run the full suite using:
```bash
uv run pytest tests/ -v
```

### Development Tooling

Format the codebase using:
```bash
uv run black src tests
```

Run static type checking using:
```bash
uv run mypy src
```

### Deployment
Deployment is out of scope for this, but it would be handled by having this library and its consuming FastAPI service containerised using Docker, pushed to an AWS ECR registry, and deployed via a CI/CD pipeline.

### Usage Example
If you want to plug this library into an external driving adapter (like a FastAPI router or a local script), you can import and instantiate the engine as follows:

`notional_currency` and `underlying` use the `CurrencyCode` enum, which is backed by the IBAN currency-code list.

| Method | Workflow Action | Valid From | Actor | Result |
|---|---|---|---|---|
| `create_draft(requester_id, details)` | Create | New trade | Requester | `Draft` |
| `submit(trade_id, user_id)` | Submit | `Draft` | Requester | `PendingApproval` |
| `approve(trade_id, user_id)` | Approve | `PendingApproval`, `NeedsReapproval` | Approver who is not the requester for `PendingApproval`; original requester for `NeedsReapproval` | `Approved` |
| `accept(trade_id, user_id)` | Accept | Alias of `approve` kept for backwards compatibility | Same as `approve` | `Approved` |
| `update(trade_id, user_id, updated_details)` | Update | `PendingApproval` | Approver who is not the requester | `NeedsReapproval` |
| `cancel(trade_id, user_id)` | Cancel | `PendingApproval`, `NeedsReapproval`, `Approved`, `SentToCounterparty` | Requester or approver | `Cancelled` |
| `send_to_execute(trade_id, user_id)` | SendToExecute | `Approved` | Approver who is not the requester | `SentToCounterparty` |
| `book(trade_id, user_id, final_strike)` | Book | `SentToCounterparty` | Requester or approver | `Executed` |

```python
from datetime import date, timedelta
from decimal import Decimal

from validus_trade import (
    CurrencyCode,
    Trade,
    TradeDetails,
    TradeDirection,
    TradeWorkflowEngine,
    User,
)
from validus_trade.adapters import InMemoryRepository

# 1. Setup repositories
user_repo = InMemoryRepository(target_type=User, id_extractor=lambda u: u.user_id)
trade_repo = InMemoryRepository(target_type=Trade, id_extractor=lambda t: t.trade_id)

# 2. Seed users
user_repo.add(User(user_id="Alice_Requester", is_approver=False))
user_repo.add(User(user_id="Bob_Approver", is_approver=True))

# 3. Initialize the workflow engine
engine = TradeWorkflowEngine(trade_repo=trade_repo, user_repo=user_repo)

# 4. Scenario A: submit and approve a trade
today = date.today()
details = TradeDetails(
    trading_entity="Validus Fund I",
    counterparty="Bank B",
    direction=TradeDirection.BUY,
    notional_currency=CurrencyCode.EUR,
    notional_amount=Decimal("1000000"),
    underlying={CurrencyCode.EUR, CurrencyCode.USD},
    trade_date=today,
    value_date=today + timedelta(days=1),
    delivery_date=today + timedelta(days=2),
)

draft = engine.create_draft(requester_id="Alice_Requester", details=details)
submitted = engine.submit(trade_id=draft.trade_id, user_id="Alice_Requester")
approved = engine.approve(trade_id=submitted.trade_id, user_id="Bob_Approver")

# 5. Scenario B: update, reapprove, send to execute, and book
draft_for_update = engine.create_draft(
    requester_id="Alice_Requester",
    details=details,
)
submitted_for_update = engine.submit(
    trade_id=draft_for_update.trade_id,
    user_id="Alice_Requester",
)
updated_details = details.model_copy(update={"notional_amount": Decimal("1200000")})
needs_reapproval = engine.update(
    trade_id=submitted_for_update.trade_id,
    user_id="Bob_Approver",
    updated_details=updated_details,
)

# 6. Original requester reapproves the updated trade
reapproved = engine.approve(
    trade_id=needs_reapproval.trade_id,
    user_id="Alice_Requester",
)

# 7. Send to the counterparty, then book with the final strike
sent = engine.send_to_execute(
    trade_id=reapproved.trade_id,
    user_id="Bob_Approver",
)
executed = engine.book(
    trade_id=sent.trade_id,
    user_id="Alice_Requester",
    final_strike="1.1500",
)

print(approved.state)
print(executed.execution_details.strike)
print(executed.get_tabular_history())
print(executed.get_details_at_version(0))
print(executed.get_trade_differences(0, 2))
```

## Misc Notes
I decided to use Pydantic. Given Validus uses FastApi this seemed like a safe bet to be allowed, and makes it a lot easier to do the data validation we needed.

The case study is inconsistent about `Accept` versus `Approve`: the state-transition table separates them, but the example scenarios use `Approve` for both first approval and reapproval. I've gone with the examples, and use them interchangably.

## Architecture
### Why Hexagonal Architecture?
We pick a loose/light *Hexagonal Architecture* for a few reasons:

1) It's common in Finance.
2) Given Validus is a Python and Rust shop, this mimics how Rust ends up being used with Traits.
3) We were asked to think about extensions, and this makes it easy to consider different databases, and using a service.

This arguably isn't the best fit, that is probably the Event-driven architecture below. But given the constraints of a takehome, it is a good middle ground and one where we can easily change it to use a queue if needed in the future, without touching the sensitive buisness logic.

It also lends itself nicely to microservices, where each service can have its own domain logic and multiple adapters to access it.

### Vs Model-View-Controller
So why not a Model-View-Controller (MVC) pattern?

1) The traditional version of MVC tightly couples the Database and View into the logic, given we have a temporary memory store and no "view"/tooling, this would make it harder to switch later.
2) The tight coupling between the DB and model mentioned above also would make it harder to test the core "domain" logic. We would need to spin up a DB to do it correctly.
3) MVC basically blocks out the ability to easily make this a systematic process. It is tied directly to a UI, and we may want to automate this all and not have to think about that at all.

### Vs Layered Architecture

1) There is a lot of coupling between layers. Specifically, the DB and domain logic. Seeing as the natural progression of this is to add a DB, this could easily break the domain logic.
2) Traditional Layered Architecture often leads developers to develop "logic leaks". Business logic ends up in the DB layer as part of the optimisation process. Scattering logic around everywhere like this makes it painful to reason about and debug. Hexagonal architecture severs this link making it much harder to do.
3) Layered architecture makes you think about the problem in terms of the entire application, UI down to DB. In a finance related domain where millions of dollars may be on the line, this is not necessarily ideal. Hexagonal Architecture, forces the domain to be the main thought, and everything else acts as a plugin to that business logic.

### Vs Event-driven Architecture

1) Our current code is sync, and event driven is (almost always) async. The event driven architecture is the correct solution here, but for a takehome, even more excessive than this hexagonal approach. In a EDA you would have a central queue we push to that has independent workers to update the db with.
2) An event-driven architecture would be essential in any high throughput system or fault sensitive work. The use of a queue, such as Kafka, means that if a downstream service is down, the queue holds the message and we don't lose data. Additional the queue means we can scale horizontally easily, as well as put in rate limiting to avoid overwhelming downstream services if there is a sudden burst of data. If something were to break, Kafka at least, allows us to replay the events to recover.

## Extensions 

### Adding a Queue and making this Async
Currently our system is sensitive to three things:
  1) High throughput, blocking the db.
  2) A downstream issue blocking us.
  3) An error causing the system to break.

There are two places we can stick the queue.
  1) Between the user and the engine. Here we have a service put *Commands* onto a Kafka queue, and we run a worker that consumes the queue as a `TradeWorkflowEngine`. This protects us from a sudden burst of data, and allows us to horizontally scale the workers as needed. Kafka lets us replay these events if needed.
  2) Between the engine and the external world. Here we have the engine publish *Events* to a Kafka queue, and a worker consumes the queue and updates the downstream consumers. This protects us from a downstream issue blocking us like a slow API. 

Using Kafka specifically means, if the queue dies, we don't lose data, and can replay any events we need to recover, due to Kafka's built in replication.

If we need real time data, we can use Kafka to stream updates to the UI using websockets (to update a trade price in realtime), while we wait to update the DB, without either one blocking the other.

### Adding a REST, GraphQl or GRPC Service
The obvious productionisation here is the adding of a service. There are two ways we could do this:
  1) The queue setup we described above.
  2) Running the worker directly in the service.

The use of what protocol doesn't massively matter here, using our architecture, we can just add a new adapter to convert the REST/Graphql JSON or gRPC Protobuf to a `Trade` object. Either at the service level, or after we read it off the queue, depending on which method we pick.

#### Authentication
In the real world we would have some authentication for the user, probably using a JWT or some kind of SSO. This might also mean we don't need the flag, especially if we end up using a Roles table for more granularly control. 


### Logging
Ideally we want logging at every stage of the process. This is especially important in finance where we may need to audit the system. We can do this on the engine and the repo, as well as the queue. We could do it on the domain object, but there's an argument there to be made that it might make the "clean" buisness logic messy.

Using Hexagonal architecture, we can just add a Logging interface and use an adpater for whatever logging solution we need (Sumo, Datadog, homebrewed). It also makes sense to log more system level metrics, such as CPU usage, response time, database load, etc, to something like Prometheus to help with debugging and OnCall.

### Testing 
We have a good collection of tests, and they're fairly exhaustive around the main domain logic. With that said adding full E2E tests would be massively beneficial, especially if we do go down the Queue route. A benefit of this general architecture, and anything that uses interfaces heavily, is that we can easily mock it (and the creation of an `InMemoryRepository` is exactly how we would do it.)

### Declarative Workflow Rules
We kind of cheat with out State Machines. We introduce some concepts of a full statemachine framework but not all of them. Mostly this is due to this being a takehome. Some things we may want to add are:
  - Multiple approvers
  - Rules based validation (deals over $10M need a seperate class of approver)
  - More bespoke flow per Trade type/company.

## Smaller Improvements
- We use `Decimal` for money. This is fine for the Takehome but we 100% should be using a real Money class that stores this as two parts, with a currency code. In reality we should use a hardened libary for it, such as `money`.
- In a distributed world, there's a small chance that the database will have a race condition. The queue idea fixes this but we could maybe add a `version` attribute to the `Trade` class too to handle this. If the version you provide doesn't match the db, error out.
- It makes sense to add real objects/ids/models for `TradingEntity` and `Counterparty` but that feels out of scope for this takehome.

## AI
I used the light version of Gemini to help with this project. There isn't a clear hardline where I did and didn't use the Ai, I used it like I would at work. 


Where I didn't use it:
  - The high level architecture and design. I picked Hexagonal for the reasons above.
  - The initial code generation and folder structure.
  - The readme (except the code example and diagram)
  - Changing the interfaces to better established, e.g. adding `get_or_raise` to the repo interface or merging the `InMemoryRepositories`.
  - Improvements and extensions, I thought of these myself.


Where I used a lot of Ai:
  - Understanding the problem.
  - As a rubber duck to help me decide on the Hexagonal architecture.
  - Tests, I directed it, but it wrote most of them.
  - The code examples and diagram.
