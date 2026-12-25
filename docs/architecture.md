# Architecture and evidence boundaries

DealSpec is a local browser application backed by a Python workspace and SQLite. It treats source mapping, financial scope, calculation, and assurance as distinct steps.

## Flow

```mermaid
sequenceDiagram
  actor Operator
  participant Browser
  participant App as Local DealSpec app
  participant Store as SQLite workspace
  Operator->>Browser: Upload a financing document
  Browser->>App: Send document bytes and current snapshot
  App->>Store: Persist source revision and hashes
  App->>App: Project bounded text and find literal candidates
  App-->>Browser: Candidates with mapped source intervals
  Operator->>Browser: Inspect source, decide candidates, bind transaction scope
  Browser->>App: Submit selected IDs, source references, rationale, assumptions
  App->>App: Validate current snapshot and evidence mappings
  App->>Store: Persist reviewed input history
  App->>App: Calculate exact decimal arithmetic
  App->>Store: Persist provisional conclusion and report inputs
  App-->>Browser: Source-linked report with status and assumptions
  Operator->>Browser: Upload a revised source
  App->>Store: Record new revision and mark old analysis historical
```

## Five layers

1. **Candidate extraction:** bounded literal values and their source locations. Candidates are not facts.
2. **Source-backed review:** a human selects a candidate and maps issuer, investor, security, round, and closing scope to current-packet evidence. Unknown values stay unknown.
3. **Reviewed financial inputs:** accepted substantive values cross the consumer contract with evidence references and rationale. Correction-history metadata does not become financial evidence.
4. **Deterministic calculation:** exact decimal arithmetic compares scheduled shares × price against stated consideration.
5. **Conclusion and report:** reports label supported arithmetic as provisional when assurance prerequisites are unmet; source revision invalidates affected prior analyses.

## Assurance boundary

Independent verification requires trusted authenticated reviewer identities and the applicable review process. Free-text names do not establish independence. The accepted release does not claim authenticated independent assurance. Source intervals establish where quoted text came from; they do not prove that the text semantically supports every interpretation. Operator judgment remains necessary.
