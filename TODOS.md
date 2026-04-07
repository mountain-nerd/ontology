# TODOS

## P2: Compliance Export
**What:** SOC 2, ISO 27001 evidence mapping for decision traces
**Why:** Each decision trace is a compliance artifact. Auto-tagging to frameworks turns the tool into audit automation.
**Effort:** M (human: 1 week / CC: 30 min)
**Depends on:** Phase 2 (sanitization) complete
**Context:** Decision traces with sanitized entities map naturally to compliance evidence requirements. The graph structure provides the causal chain auditors need.

## P3: Counterfactual Mode
**What:** Decision forking / "what if we hadn't given the discount?"
**Why:** Enables exploring alternative decision paths. Graph delta architecture makes this possible by forking at any version.
**Effort:** M (human: 1 week / CC: 30 min)
**Depends on:** Phase 1 complete + validated
**Context:** The versioned delta architecture already supports replaying to any point. Forking adds a branch-per-counterfactual. Would require a `graph_branches` table.

## Deferred from CEO Plan
- ServiceNow connector (follows Salesforce BaseConnector pattern)
- Jira connector (follows BaseConnector pattern)
- Slack connector (message-based, different extraction pattern)
- Pattern-level sanitization (research frontier: when reasoning itself is identifying)
- spaCy NER for unstructured notes extraction (v1.5)
- Production auth (OAuth 2.0 / SSO for multi-user access)
- Schema governance: human-gated mode for production ontology changes
