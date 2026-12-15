# Design registers

Revision 0.26 preserves 18 proposed contexts, 170 accepted opportunities, 8 untested validations, 11 proposed phases and 115 stable decision IDs. Acceptance records scope or direction; validation records experimental evidence; implementation records delivered artifacts. None implies another. Superseded IDs remain for history.

[Machine-readable register](registry.json) · [Metadata schema](registry.schema.json)

Opportunity context/phase links are provisional planning assignments; [traceability](traceability.md) records the reconciled assignments and actual grouped issues. [Functional requirements](requirements/index.md), [context specifications](contexts/index.md) and the [ADR crosswalk](adr/index.md) supply detailed records. Empty RFC, implementation and evidence arrays mean no link has been established, never that a product capability is complete. D097–D115 are accepted documentation and collaboration policy; remote settings are administered separately.

## Contexts

| ID | Context | Classification | Ownership |
|---|---|---|---|
| BC01 | Product Registry | supporting | Organizations, products, systems |
| BC02 | Product Model | core | Concepts, capabilities and relationships |
| BC03 | Knowledge Governance | core | Requirements, decisions and contradictions |
| BC04 | Autonomous Learning | core | Learning objectives, discoveries and hypotheses |
| BC05 | Procedural Intelligence | core | Actions, procedures and demonstrations |
| BC06 | Mission Orchestration | core | Missions, plans and scheduling |
| BC07 | Verification | core | Scenarios, assertions and verification strategies |
| BC08 | Quality Intelligence | core | Findings, coverage and assessments |
| BC09 | Agent Evaluation | core | Benchmarks, evaluation datasets and scores |
| BC10 | Repository Intelligence | supporting | Source revisions and implementation mappings |
| BC11 | Environment Management | supporting | Provisioning, datasets and cleanup |
| BC12 | Execution Management | supporting | Workers and execution attempts |
| BC13 | Evidence and History | supporting | Artifacts, observations and historical events |
| BC14 | Integration Management | supporting | Providers and synchronization |
| BC15 | Organizational Intelligence | supporting | Documentation, support and training |
| BC16 | Resource Governance | supporting | Budgets, quotas and consumption |
| BC17 | Identity and Authorization | generic | Users, roles and permissions |
| BC18 | Collaboration and Communication | supporting | Conversations, annotations and approvals |

## Opportunities

All are accepted and untested; implementation is not started. Priorities are provisional; O157–O170 are unassigned.

