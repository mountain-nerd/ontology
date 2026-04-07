# Changelog

## [0.1.0.0] - 2026-04-07

### Added
- Decision trace CLI with 7 commands: `ingest`, `trace`, `ontology show/diff/log/at`, `serve`
- Event correlation engine using 72-hour temporal window + shared entity IDs
- Decision trace extraction with latest-action-wins rule for multi-action groups
- Versioned graph deltas as first-class persisted artifacts, the core differentiator
- Delta replay engine that reconstructs any historical graph state from version 0
- SQLite persistence with cached current-graph blob for fast reads
- Web timeline viewer with force-directed graph layout and version scrubber
- Synthetic dataset: 4 enterprise scenarios (SLA discount, project escalation, contract renewal, support tier upgrade) across Salesforce, ServiceNow, and Jira
- 52 tests covering correlation, extraction, graph computation, replay, CLI, and web API
