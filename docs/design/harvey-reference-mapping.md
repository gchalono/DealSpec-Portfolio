# Harvey-informed design mapping

The design pass inspected the 54 images in the supplied Harvey reference archive. The archive is not included in this repository. This note records observed patterns and the DealSpec adaptations made in the public synthetic demo.

| References inspected | Observed pattern | DealSpec adaptation |
|---|---|---|
| Review Tables H001–H010 | A dense, structured table is the primary work surface. Rows keep document identity, candidate content, status, and review actions close together. H003 and H008 make disposition visible in the row; H001/H002 show how table review sits beside document context. | The fictional financing schedule uses a compact table for term, candidate value, scope hints, mapped source, and review disposition. Candidate actions open an evidence inspector beside the schedule map. |
| Vault H011–H020 | A persistent navigation rail and matter/document organization make the active project and source set easy to orient to. H011, H017, and H018 show file lists and structured review content inside a workspace. | The DealSpec shell keeps the Example Co matter and document entry visible. The overview summarizes the packet and routes directly to the review or source view. |
| Contract Intelligence H021–H030 | Review state, summaries, and evidence live near one another. H021/H022 show review status; H023/H026 show comparison or answer cards; H028 shows work counts and assignment state. | Explicit “Review only” and “Fictional source” labels stay near candidate values and calculations. Scope and uncertainty remain textually visible. |
| Knowledge H031–H033 | Source selection and reusable document collections are presented as navigable workspaces. | The source list names the packet document and opens the normalized text view. The demo does not claim a searchable knowledge base. |
| Agents H034–H043 | Multi-step work is communicated through a sequence of tasks, statuses, and source context. H035/H036 show task progress; H037/H038 show work alongside documents. | The landing screen explains the visitor journey in three steps: review candidates, inspect evidence, and calculate/view a report. It does not imply autonomous-agent functionality. |
| Due diligence H044–H049 | A broad document table can coexist with a document reader and contextual review panel. H045/H046 show dense review grids; H047–H049 show report/document reading with surrounding navigation and review controls. | The schedule table and evidence inspector share the review workspace. The source reader remains available as a separate document view. |
| Diligence review demo H050–H054 | The table is used in a real working context with visible document navigation and review states. | The demo preserves an inspectable review table and clearly distinguishes source candidates from confirmed economics. |

## Design decisions

- Use a paper-neutral canvas, compact tables, flat panels, and one ink-teal action color. Status color is paired with text.
- Keep the evidence panel next to the selected row while retaining the document page for broader source reading.
- Keep candidate status, source locator, and review action in the same row.
- Preserve an original DealSpec identity and avoid Harvey logos, image assets, or copied screen layouts.
- Do not represent unsupported financial capabilities or private-product workflows in the public synthetic demo.

## Limits

These references are screenshots and representative frames, not access to Harvey’s live product or design system. The descriptions above report visible interface patterns; they do not claim knowledge of hidden behavior or underlying implementation.
