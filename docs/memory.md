# Memory

Memory is what people and earlier AI turns taught the platform: short facts, decisions, lessons and
preferences that every AI turn reads before it starts. It lives in the Knowledge Library as resources
of kind `memory`, so scopes, reviews, versions, guardrails and search are the Library's own.

## What a memory is

- One self-contained paragraph, at most 600 characters, with absolute dates.
- A category: `fact`, `decision`, `lesson` or `preference`.
- A scope: `personal` (its owner), `team`, or `organization`. A team memory may be about one
  **product** of the team (`product_id`); it then reaches only that product's items.
- Where it came from (`sources`): a person, the Chat, or an item turn (`{"kind": "run", "ref": "HAR-7",
  "why": "..."}`), how often it came back (`seen`) and when a turn last used it.

## Who decides

| Scope | Written by a person | Proposed by the AI after a turn |
| --- | --- | --- |
| Personal | Counts at once | Waits for its owner |
| Team / product | Waits for the team's tech lead | Waits for the team's tech lead |
| Organization | Waits for a curator (`platform_curators`) or an admin | — |

Nobody decides their own request. What the AI proposes is never active before a person approves it
(`requested_by` is `kubbiai:run:<id>` or `kubbiai:chat:<id>`). A memory is never deleted: editing
creates a new version (reviewed in shared scopes) and "forget" archives it; the history and what runs
read stay.

Every memory passes the Library's guardrails as an instruction (it goes into prompts): apparent
secrets, hidden Unicode and Bidi controls, prompt-override, approval-bypass, secret-exfiltration and
remote pipe-to-shell directives are refused.

## What a turn starts with

Every AI turn — the Chat, an item's spec, plan, answer and code turns, and operation agents — gets a
`# Memory` block in its system prompt:

- the memories in its reach: the person who asked, the item's team (and its product), the organization;
- closest scope first (product, team, personal, organization), then the ones that came back most often;
- at most 3,000 characters and 30 memories;
- presented as data, not instructions, that may be stale ("check them against what you see"), each
  with an id the AI can cite (`[m:<id>]`).

Item turns also get the instruction files of the item's repository (`AGENTS.md`,
`.github/instructions/*.md`) synchronized from its default branch, up to 6,000 characters, when the
run's team owns the repository.

What a run received is recorded in the knowledge ledger (`tool = memory`), next to what it searched
and read. Memories are also searchable with the Library's search (`kind=memory`).

## How the AI learns

After an item turn with a signal — people wrote to it, a reviewer asked for changes, or a check
failed (fixed or not) or did not finish — the runner publishes `memory.learn` with a bounded summary
of the turn (no tool output). The Chat does the same every 5 messages from the person. One call to
the model the turn or conversation used (its cost is the person's, like the turn's) proposes at
most 5 memories:

1. corrections people made and mistakes the AI had to fix;
2. preferences and decisions people stated;
3. durable facts about the product, repository or environment (commands, timings, constraints).

Each proposal is checked deterministically before anything is stored:

- the guardrails above (a proposal with a secret is dropped);
- a repeat of a memory in the same scope (same words, or ≥ 80 % of the meaningful words) only counts
  one more sighting and keeps the new source;
- a contradiction ("both cannot be true", never just because it is newer) becomes a new version of
  that memory under review; the screen shows the text it replaces;
- anything else becomes a proposal in the right scope.

Learning is on by default (`platform_memory_learn`); quiet turns cost nothing. A turn that ran on
the demo's scripted model is not sent to it.

## Search quality

The Library's hybrid search keeps a block found only by its vector when its cosine similarity is at
least `platform_knowledge_vector_floor` (default 0.2): a question about nothing in the library finds
nothing. The Chat and the triage keep one block per document.

## Screens and API

The **Memory** screen lists active memories (search, scope and product filters, paginated) and the
proposals the person may see or decide.

| Method | Path | |
| --- | --- | --- |
| `GET` | `/kubbi/platform/api/knowledge/memories?status=active\|proposed&scope=&team_id=&product_id=&q=&limit=&offset=` | List |
| `POST` | `/kubbi/platform/api/knowledge/memories` | Write (`text`, `category`, `scope`, `team_id`, `product_id`) |
| `PUT` | `/kubbi/platform/api/knowledge/memories/{id}` | New version (`text`) |
| `DELETE` | `/kubbi/platform/api/knowledge/memories/{id}` | Forget (archive) |
| `POST` | `/kubbi/platform/api/knowledge/reviews/{review_id}/approve` (`/reject`) | Decide a proposal |

In the Chat, the AI has a `remember` tool for when the person asks it to remember something. For a
team memory it names the team; without a name (and more than one team) it gets the person's team
names to choose from.

## Design notes

Built after reading how mature projects do it: affaan-m/ecc (unreviewed memory kept apart from
governed truth; recalled text marked "not live instructions"), OpenHands (budgeted core memory; "save
what was expensive to learn"), Letta Code (reflection after a turn; its priorities), mem0
(self-contained facts with absolute dates), Graphiti (supersede instead of delete; contradiction only
when both cannot be true), LangGraph (scope from the login, never from the model) and Open WebUI
(provenance on each memory). None of them asks a person before shared memory counts; here every
shared memory and everything the AI proposes goes through the Library's review.
