# Economics: what is connected, what is not

Owner: Claude 1 (product shell). This is the inventory behind the **Economics** page
(`static/shell.js`, `economicsPage`). The page shows a result only when an existing
engine is connected to reviewed inputs. Otherwise it says what is missing. The frontend
performs no financial arithmetic of its own. The one exception is the exact decimal sum
of the amounts the agreement states, which is labelled "as scheduled · not yet reviewed".

| Model | Engine (existing) | Connected in the UI | Status shown |
|---|---|---|---|
| Purchase price arithmetic (shares × price vs. stated cash) | `tranche.calculate_scheduled` via `provisional_schedule.analyze_provisional_schedule` (`POST /api/provisional-schedule-analysis`) | Yes. It uses reviewer-approved candidates only. | Available · preliminary · not verified |
| Cap table / ownership | `reviewed_capitalization.py`, `cap_reconciliation.py`, `capitalization_evidence.py` | No | Unavailable: needs a reviewed capitalization |
| Dilution | `runtime/financing.financing_round` | No | Unavailable |
| Anti-dilution | `runtime/financing.anti_dilution` | No | Not connected: an engine exists, but the reviewed terms are not wired to it |
| Liquidation waterfall | `/api/waterfall`, `runtime/economic_oracle.py`, `runtime/stakeholder_waterfall.py` | Local synthetic mode only | Unavailable in the public demo |
| Investor-level outcomes | depends on the cap table and waterfall | No | Unavailable |

## Path to the final MVP dataset (issue #9)
When Claude 2's canonical packet supplies `holdings[]` and the charter's preference and
conversion terms, the following connections are possible. Each one reuses the engines
above, and each one needs reviewed inputs and a published expected answer before the
UI may present it as a result:

1. Cap table: `holdings[]` (Disclosure Schedule § 2.2(c)) → `reviewed_capitalization`.
2. Waterfall: charter terms plus holdings → `runtime/financing` and `economic_oracle`.
   The waterfall outputs are compared with the expected-answer set.
3. Anti-dilution: the conversion price and the later-round price → `runtime/financing.anti_dilution`.

## Known limitation
The purchase schedule extractor skips a purchaser row that lacks either its share count
or its cash amount. Such a row produces no candidate, so it cannot surface as a "missing"
term. The canonical dataset states both values for every purchaser.
