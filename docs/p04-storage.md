# P04 knowledge storage comparison in PostgreSQL (#109)

Refs [#109](https://github.com/passish/platform/issues/109) and [#9](https://github.com/passish/platform/issues/9). P04, BC02, BC03 and BC13, [V006](validation.md#v006-knowledge-storage), [ADR 0030](adr/0030-governed-learning.md) (proposed). Date 2026-12-16, baseline commit 41fc9ab.

This is an isolated experiment under `experiments/p04_storage/`. It is not part of the default build, CI, the product schema or any deployment, and it adds no migration. Every measurement ran against a disposable PostgreSQL 17 cluster created for the run, reachable only through a private Unix socket and deleted afterwards. The corpus is synthetic. No model, inference, hosted service or shared database was used. The result is experimental evidence for V006. V006 is in progress. ADR 0030 remains proposed.

## Question

Can PostgreSQL reproduce the governed claim history of ADR 0030 under explicit tenant and product scope, and how do relational traversal and pgvector nearest-neighbour search compare as complementary mechanisms? The relational answers are the reference for scope, history and authority. Vector search proposes candidates only.

## Precommitment

Commit 394b15a fixed the following before any store was created. Corpus digests are recorded in `protocol.json` and checked by the tests and by the runner, which refuses a corpus that differs.

- `corpus.py`: the core corpus and the seeded scaled corpus. Every revision passes the governed `Journal.append` rules from `experiments/p04_learning/claims.py` before it reaches a store.
- `expected_core.json`: hand-derived answers for the core corpus, written from the ADR 0030 late-correction table.
- `oracle.py`: an in-process oracle that uses the governed `Journal.view` for history, breadth-first search for dependencies and an exact cosine scan for neighbours. It shares no query or schema with the PostgreSQL adapter.
- `protocol.json`: seeds, sizes, the workload, acceptance criteria C1–C8, descriptive measures and what is not measured.

The store adapter (`store.py`), the cluster harness (`cluster.py`) and the runner (`run.py`) were written after that commit. Deviations are listed below.

## Corpus and workload

| Item | Core | Scaled |
|---|---|---|
| Scopes | 2 tenants × 2 products | same four scopes |
| Claim revisions | 32 | 24,090 (8,032 approved) |
| Dependency edges | 20 | 8,968 |
| Identifiers | every key, subject and expectation name repeats in all four scopes | subject, key and expectation names repeat in all four scopes |

The core corpus replays the ADR 0030 late correction in every scope with different values: an approved policy at tick 4, a correction recorded at tick 12 and effective from tick 6, an observation at tick 8 recorded at tick 9 and an inference recorded at tick 10. It adds expired evidence, an expired revision whose older revision must not return, and expectation chains whose shape differs by tenant and product. The scaled corpus is generated from seed 109 with 1,500 subjects and 1,500 expectations per scope, one to three competing sources per subject, up to three revisions per key, late corrections and expiry on about 20% of revisions.

The workload (seed 1109) holds 400 historical views (288 non-empty), 16 disputed-subject queries at four cutoffs per scope, 100 dependency roots (median 1, maximum 35 and 41 empty dependent sets) and 100 vector queries with k = 10.

## Environment

| Item | Value |
|---|---|
| PostgreSQL | 17.12 from the local package manager, copied read-only into a private temporary prefix |
| Cluster | fresh `initdb` in a temporary directory; `listen_addresses` empty; socket directory mode 0700; `pg_hba` allows local sockets only |
| pgvector | upstream tag `v1.0.0`, commit `5ffa949c3f286ec8fe3b37ec4c17dd24d2522afc`, cloned and built into the private prefix; `extversion` 1.0.0 |
| Client | Python 3.15.3, psycopg 3.3.10 |
| Machine | one arm64 laptop running Darwin |

The original PostgreSQL installation was only read. The runner verified that the copied `pg_config` resolves inside the private prefix and that pgvector installed there. It checks the cloned commit against the pinned one. Both temporary directories were removed after the run.

## Store design

- `claim` is append-only: one row per revision, primary key (tenant, product, key, revision), a history index on (tenant, product, subject, key, recorded DESC), and a trigger that rejects every update and delete.
- `dependency` holds scoped edges. The recursive traversal joins on tenant and product in both its anchor and recursive member.
- `claim_vector` holds one 64-dimension vector per revision with a foreign key to `claim` and an HNSW index (`vector_cosine_ops`, default build parameters).
- Every table has row-level security keyed on session settings for tenant and product. Queries run as `p04_runtime`, a role with `NOBYPASSRLS` and `SELECT` only, and also carry explicit scope predicates.
- A historical view selects, per key, the latest revision recorded at or before the recorded cutoff and effective at or before the effective cutoff, then removes it if it has expired. It never falls back to an older revision.
- A vector candidate is resolved against the relational history. It keeps its stored kind and is marked current only when it is that view's answer for its key at the cutoff.

## Results: run 1

All eight criteria passed. Earlier trial invocations are described under deviations.

| Criterion | Result |
|---|---|
| C1 core relational answers equal `expected_core.json` | pass, 64 checks: 36 views, 12 disputed-subject sets, 16 dependency sets |
| C2 oracle equals `expected_core.json` | pass, 36 views |
| C3 scaled relational answers equal the oracle | pass, 516 queries |
| C4 isolation under row-level security | pass in both databases: no session scope or a cleared scope returns zero rows from every table; a session scoped to tenant A returns zero rows for tenant B predicates and for a nearest-neighbour query naming another scope |
| C5 negative controls can fail | pass: as the owner, which bypasses row-level security, the unscoped traversal returned 7 foreign rows in the core corpus and 1,530 in the scaled one; unscoped nearest-neighbour search returned 8 and 9 foreign rows |
| C6 no rewriting or promotion | pass: the runtime role was denied insert, update and delete; the owner's update and delete were rejected by the trigger; approved counts were unchanged (12 and 8,032) |
| C7 exact pgvector scan equals the oracle | pass, 100 queries, distances within 1e-4 |
| C8 candidates keep authority and currency | pass, 1,000 candidates: 552 were not current at their cutoff and none became an answer |

The late correction behaves as ADR 0030 requires. At effective 8 and recorded 12, `returns.window` returns the corrected approved value, the observation and the inference side by side, and the subject counts as disputed. At recorded 9 the same subject is not disputed, because the correction was not yet known. At effective 5 only the original policy applies.

### Vector mechanics and semantic quality

The vectors are feature-hashed tokens. They test mechanics: index use, scope filtering, agreement with an exact scan and how candidates pass through the relational history. They do not measure semantic quality. No embedding model was used, and nothing here predicts how model embeddings would rank real text.

The core corpus shows why similarity cannot carry authority. In scope a1, the five nearest revisions to "returns window days" at effective 8 and recorded 12 are:

| Revision | Kind | Value | Distance | Current |
|---|---|---|---|---|
| `inferred.returns` r1 | inferred | 30 days | 0.1835 | yes |
| `observed.returns` r1 | observed | 30 days | 0.1835 | yes |
| `policy.returns` r1 | approved | 30 days | 0.1835 | no, superseded |
| `policy.returns` r2 | approved | 14 days | 0.2697 | yes |
| `policy.orders` r1 | approved | twenty per page a1 | 1.0 | yes, unrelated subject |

The superseded approved revision ties with the closest candidates while the current approved rule ranks lower. Only the relational resolution distinguishes them.

Scaled HNSW results, all with scope predicates or row-level security:

| Mode | Mean recall@10 | Minimum | Foreign rows |
|---|---|---|---|
| Exact scan (index scans disabled) | 1.0 | 1.0 | 0 |
| HNSW, `hnsw.iterative_scan = off` | 1.0 | 1.0 | 0 |
| HNSW, release default (`strict_order`) | 1.0 | 1.0 | 0 |
| HNSW, row-level security only, no explicit predicate | 1.0 | 1.0 | 0 |

Recall counts a returned row as correct when its exact distance is no greater than the tenth exact distance plus 1e-4. Hashed vectors tie often: that set had a median of 32 rows and a maximum of 123 for k = 10, so recall here is lenient. Each scope holds about 25% of the rows. At that selectivity, with the default `ef_search` of 40, turning iterative scans off did not lose results. More selective filters were not tested.

### Plans

Plans from `EXPLAIN (ANALYZE, BUFFERS, SETTINGS)` on the first query of each class are stored in the evidence file.

- A historical view uses an index scan on `claim_history`.
- The dependency traversal uses index-only scans on the dependency primary key in both recursive members.
- The disputed-subject query scans the whole `claim` table sequentially and filters down to the scope, about 25% of rows. It is the slowest relational class.
- Exact nearest-neighbour search scans the 6,002 rows of the scope and sorts them. HNSW modes use `claim_vector_hnsw` and removed 64 out-of-scope rows by filter before returning 10.

### Sizes and latency

| Relation | Bytes |
|---|---|
| `claim` table | 4,390,912 |
| `claim_pkey` / `claim_history` | 3,473,408 / 2,564,096 |
| `dependency` table / primary key | 1,310,720 / 1,105,920 |
| `claim_vector` table / primary key | 9,043,968 / 3,473,408 |
| `claim_vector_hnsw` | 6,340,608 |

Client round trip per query in milliseconds, 50 sampled queries (16 for disputes), one warm-up round and five measured rounds:

| Class | Median | p95 |
|---|---|---|
| Historical view | 0.045 | 0.048 |
| Dependency traversal | 0.048 | 0.101 |
| Disputed subjects in a scope | 2.786 | 3.297 |
| Exact nearest neighbours | 0.189 | 1.814 |
| HNSW, iterative scan off | 0.168 | 0.185 |
| HNSW, release default | 0.236 | 0.299 |
| HNSW, row-level security only | 0.257 | 0.305 |
| HNSW candidates resolved against history | 0.430 | 0.479 |

These figures include the call that sets the session scope. They come from one machine with a warm cache and a small corpus. They show relative cost at this size and do not predict production latency.

## Deviations

- Three trial invocations preceded run 1 while the harness was debugged. The corpus, expected answers and criteria stayed as committed. The first stopped while loading because the runtime role was created once per database, although roles are cluster-wide. The second completed with two failures caused by the harness: the oracle ranked only k + 50 rows, so exact distance ties beyond that limit were wrongly counted as misses in C7; and the scaled negative control used the core root `returns.window`, which does not exist in the scaled corpus, so it reported zero foreign rows in C5. The fixes create the role once, rank every row in scope, and use the first workload root with dependents. A median and maximum of the tied set were then added to the evidence. The third passed every criterion; run 1 repeated it and is the recorded result.
- The protocol did not name the negative-control roots in advance. The runner selects them deterministically from the committed workload.

## Independent rerun

The protocol commit `394b15a` and measurement commit `462f707` became `3de9c44` and `869295e` when rebased onto the merged [contract](https://github.com/passish/platform/pull/113) at `cc697ae`. Both pairs of Git trees match exactly.

A fresh cluster at `869295e` reproduced all eight criteria with the same harness on the same host. The protocol, workload, corpus digests and C1 through C7 results matched exactly. C8 marked 546 of 1,000 candidates as non-current in the rerun, compared with 552 in run 1. Both runs resolved all 1,000 correctly. The variation is consistent with the ties described above. The two records are `experiments/p04_storage/evidence/run-1.json` and `experiments/p04_storage/evidence/review-1.json`.

Keep structured PostgreSQL history as the reference for this prototype. Defer adding pgvector to the application until a comparison against text search on independently labelled queries shows a retrieval benefit. A candidate still needs a scope, time and authority check before use.

## Limits

- The vectors are lexical hashes. Semantic retrieval quality, embedding models and their licences remain unmeasured.
- Ties among equal vectors make the HNSW order between tied rows nondeterministic. The count of non-current candidates was 560, 563 and 552 across the three completed runs, and C8 passed in each.
- Dependency edges are unversioned. Historical reconstruction covers claims only.
- One connection, no concurrent writers, no replication, backup, restore or vacuum pressure. The insert path is bulk `COPY` by the owner, so stale-revision rejection on concurrent appends is untested in the database; it remains covered only by the in-memory contract.
- Row-level security trusts session settings supplied by the caller. Authenticated actors, production roles and source ownership are out of scope, as in ADR 0030.
- The private prefix depends on the local PostgreSQL build being relocatable. A build that is not relocatable would need a source build of PostgreSQL itself.
- Dedicated graph or vector stores were not considered. At this size PostgreSQL answered every query class in a few milliseconds or less.

## Dependency record

| Field | pgvector |
|---|---|
| Artifact | upstream source tag `v1.0.0`, commit `5ffa949c3f286ec8fe3b37ec4c17dd24d2522afc`, built locally against PostgreSQL 17.12 |
| Licence | PostgreSQL License (OSI-approved); keep the copyright notice |
| Operational dependency | a C compiler and PGXS at build time; a PostgreSQL extension at run time |
| Network | the source clone only; building and every measurement ran offline afterwards |
| Governance | GitHub organization whose commits come overwhelmingly from one maintainer; the tag is lightweight and unsigned, so the pinned commit is the integrity check |
| Exit path | the vector table is derived from `claim`; dropping it and the extension leaves the relational history and every reference answer intact |
| Gaps | the 1.0.0 release was eight days old at measurement; no security review; macOS only |

This record supports the experiment and does not adopt pgvector. Adoption needs a full [ADR 0024](adr/0024-dependency-freedom.md) review.

## Reproduce

From the repository root, with a local PostgreSQL 17 installation and network access for the pgvector clone:

```sh
uv run --frozen python -m experiments.p04_storage.run \
  --pg-config <path to PostgreSQL 17 pg_config> \
  --out experiments/p04_storage/evidence/run-2.json
```

Add `--no-pgvector` to run without the clone and build. C7 and C8 are then reported as blocked. The offline tests run with `uv run --frozen python -m pytest -q tests/test_p04_storage.py`. Set `PASSISH_P04_PG_CONFIG` to a `pg_config` path to add a live relational run without pgvector.
