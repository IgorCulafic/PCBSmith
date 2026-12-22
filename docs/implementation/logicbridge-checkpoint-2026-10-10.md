# LogicBridge four-layer board checkpoint — October 10, 2026

LogicBridge is an **unrouted working candidate**, not a released board or manufacturing package. The completed shared four-layer implementation is recorded separately in [the electrical integration report](four-layer-electrical-2026-10-10.md). Its passing synthetic tests do not qualify this real board.

## November 13 (final) — CAD handover complete

Status: **CAD handover complete. Not fabricated, not measured, no order placed.** The job is `finished`.

The user answered "Yes, continue". The still-open fourth continuation window was resumed and the final stage ran inside it. Delivery: `deliverables/LogicBridge-FourLayer-2026-11-13.zip` (52 verified entries) and `outputs/logicbridge-four-layer-2026-10-10/delivery/`.

| Stage | Result |
| --- | --- |
| Routed project | Exact support copy plus accepted `routed-01` PCB (`3abefbd5…d463`); `acceptance/routed-project-assembly.json` |
| Current native checks | ERC 0 findings; DRC 0 violations, 0 unconnected, 0 parity (`native-checks-final/`) |
| Final render | Passed on the one remaining attempt (`final-visual/`) |
| Routed publication | First attempt **failed**: the plane stage's adapter identity was not registered for publication. Platform fix, then passed (`production-final/generations/final-r001`) |
| Four-layer proof at publication | Replayed: plane source/thermal/reference evidence against the exact board bytes |
| Visual inspection | 41 artifacts: 13 PNG views and 10 3D views actually viewed in hash-checked sheets plus an enlarged crop; 13 SVGs rasterized with the package rasterizer and byte-identical to their PNGs; 5 diagnostics byte-identical to viewed images (`acceptance/final-decisions.json`) |
| Release gate | `allowed: true`, no blockers (`acceptance/release-report.json`) |
| Exports | 11 Gerbers including four distinct copper layers (`.gtl`, `.g1`, `.g2`, `.gbl`), Excellon drill file with three 1.2 mm plated holes and SVG map, BOM, pinned InteractiveHtmlBom 2.11.2 with receipt |
| Handover | `board-handover`: `cad_handover_ready: true`, 11 roles, no blockers |

Window timing: 31 min 24 s wall (27 min 14 s evaluation, 4 min 11 s execution). Lifetime wall time includes the month the job sat stopped and is not a meaningful duration. The original timing allowance was not met; all earlier windows and failures are retained.

Retained failures in this stage: the first routed-review (unregistered adapter identity); the first handover check (delivery omitted `.pcbsmith/accepted-board-edits.json`, added and rerun; the failed result is kept as `handover-result-attempt-01-missing-dependency.json`); one export script stopped on its own wrong assertion after exporting (kept as `native-exports/`, the delivered set is `native-exports-02/`). One input seam was worked around without a code change: the routing stage serializes the reference policy differently from the reviewed copy, so the publication binds the routing-time file (`predesign-final/plane/reference-policy.json`); both parse to the same policy.

What was looked at and found:

- Both inner layers are single unbroken ground rectangles 1 mm inside the board edge; the inner Gerber body is one region from (1,1) to (69,99) mm board-local plus the three probe pads.
- Front routing is tidy; the bypass capacitor C3 sits between U1 pins 8 and 1. No acute joints or stubs were seen.
- SMD ground pads reach the planes through front tracks to the probe holes, not through vias at each pad. Harmless here; recorded as a platform limitation (no plane-fanout step).
- The probe holes connect to both planes solid. Hand soldering to them would be slow.
- J3/J4/J5 reference texts sit close to their probe rings. Cosmetic; native DRC reports nothing.
- The BOM uses the board's current value text "GND PROBE 1.2" for J3–J5; the design spec still says "GND ALIGN 1.2" from before the accepted label revision.

