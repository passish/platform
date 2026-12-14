# Documentation and delivery governance

The repository root [governance policy](https://github.com/passish/platform/blob/main/GOVERNANCE.md) defines roles. CODEOWNERS requests review from @metalcorpe; it is not branch protection. Repository administrators own protection, permissions and collaboration settings separately.

Approved documentation is public by default. Drafts must be explicitly classified and reviewed; private operational material stays outside this repository. A documentation approval does not authorize disclosure of an external source. Preserve identifiers even when a proposal is rejected or superseded.

Use [ADR](contributor-templates/adr.md), [RFC](contributor-templates/rfc.md), [validation](contributor-templates/validation.md) and [opportunity](contributor-templates/opportunity.md) templates. A useful trace is opportunity → decision/RFC → validation → phase/Issue → implementation/PR → test/evidence → documentation. Store actual IDs and links when they exist; leave empty arrays when they do not. Automated checks reject dangling register references and invalid states.

Convert an opportunity only when it has a concrete outcome, owner, acceptance criteria and dependencies. An org-level Project can expose decision, validation and implementation as separate fields while Issues remain the work record and machine-readable metadata remains the discovery register. Do not copy transient Project status into accepted scope automatically. Use Discussions for discovery and support; use Issues for deliverable work. Wiki is intentionally excluded so documentation review and history stay in Git.

Docs checks run on pull requests. The Pages workflow builds strictly and requires an authorized manual run on main and the protected github-pages environment for publication. It grants no application deployment authority. Remote workflow execution and protection settings must be verified independently.