| ID | Opportunity | Priority | Context | Phase |
|---|---|---|---|---|
| O001 | Product digital twin | P0 | BC02 | P04 |
| O002 | Change impact analysis | P1 | BC10 | P07 |
| O003 | Requirements traceability | P1 | BC03 | P04 |
| O004 | Automatic acceptance criteria generation | P1 | BC03 | P04 |
| O005 | Continuous documentation generation | P2 | BC15 | P09 |
| O006 | Interactive employee onboarding | P3 | BC15 | P09 |
| O007 | Customer support assistant | P2 | BC15 | P09 |
| O008 | Automated release management | P1 | BC08 | P05 |
| O009 | Living product changelog | P1 | BC13 | P01 |
| O010 | UX intelligence and friction detection | P2 | BC08 | P05 |
| O011 | Design system consistency | P2 | BC08 | P05 |
| O012 | Business-rule simulator | P2 | BC07 | P05 |
| O013 | Automated demonstration preparation | P2 | BC15 | P09 |
| O014 | Organizational decision memory | P1 | BC03 | P04 |
| O015 | Product capability registry | P1 | BC02 | P04 |
| O016 | Natural-language test authoring | P1 | BC07 | P05 |
| O017 | Customer-specific scenario library | P2 | BC07 | P05 |
| O018 | Product health indicators | P1 | BC08 | P05 |
| O019 | Configurable organizational workflows | P3 | BC06 | P02 |
| O020 | MCP as an organizational integration layer | P0 | BC14 | P07 |
| O021 | Teach the Agent through human demonstration | P1 | BC05 | P04 |
| O022 | Automatic application map generation | P0 | BC04 | P04 |
| O023 | Capability maturity tracking | P1 | BC02 | P04 |
| O024 | Knowledge questions and clarification management | P0 | BC03 | P04 |
| O025 | Hypothesis-driven autonomous experimentation | P1 | BC04 | P04 |
| O026 | Controlled automatic test maintenance | P1 | BC05 | P04 |
| O027 | Knowledge freshness and evidence assessment | P0 | BC03 | P04 |
| O028 | Progressive conversion of AI journeys into deterministic actions | P0 | BC05 | P04 |
| O029 | Reusable procedural knowledge library | P0 | BC05 | P04 |
| O030 | Structured executable workflow definitions | P0 | BC05 | P04 |
| O031 | Multi-user journey orchestration | P1 | BC05 | P04 |
| O032 | Visual understanding of complex interfaces | P1 | BC05 | P04 |
| O033 | Workflow editor for learned procedures | P2 | BC05 | P04 |
| O034 | Export learned procedures to executable tests | P2 | BC05 | P04 |
| O035 | Procedural learning and reliability analytics | P1 | BC05 | P04 |
| O036 | Browser interaction strategy benchmarking | P0 | BC09 | P03 |
| O037 | Interactive product graph explorer | P1 | BC02 | P04 |
| O038 | Goal-directed business workflow planning | P0 | BC06 | P02 |
| O039 | Automatic entity lifecycle discovery | P1 | BC04 | P04 |
| O040 | Cross-revision product model comparison | P1 | BC02 | P04 |
| O041 | Multidimensional application understanding metrics | P1 | BC02 | P04 |
| O042 | Reusable business action contracts | P0 | BC05 | P04 |
| O043 | Interactive dependency and impact visualization | P1 | BC02 | P04 |
| O044 | Historical reconstruction of product knowledge | P1 | BC13 | P01 |
| O045 | Application onboarding without code changes | P0 | BC01 | P01 |
| O046 | Multi-application administration | P1 | BC01 | P01 |
| O047 | Application profile import and export | P2 | BC01 | P01 |
| O048 | Reusable domain knowledge packages | P2 | BC03 | P04 |
| O049 | Application extension SDK | P2 | BC14 | P07 |
| O050 | Cross-application quality dashboard | P2 | BC08 | P05 |
| O051 | Generic declarative assertion engine | P1 | BC07 | P05 |
| O052 | Transferable procedural expertise | P2 | BC05 | P04 |
| O053 | Repository intelligence | P0 | BC10 | P07 |
| O054 | Automatic architecture discovery | P1 | BC10 | P07 |
| O055 | Code-to-product traceability | P0 | BC10 | P07 |
| O056 | Implementation-aware edge case generation | P0 | BC10 | P07 |
| O057 | Existing test inventory and quality analysis | P1 | BC10 | P07 |
| O058 | Multidimensional coverage analysis | P0 | BC08 | P05 |
| O059 | Pull request impact analysis | P1 | BC10 | P07 |
| O060 | Change-based test selection | P1 | BC10 | P07 |
| O061 | Implementation and requirement drift detection | P1 | BC03 | P04 |
| O062 | Git history and decision intelligence | P2 | BC10 | P07 |
| O063 | Deployment-to-source reconciliation | P0 | BC10 | P07 |
| O064 | Business-to-Code Explorer | P1 | BC10 | P07 |
| O065 | Independent application provisioning | P0 | BC11 | P02 |
| O066 | Disposable test environments | P0 | BC11 | P02 |
| O067 | Differential revision testing | P0 | BC07 | P05 |
| O068 | Historical application reproduction | P1 | BC11 | P02 |
| O069 | Runtime telemetry correlation | P1 | BC14 | P07 |
| O070 | Error-driven regression generation | P1 | BC04 | P04 |
| O071 | Usage-informed testing | P1 | BC06 | P02 |
| O072 | Design-to-implementation comparison | P1 | BC08 | P05 |
| O073 | Storybook component intelligence | P2 | BC10 | P07 |
| O074 | Database migration verification | P1 | BC07 | P05 |
| O075 | Configuration-aware testing | P1 | BC07 | P05 |
| O076 | Asynchronous business workflow verification | P1 | BC07 | P05 |
| O077 | External service simulation | P1 | BC11 | P02 |
| O078 | Customer-feedback-driven exploration | P2 | BC04 | P04 |
| O079 | Build artifact provenance and evidence | P0 | BC13 | P01 |
| O080 | Automatic application execution profile discovery | P1 | BC11 | P02 |
| O081 | Centralized multi-product orchestration | P0 | BC06 | P02 |
| O082 | Dynamic product registration | P0 | BC01 | P01 |
| O083 | Multi-system product modeling | P0 | BC01 | P01 |
| O084 | Shared worker pools | P0 | BC12 | P02 |
| O085 | Global scheduling and resource allocation | P0 | BC16 | P02 |
| O086 | Portfolio-level quality reporting | P1 | BC08 | P05 |
| O087 | Cross-product integration testing | P1 | BC07 | P05 |
| O088 | Organization-wide knowledge inheritance | P1 | BC03 | P04 |
| O089 | Product-level AI and execution cost accounting | P1 | BC16 | P02 |
| O090 | Multi-organization operation and isolation | P3 | BC17 | P01 |
| O091 | Kubernetes-native deployment | P0 | BC12 | P02 |
| O092 | Dynamic execution Jobs | P1 | BC12 | P02 |
| O093 | Disposable Kubernetes application environments | P1 | BC11 | P02 |
| O094 | Demand-based worker autoscaling | P1 | BC12 | P02 |
| O095 | Dedicated compute worker pools | P2 | BC12 | P02 |
| O096 | Kubernetes resource quota management | P1 | BC16 | P02 |
| O097 | Helm-based installation | P1 | BC12 | P02 |
| O098 | External execution clusters | P2 | BC12 | P02 |
| O099 | Custom Kubernetes Operator | P3 | BC11 | P02 |
| O100 | Distributed infrastructure autoscaling | P2 | BC12 | P02 |
| O101 | Agent evaluation framework | P0 | BC09 | P03 |
| O102 | Mutation testing | P1 | BC07 | P05 |
| O103 | Time-aware business simulation | P1 | BC07 | P05 |
| O104 | Synthetic world generation | P1 | BC11 | P02 |
| O105 | Metamorphic testing | P1 | BC07 | P05 |
| O106 | Failure and recovery testing | P1 | BC07 | P05 |
| O107 | Cross-system data reconciliation | P1 | BC07 | P05 |
| O108 | Usage-derived scenario generation | P2 | BC04 | P04 |
| O109 | Independent agent review | P2 | BC09 | P03 |
| O110 | Knowledge maintenance missions | P0 | BC03 | P04 |
| O111 | Execution previews and dry runs | P0 | BC06 | P02 |
| O112 | Configurable quality policies | P1 | BC08 | P05 |
| O113 | MCP client capabilities | P1 | BC14 | P07 |
| O114 | Autonomous product opportunity discovery | P2 | BC15 | P09 |
| O115 | Economic intelligence | P1 | BC16 | P02 |
| O116 | Reference application evaluation suite | P0 | BC09 | P03 |
| O117 | Autonomous research missions | P2 | BC04 | P04 |
| O118 | Competing hypothesis evaluation | P0 | BC04 | P04 |
| O119 | Exploration diversity | P1 | BC06 | P02 |
| O120 | Independent critic agent | P1 | BC09 | P03 |
| O121 | Agent behavioral regression tracking | P0 | BC09 | P03 |
| O122 | Model routing and fallback intelligence | P1 | BC09 | P03 |
| O123 | Agent instruction versioning and experimentation | P0 | BC09 | P03 |
| O124 | Knowledge ownership | P1 | BC03 | P04 |
| O125 | Knowledge dependency analysis | P1 | BC03 | P04 |
| O126 | Institutional knowledge continuity | P2 | BC03 | P04 |
| O127 | Contradiction resolution workspace | P0 | BC03 | P04 |
| O128 | Combinatorial testing | P1 | BC07 | P05 |
| O129 | Model-based testing | P0 | BC07 | P05 |
| O130 | Data lineage verification | P1 | BC07 | P05 |
| O131 | Localization and internationalization testing | P2 | BC07 | P05 |
| O132 | Mobile and device-specific testing | P2 | BC07 | P05 |
| O133 | Document and export verification | P1 | BC07 | P05 |
| O134 | Email and notification journey testing | P1 | BC07 | P05 |
| O135 | AI-powered application testing | P1 | BC09 | P03 |
| O136 | Release forecasting | P2 | BC08 | P05 |
| O137 | CI/CD quality gates | P1 | BC08 | P05 |
| O138 | Flaky-test management | P0 | BC08 | P05 |
| O139 | Technical debt intelligence | P2 | BC08 | P05 |
| O140 | Collaborative missions | P2 | BC18 | P06 |
| O141 | Evidence annotation | P1 | BC18 | P06 |
| O142 | Manual testing integration | P1 | BC07 | P05 |
| O143 | Human takeover and handback | P1 | BC18 | P06 |
| O144 | Private and community extension registry | P3 | BC14 | P07 |
| O145 | Platform configuration as code | P0 | BC01 | P01 |
| O146 | Disconnected and private execution environments | P2 | BC12 | P02 |
| O147 | Platform disaster recovery | P1 | BC13 | P01 |
| O148 | Shared dependency intelligence | P1 | BC10 | P07 |
| O149 | Cross-product consistency assessment | P2 | BC08 | P05 |
| O150 | Portable business knowledge packages | P2 | BC03 | P04 |
| O151 | Technology and dependency lifecycle monitoring | P2 | BC14 | P07 |
| O152 | Regulatory and policy change tracking | P3 | BC03 | P04 |
| O153 | Competitive experience research | P3 | BC15 | P09 |
| O154 | Executive briefings | P2 | BC15 | P09 |
| O155 | Quality improvement experiments | P2 | BC08 | P05 |
| O156 | Counterfactual decision support | P3 | BC15 | P09 |
| O157 | Personalised dashboards | unassigned | BC18 | P06 |
| O158 | Configurable dashboard widgets | unassigned | BC18 | P06 |
| O159 | Saved views and filters | unassigned | BC18 | P06 |
| O160 | Universal search | unassigned | BC18 | P06 |
| O161 | Command palette | unassigned | BC18 | P06 |
| O162 | Unified inbox | unassigned | BC18 | P06 |
| O163 | Contextual AI assistant | unassigned | BC18 | P06 |
| O164 | Live activity timeline | unassigned | BC18 | P06 |
| O165 | Shareable investigation views | unassigned | BC18 | P06 |
| O166 | Scheduled and personalised reports | unassigned | BC18 | P06 |
| O167 | Dashboard as code | unassigned | BC18 | P06 |
| O168 | Platform diagnostics workspace | unassigned | BC18 | P06 |
| O169 | Guided administration | unassigned | BC18 | P06 |
| O170 | Accessibility and keyboard navigation | unassigned | BC18 | P06 |

