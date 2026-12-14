# Licensing boundaries

The owner confirmed **AGPL-3.0-only** for core software; the earlier only versus or-later question is resolved. No later-version election is granted for the core. Web application, API, agents, workers, MCP server, orchestration and deployment/build tooling are core scope.

Independent SDKs and client libraries under `packages/` use **Apache-2.0**. Keep those packages usable without importing the core, copying core implementation or linking private domain internals. Public wire contracts and separate transport code are their boundary. No full extension SDK or plugin ABI exists yet.

Documentation and design metadata use **CC BY 4.0**. Attribute Passish contributors, link the license and identify modifications when reusing documentation. Third-party license texts retain their own terms. See the root LICENSE and LICENSES directory for full texts. Trademark policy remains pending; software licenses do not grant rights to the project identity.

License direction permits commercial use subject to the applicable terms. The project plans no proprietary edition or mandatory commercial service. Dependency compatibility, transitive notices, container/source distribution obligations and a release SBOM must be reviewed before distributing artifacts. `make audit` checks advisories, not legal compatibility. DCO remains proposed, not adopted. This policy records the project decision and is not a substitute for review of a particular distribution.

Official texts: [GNU AGPL 3.0](https://www.gnu.org/licenses/agpl-3.0.html), [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/legalcode).