Not done: no independent Gerber viewer or Gerbonara check (not installed in this environment); no browser interaction test of the iBOM; no fabricator DFM. Physical holds in the handover request: fabricator stack/finished-hole confirmation, bare-board continuity between J2–J5 and isolation J1–J2, and current-limited powered operation with a period measurement.

## November 13 (later) — retained route revalidated and accepted; review and handover still open

Status: **routed and accepted by the shared routing transaction. Not reviewed, released or delivered.**

The user answered "Yes, finish LogicBridge". That reply is recorded as the fourth same-root continuation (`completion-request-04.json`, verification-only: `build_operations: []`). The retained candidate was replayed through `board-job run --module pcbsmith.production_routing … --revalidate-result routing-attempt-01/result.json` into `routing-validation-01`. No router was launched; the transaction required byte-identical board output.

Revalidating a post-route plane candidate was previously refused outright. `production_routing` now permits it only when the retained candidate equals its retained external route plus the frozen plane plan (platform change, see [multilayer rules and repairs](multilayer-rules-2026-11-13.md)).

Accepted generation `routed-01` (generation SHA-256 `e30ebce8…5140b`, board SHA-256 `3abefbd5…d463`), all six applicability checks pass:

| Check | Result |
| --- | --- |
| Exact route (native DRC: 0 violations, 0 unconnected, 0 parity) | pass |
| KiCad native save read-back | pass |
| Pin/net equivalence with the netlist | pass |
| Inner-plane connectivity (2 regions reach the J2 source pad) | pass |
| Adjacent reference continuity (40 signal segments over source-connected planes, 0 unsupported) | pass |
| U1 local bypass loop | pass |

Thermal-spoke audit is `not_applicable`: the plated probe pads connect solid, so there are no spokes to starve. Whether a solid connection is wanted there is a design question noted below, not a check result.

The job window was then cancelled so the clock does not run during preparation of the final-stage inputs. **Lifetime allowance to respect:** two `visual-render` attempts are already used, so the final render has one ordinary attempt left.

**Still to do:** assemble the routed project; current native ERC/DRC receipts; final features, model preflight, readiness request with `FourLayerPublicationEvidence`, routing-execution receipt; final render and genuine inspection of every view including both inner layers; routed review/publication; release gate; four copper Gerbers, drills, BOM, iBOM, vector floorplan; delivery assembly and `board-handover`. None of this has been run.

## November 13 — first routing attempt: routed externally, rejected by a platform defect

Status: **still not accepted, released or delivered.** One routing invocation is now consumed.

The user's November 13 instruction to continue the four-layer work was recorded as a third same-root continuation (`completion-request-03.json`; 1,800 s execution, 360 s reserve, 7,200 s evaluation; all predecessor windows kept). The retained first routing command ran unchanged through `board-job run`.

- **Router:** pinned Freerouting 2.3.0 finished in 4.578 s with `partial_status: complete` — 55 segments (54 on F.Cu and one GND track on B.Cu; first recorded here as all F.Cu, corrected after viewing the layers), zero vias, every layer restriction consumed. Two inner `/GND` zones were appended and natively filled.
- **Rejection:** the shared transaction failed validation with `native plane track inventory differs from routed layout`. No accepted pointer was created. The candidate is retained in `routing-attempt-01/routing-candidates/candidate-01`.
- **Root cause (platform, not board):** Freerouting returns 0.1 µm coordinates; the board serializer saves three decimals (1 µm); `native_fill_graph._item_points` compared saved text with the in-memory route by exact equality. 39 of 55 tracks differed by at most 0.5 µm. Synthetic four-layer fixtures only used coordinates with three or fewer decimals, so this never fired in tests.
- **Diagnostic:** opened and completed through the shared owner (`diagnostic-routing-01-assessment.json`, cause `platform`, action `platform_work`). The job window was then cancelled so its clock does not run during platform repair. The window used about two minutes, 16.3 s of it execution.
- **Repair (separate platform work):** the reader now compares against the routed layout as the serializer writes it, keeps exact comparison after that, binds each saved item to the routed graph's own node, and rejects routes that collapse at saved resolution. See [multilayer rules and repairs](multilayer-rules-2026-11-13.md).
- **Read-only observations on the retained candidate** (not acceptance): with the repaired comparison all 55 saved tracks match the route. The transaction's retained native DRC reports for the filled candidate each show zero violations, zero unconnected items and zero parity findings.