## Decisions

Validation is untested for all design decisions. This is separate from tests of the engineering scaffold. D094 implementation is deferred.

| ID | Decision | Decision state |
|---|---|---|
| D001 | Standalone application | accepted |
| D002 | Independent of development workstations and IDEs | accepted |
| D003 | Independent autonomous execution | accepted |
| D004 | Containerized deployment | accepted |
| D005 | Self-hosted infrastructure | accepted |
| D006 | Dedicated repository | accepted |
| D007 | Use an independently managed real-world validation target after synthetic reference applications | accepted |
| D008 | Application-independent core | accepted |
| D009 | Black-box operation without source access | accepted |
| D010 | Persistent versioned memory | accepted |
| D011 | Historical ledger | accepted |
| D012 | Dedicated web interface | accepted |
| D013 | Full MCP integration | accepted |
| D014 | Configurable AI providers | accepted |
| D015 | Modular monolith with workers | proposed |
| D016 | Human-controlled approvals | accepted |
| D017 | Independent business verification | accepted |
| D018 | Scheduled and event-driven execution | accepted |
| D019 | Organizational intelligence scope | accepted |
| D020 | Onboarding without platform code changes | accepted |
| D021 | Application-specific knowledge represented as data | accepted |
| D022 | Independent extensions | proposed |
| D023 | Repository as optional knowledge source | accepted |
| D024 | Hybrid testing architecture | accepted |
| D025 | Independent expected outcomes | accepted |
| D026 | Separate repository reading and execution | accepted |
| D027 | Multiple repositories per product | accepted |
| D028 | Independently selectable integrations | accepted |
| D029 | Multiple execution targets | accepted |
| D030 | Dedicated Environment Manager | accepted |
| D031 | Disposable environments | accepted |
| D032 | Prefer existing release artifacts where applicable | proposed |
| D033 | Independent source-based builds | accepted |
| D034 | Isolated execution infrastructure | accepted |
| D035 | Runtime telemetry as knowledge | accepted |
| D036 | Environment fingerprints | accepted |
| D037 | Centralized multi-product platform | accepted |
| D038 | Single logical orchestrator | accepted |
| D039 | Separate product and system concepts | accepted |
| D040 | Shared agent runtime and scoped contexts | proposed |
| D041 | Shared capability-based worker pools | accepted |
| D042 | Organization-aware data ownership | accepted |
| D043 | Dynamic provider architecture | accepted |
| D044 | Kubernetes-compatible components | accepted |
| D045 | Kubernetes-first execution | accepted |
| D046 | Docker Compose as optional lightweight deployment | proposed |
| D047 | Separate business and infrastructure orchestration | accepted |
| D048 | Helm-based installation | accepted |
| D049 | Dynamic execution workloads | accepted |
| D050 | Infrastructure-independent application core | accepted |
| D051 | Comprehensive product scope | superseded |
| D052 | Agent evaluation as foundational subsystem | accepted |
| D053 | Domain-driven modular monolith | proposed |
| D054 | 18 logical bounded contexts | proposed |
| D055 | Explicit application contracts | proposed |
| D056 | Versioned domain integration events | proposed |
| D057 | Transactional state and historical ledger | proposed |
| D058 | Technology-independent execution interfaces | accepted |
| D059 | Evaluate Testkube before native execution | superseded |
| D060 | Evaluate Pydantic Evals | proposed |
| D061 | Benchmark existing browser agents | proposed |
| D062 | Preserve ownership of domain intelligence | accepted |
| D063 | Incorporate all 170 opportunities into the product vision | accepted |
| D064 | Kubernetes-first architecture | accepted |
| D065 | Community-driven technology preference | accepted |
| D066 | Open-source-first dependency selection | accepted |
| D067 | No mandatory commercial control plane | accepted |
| D068 | Native Kubernetes execution first | accepted |
| D069 | Technology independence through providers | accepted |
| D070 | Evaluate licensing and governance | accepted |
| D071 | Local Kubernetes using kind | proposed |
| D072 | Evaluate Kueue, KEDA and Argo as needed | proposed |
| D073 | Platform itself open source | accepted |
| D074 | No commercial productization by the project | accepted |
| D075 | No open-core restrictions | accepted |
| D076 | Community-oriented governance | accepted |
| D077 | Fully self-hosted operation | accepted |
| D078 | Exclude commercial billing | accepted |
| D079 | AGPL-3.0-only core, Apache-2.0 SDKs and clients, CC BY 4.0 documentation | accepted |
| D080 | Genuine software freedom | accepted |
| D081 | Commercial use permitted under license | accepted |
| D082 | Adoption and redistribution permitted under approved licenses | accepted |
| D083 | No proprietary edition | accepted |
| D084 | Community-first governance | accepted |
| D085 | Prohibit third-party SaaS | superseded |
| D086 | Elastic License 2.0 core | superseded |
| D087 | Permissive SDK and client licensing | accepted |
| D088 | Unified web application for all personas | accepted |
| D089 | Administration as a permission-controlled workspace | accepted |
| D090 | Dedicated operational dashboards | accepted |
| D091 | Shared authorisation and application services across interfaces | accepted |
| D092 | Remove SQLAdmin from the baseline stack | accepted |
| D093 | No mandatory secondary administration application | accepted |
| D094 | Starlette-Admin as the preferred candidate for an optional maintenance console | accepted |
| D095 | Administrative capabilities through API, CLI and appropriately scoped MCP tools | accepted |
| D096 | Configurable, role-aware dashboard perspectives | accepted |
| D097 | Dedicated GitHub organization | accepted |
| D098 | GitHub Free plan | accepted |
| D099 | Public monorepo | accepted |
| D100 | Organization-level GitHub Project | accepted |
| D101 | GitHub Issues for actionable work | accepted |
| D102 | GitHub Discussions for community conversation | accepted |
| D103 | Documentation as code | accepted |
| D104 | Disable repository Wiki | accepted |
| D105 | GitHub Pages for approved documentation | accepted |
| D106 | Architecture decision records | accepted |
| D107 | Request for comments process | accepted |
| D108 | Preserve stable opportunity and decision identifiers | accepted |
| D109 | Independent decision, validation and implementation states | accepted |
| D110 | End-to-end traceability | accepted |
| D111 | Automated documentation checks | accepted |
| D112 | Approved documentation public by default | accepted |
| D113 | Independent project governance and roles | accepted |
| D114 | Progressive opportunity conversion into delivery work | accepted |
| D115 | Machine-readable discovery metadata | accepted |

## Registration delivery state

[RFC 0001](milestone-registration.md) and ADR 0021/0022 are owner-accepted after #20 review. The [registry backend slice](registry-development.md) is in progress for O045/O082/O083/O090 and BC01/BC13/BC17; the machine registry preserves untested opportunity validation and every stable D/O/BC/V/phase ID. Independent #17 acceptance remains open.
