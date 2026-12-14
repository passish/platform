# Architecture diagrams and sequences

All diagrams describe proposed product behavior. They do not claim that the foundation implements the depicted services. Each diagram has a text equivalent for nonvisual readers and clients without Mermaid support.

## Central orchestration

```mermaid
flowchart TD
  T[Events schedules human requests] --> B[Scoped product backlogs]
  B --> P[Priority fairness and dependency planning]
  P --> A[Authorization and approval]
  A --> R[Resource reservation]
  R --> E[Environment lease]
  E --> W[Capability matched execution]
  W --> V[Independent verification]
  V --> H[Evidence and product history]
  H --> Q[Quality assessment and follow-up]
  Q --> B
```

Text equivalent: incoming objectives enter scoped backlogs. Planning resolves priorities and dependencies; authorization, budgets and an environment lease precede dispatch. Verification records evidence and assessments, which generate follow-up work. [BC06](contexts/bc06.md) owns business completion; Kubernetes owns workload placement.

## Execution recovery

```mermaid
sequenceDiagram
  participant M as Mission application
  participant D as Durable engine
  participant W as Worker
  participant T as Isolated target
  participant H as History
  M->>D: Persist plan and checkpoint
  D->>W: Dispatch scoped attempt
  W->>H: Record mutation intention
  W->>T: Submit approved operation
  Note over W,T: Worker lost before outcome recorded
  D->>M: Resume from checkpoint
  M->>W: Acquire fresh session
  W->>T: Inspect operation outcome
  alt Outcome established
    W->>H: Record reconciliation evidence
    W->>D: Continue permitted work
  else Outcome ambiguous
    W->>M: Block for investigation or approval
  end
```

Text equivalent: persist intention before an external operation. If the worker disappears, a fresh session inspects the target. Continue only after reconciling its outcome; uncertainty blocks blind replay. A durable checkpoint cannot by itself prove whether the external mutation completed.

## Product learning

```mermaid
flowchart LR
  O[Observe unfamiliar behavior] --> H[Competing hypotheses]
  H --> E[Bounded experiment]
  E --> R[Evidence and reconciliation]
  R --> C[Candidate concepts and procedures]
  C --> A[Authorized review]
  A --> P[Parameterized deterministic procedure]
  P --> V[Recurring independent verification]
  V --> O
```

Text equivalent: observations lead to competing explanations and bounded experiments. Evidence supports candidate knowledge and procedures. Review precedes deterministic promotion; later verification refreshes evidence and discovers changes. Automation and normative correctness remain independent dimensions.

## Knowledge governance

```mermaid
flowchart TD
  S[Sources with authority and revision] --> C[Claims]
  O[Runtime observations] --> X[Reconciliation]
  C --> X
  X --> M[Agreement within tested scope]
  X --> D[Contradiction retained]
  X --> U[Unknown or stale]
  D --> Q[Question to authorized owner]
  Q --> R[New decision revision]
  R --> I[Dependent tests and guides marked for review]
```

Text equivalent: source claims and observations may agree, conflict or remain unknown/stale. Conflict persists until an authorized owner records a revision. The revision marks dependent material for review instead of overwriting old evidence or expectations.

## Evaluation and testing

```mermaid
flowchart TD
  C[Independent corpus and negative cases] --> E[Benchmark execution]
  A[Agent model prompt tool revisions] --> E
  E --> R[Raw results and evidence]
  R --> S[Independent scoring]
  S --> M[Detection misses false findings reproduction cost]
  M --> D[Review improvement and regressions]
  D --> A
  X[Approved business assertions] --> T[Deterministic and generated tests]
  T --> R
```

Text equivalent: an independently governed corpus and recorded agent configuration produce benchmark executions. Raw evidence feeds independent scoring; reviewers compare improvements and regressions. Approved business assertions also drive deterministic and generated tests. Evaluated agents cannot alter the corpus or scorer.

## Evidence and traceability

```mermaid
flowchart LR
  D[Decision] --> R[Requirement]
  R --> O[Opportunity]
  R --> S[Scenario and approved assertion]
  S --> E[Execution fingerprint]
  E --> A[Observation and artifact checksum]
  A --> F[Finding and assessment]
  F --> I[Actionable issue and PR]
  I --> V[Validation and release evidence]
```

Text equivalent: decisions explain requirements and opportunities. Approved scenarios run against fingerprinted targets, generating observations and artifact metadata. Findings lead to actionable issues and reviewed changes; independent validation and release evidence link back. An issue being closed is not itself proof of business verification.

## UI and infrastructure

```mermaid
flowchart TB
  H[Human users] --> U[Svelte Skeleton Tailwind SPA]
  U --> A[FastAPI adapter]
  C[MCP CLI webhook adapters] --> S[Authorized application use cases]
  A --> S
  S --> D[Domain and policy]
  S --> P[Provider ports]
  P --> K[Native Kubernetes execution adapter]
  K --> W[Isolated workers and disposable targets]
  P --> T[Transactional storage and outbox]
  P --> E[Evidence object storage]
  W --> E
```

Text equivalent: the Svelte SPA calls FastAPI. All entry adapters invoke authorized application use cases around framework-independent domain policy. Provider ports isolate Kubernetes execution, transactional persistence and evidence storage. Workers have scoped permissions and disposable targets. The current Helm baseline provisions only the liveness API, not this full topology.

## Context ownership

```mermaid
flowchart TD
  B1[BC01 Registry] --> B14[BC14 Integrations]
  B14 --> B10[BC10 Repository]
  B14 --> B3[BC03 Governance]
  B10 --> B2[BC02 Product Model]
  B3 --> B2
  B4[BC04 Learning] --> B2
  B4 --> B5[BC05 Procedures]
  B2 --> B6[BC06 Missions]
  B5 --> B6
  B3 --> B7[BC07 Verification]
  B6 --> B16[BC16 Resources]
  B6 --> B11[BC11 Environments]
  B6 --> B12[BC12 Execution]
  B7 --> B12
  B11 --> B12
  B12 --> B13[BC13 Evidence and History]
  B13 --> B8[BC08 Quality]
  B13 --> B9[BC09 Evaluation]
  B13 --> B4
  B8 --> B15[BC15 Organizational Intelligence]
  B18[BC18 Collaboration] --> B3
  B18 --> B6
  B17[BC17 Authorization] --> B6
```

Text equivalent: Registry identifies products; integrations feed repository and knowledge acquisition. Governed knowledge and learning enrich the Product Model and procedures. Missions coordinate resources, environments and execution; verification owns assertions. Execution feeds evidence/history, quality, evaluation and learning. Quality powers organizational knowledge delivery. Collaboration supports decisions and missions; authorization applies to every boundary, including arrows where it is not drawn.