**What still has to happen.** The candidate must be revalidated through the shared transaction (`--revalidate-result`, no new router launch). The later validation stages — native plane source/thermal/reference checks and decoupling — have never run on a real board and may expose more defects. The routing operation of this window is consumed and the completed diagnostic grants no retry, so revalidation needs a new explicit user decision recorded through `continue-authorized`. After that: routed review with real visual inspection of both inner layers, release, four Gerbers, drills, BOM/iBOM and mandatory handover.

**Design observations from looking at the candidate** (scratch render, not a recorded inspection):

1. All ground pads of the SMD parts reach the inner planes only through F.Cu traces to the three plated probe holes; there are no ground vias at U1 or the capacitors. That is electrically harmless for a 555 LED clock but it is not how a plane board should be decoupled (rulebook 13.12). The platform has no plane-fanout step that drops a via at each plane-net pad.
2. The probe holes connect to both planes solid. If they are ever hand-soldered they will be hard to heat; thermal relief or an explicit "probe only" declaration is the usual answer.
3. The frozen profile has no machine-declared layer stack (rule 13.1 warning).

The job folder is under git-ignored `outputs/` and is not in any commit. A copy taken before this continuation is in the session scratchpad only.

## Successor checkpoint after explicit “continue”

The user explicitly authorized a second same-root continuation, recorded in `completion-request-02.json` and `completion-result-02.json`: 3,600 s evaluation, 1,800 s execution and 360 s verification reserve, preserving both predecessor windows and lifetime counters. The completion inventory was not renewed.

Placement rendering now succeeds. The actual 13 native 2D views, ten 3D views and nine component close-ups were inspected; all 13 SVG/PNG pairs replay pixel-identically. The first publication rejected an assistant input mistake: passive-component pin records had been included in the IC-only review request. `component-review-input-ic-scope.json` retains only U1 in that request; separate source/mandatory reviews still cover all nine purchased parts. Its exact IC execution preflight passes. The corrected publication and all **41 genuine visual decisions** are committed in `transactions/generations/placement-r001-inspected`. The PCB has not changed.

Current native layout synchronization, all 56 floorplan pose observations, ERC/parity integrity and the shared routing-entry gate pass. The first routing command and reviewed front-signal/outer-ground restrictions are retained in `acceptance/first-routing-command.json` and `acceptance/routing-options.json`. **The router has still never been invoked.** Its launch was blocked before worker creation because the publication failure had set the continuation diagnostic latch; the subsequent successful verification does not clear that latch.

`diagnostic-publication-assessment.json` records the verified input repair and exact successful evidence. The job is stopped through the shared owner, awaiting the required fresh explicit user decision. The second continuation consumed **271.766 s execution + 212.707 s evaluation = 484.474 s wall** through that stop. Lifetime wall is **2,145.789 s**, including predecessor waits and failures. Remaining work is initial routing, actual native plane/reference/bypass verification and final factory handover. The earlier checkpoint below is retained as history, not the current render status.

## Design and actual evidence

Stable root: `outputs/logicbridge-four-layer-2026-10-10`, job `07b4dad567614d829155ced105e224ab`. The job began before preparation. Scope is a familiar 5 V NE555 clock/LED circuit on 70 × 100 mm FR4, with nine purchased SMD parts, two unpopulated supply pads and three plated ground probe contacts. The intended copper order is F.Cu signals, In1.Cu GND, In2.Cu GND and B.Cu available to ground routing. Signal nets will stay on F.Cu for this first build; no signal-via transition or controlled-impedance claim is planned.

The factory target is the published [JLC04161H-7628 stack](https://jlcpcb.com/impedance): nominal 1.6 mm board, 35 µm outer copper, 15.2 µm inner copper, 0.21040 mm prepreg on each side and 1.065 mm core. This is a target for fabricator confirmation, not an order, acceptance or independently measured stackup. Surface laser CAM cannot fabricate its inner layers.

Completed work:

- Rehashed exact retained part datasheets and installed package-proxy models; prior board approvals were not transferred.
- Independently checked every current native XML terminal against the circuit intent. The source-qualified circuit, ratings, support parts, component alternatives and physical holds have a fresh engineering review.
- Produced, actually viewed and displayed the editable dimensioned floorplan and front/back overlays before native placement. The later review refresh reused verified byte-identical vector evidence.
- Generated the schematic and placement through the supported job owners. A single C3 reference-text overlap was corrected through `production-edit-board` and its checked delta applied; no component move or copper edit occurred.
- The corrected candidate has zero native ERC findings, zero DRC violations and zero schematic-parity findings. Its 22 unrouted connections are expected at this stage, not waived final opens.
- Reviewed the actual nine native omission records individually. The four-layer publication-input preflight and exact selected-model replay pass. The intended plane/reference policy binds the physical J2 ground-input pad UUID.

Important retained files are `predesign-reviewed/floorplan.svg`, `predesign-reviewed/floorplan.png`, `predesign-reviewed/predesign.json`, `placement/design/logicbridge.kicad_pcb`, `label-revision/checks/summary.json`, `acceptance/readiness-placement.json` and `board-checkpoint-result.json`. The last file seals their exact identities and the incomplete status.

## Failures and current blocker

The assistant caused several orchestration errors; these are not evidence of an electrical or autorouter defect:

1. A sandboxed read-only inspection worker stalled. After Ctrl-C and verification that all recorded processes had ended, `BoardJob.finish_attempt` settled the interrupted lease at the actual current time. The same owner resumed the original job; no ledger fields or clocks were manually rewritten.
2. A sandboxed input-preparation process had not created the edit request when the edit command was issued. That attempt failed before CAD mutation. Normal Windows execution created the request; the second finite correction produced the clean candidate.
3. The apply command received `label-revision/revision.json` although `--revision` requires its **directory**. The failure occurred before mutation. A completed diagnosis and one finite same-root recovery, explicitly citing the user's standing authorization for expected fixes and longer work, retained the original history. Applying `label-revision` then succeeded.
4. The first placement-render invocation stopped before rendering because `review-features-placement.json` was written with Windows default encoding. An en dash became byte `0x96`; the owner requires UTF-8. The original file is retained. `review-features-placement-utf8.json` has identical typed semantics and passes decoding/schema replay. Every other JSON file in the job decodes as UTF-8.

The last failure has a completed continuation diagnostic in `diagnostic-render-assessment.json`. The job is stopped. The existing policy requires a new explicit user decision after a completed continuation diagnostic, so no second recovery was silently renewed. The corrected input is ready; no board rebuild or further label edit is recommended.

## Timing and remaining scope

The original allowance was 7,200 s evaluation plus 3,600 s supervised execution, including a 720 s execution verification reserve. Two correction cycles and every failure remain recorded. The one continuation declared 3,600 s evaluation plus 1,800 s execution with a 360 s reserve. At the final checkpoint, lifetime wall time was **1,222.457 s (20 m 22.457 s)**. The continuation used **232.414 s evaluation + 9.422 s execution = 241.836 s wall**. The interrupted sandbox lease was charged through its actual settlement. No original-window timing pass is claimed.

There have been **zero routing attempts**. Remaining work is placement rendering and genuine inspection/publication, initial pinned Freerouting, actual native inner-plane/source/thermal/reference and decoupling checks, final visual review, four-layer factory exports, portable interactive BOM, release and mandatory handover. Only after those pass can the board be called delivered. Factory stackup/finished holes, bare-board continuity, assembly, current-limited startup and measured blink frequency remain separate physical holds.
