# Autonomous design stabilization, 2026-12-14

Platform work on top of 69d9e1d. Preserve accepted projects, clocks, failed
attempts, physical holds and private evidence. No board generation, publication
or board rework is part of this software change.

## Resume order

1. Reproduce placement and copper-area defects. Transform footprint rule areas
   during supported edits and check the full trace and via width.
2. Isolate unfitted parts, separate current and heat checks, and verify that
   packaged cards behave like the source checkout.
3. Bind electrical results and USB project rules to the normal project.
   Re-evaluate changed values and stale calculated schematic notes.
4. Verify publication, release and handover paths and regression controls.
   Record tested scope and remaining limitations here.

After an interruption, check git status and this file, then continue the first
unverified step. Use fresh verification output paths and preserve failed logs.
Do not restart board jobs. Review account limits at phase boundaries.

## Baseline

The prior review ran the quick profile (364 tests) and 364 targeted tests.
Synthetic counterexamples in the review were outside that matrix. The four
older USB projects and the historical thermometer have separate diagnoses in
current-state.md. Their retained artefacts and approvals remain unchanged.

## Implementation checkpoint

Steps 1 and 2 passed eight new failure controls, then 142 focused tests.
The original wheel lacked all cards. A fresh Hatchling wheel contained all 16
byte-identical cards, and an isolated import correctly flagged the AP2112K
overload with unknown input and all three blockers at 12 V. The edits and
electrical reports passed 317 focused tests before the publication integration.
Step 3 adds exact card and missing-input coverage, generated text refresh and
custom-rule checks. Step 4 now retains engineering-checks.json through the
existing review transaction. The audit caught the additional report write.
Its call and shared boundary were reviewed and classified. Integrated checks
and final limitations follow below.

## Current boundaries

* The existing footprint transform now also accepts the previous anchor and
  rotation delta. Local edits enforce displacement for zone points and refuse
  locked zones and footprint pours that need refill. Antenna screening checks
  track width and via annulus on intersecting layers using segment-to-polygon
  distance. Saved copper arcs use one-degree chords. KiCad DRC remains required.
* A fitted-only netlist drives rules 7.8 through 7.23. Unfitted pull-ups remain
  visible for diagnostics. Linear current limits run without a thermal model.
  Declared buck overloads are checked even without carded loads. Only matching
  reviewed card limits are used. Missing cards, unknown inputs and inapplicable
  checks are distinct from a successful calculation. A missing library blocks.
* Native preparation retains the existing findings list plus electrical-review.json
  with per-rule subjects, missing inputs, severities, card identities and USB
  exceptions. Approval binds the exact specification and electrical review.
  The generator and publication checks re-read saved embedded symbols. Changed
  rated parts, modified rule files or mismatched evidence require fresh review.
* A same-footprint substitution recalculates the electrical report. Generated
  explanation text is rewrapped in its existing frame, keeping UUIDs and wires.
  A hand-edited generated note or a larger required frame blocks the local edit.
  Authored prose still needs the existing independent review. KiCad string
  escapes preserve multiline explanations through parse and serialization.
* Placement and routed review keep review/engineering-checks.json. The normal
  readiness replay used by routing and release checks its hash and re-evaluates
  the sources. Handover rechecks the report and exposes electrical coverage.
  A working revision alone never transfers release or manufacturing acceptance.

## Limits

The five electrical states describe implemented rule predicates on recognized
circuits. Missing inputs are listed even when another subject fails the same
rule. Partial analysis requires engineering review. It does not automatically
block all projects with missing catalog entries. Current totals still exclude
passive and LED loads. Curved copper and filled polygons still require native
checks. Legacy projects without managed electrical inputs cannot acquire a
verified electrical report from a historical clean DRC. The four older USB
designs, historical keepout faults and physical holds were not reopened.
No complex new board, fabrication or live legacy routing proof was attempted.

## Verification checkpoint

The standard run recorded 5,065 passed, 51 skipped and five failures.
Three local HTTP fixtures passed outside the blocked loopback sandbox.
Two selected-model tests needed matching synthetic specifications and embedded
pin definitions. All 23 tests in that module now pass without weakening the gate.
The updated quick profile passed all six gates. The 79 production tests and
11 stabilization controls passed separately. Final Ruff and diff checks passed.
On December 14 the fresh standard rerun with localhost fixture access passed
all six gates. The final test matrix contained 5,125 cases, 5,074 passed,
51 skipped, zero failures and zero errors in 1,486.872 seconds. Logs are in
review-standard-final beside review-all in the chat's visualization workspace.
The original failures are preserved. This is standard software verification.
It excludes the opt-in live golden board regenerations.

## SignalLoom-16 trial after the standard rerun

One prospective complex job, `c4b32a4b2f9646c894397a92b950d253`, started at
15:59:55 UTC on December 14. The CLI rejected the first 12,600-second
evaluation estimate before preparation. The recorded scope allows 7,200 s
each for evaluation and supervised execution, including 1,440 s reserved
for verification, with a 14,400 s outer limit. The root is
`outputs/signalloom-16-2026-12-14`. Do not start another trial.

The chosen workflow test is a rectangular two-layer 112 × 66 mm panel with
two cascaded 74HC595 devices, 16 individually driven indicators, four idle
biases, two bypass capacitors, a reservoir and seven wire lands. This is
41 fitted components and seven bare pads. The design and interface are
engineering choices for a CAD trial. There is no isolation CAM request.

* The first native export passed. TI's retained sn74hc595.pdf, page 18,
  lists the PW ordering code as obsolete. Correction one selected the
  active PWR order code without changing the footprint or connectivity.
* The next export passed. Predesign rejected the mixed-case project ID.
  Correction two used `signalloom16`. Keep `native`, `current` and the
  failed `predesign` output. The current inputs are `design-final.json`,
  `source` and `plan`. The XML matched intent. The vector preview was
  inspected and presented before placement. Some planning labels overlap.
  Coarse capacity passed. This does not prove routability.
* The XML contained 16 × `2k2 1%`, 2 × `100n 50V X7R` and 1 × `47u 16V`
  that the circuit-pattern parsers rejected. See `value-check.json` and
  `diagnosis.json`. The bounded diagnostic completed in 35.47 s. At that
  checkpoint the job recorded 528.55 s evaluation, 29.05 s supervised
  execution and 557.60 s total wall time. No continuation is implied.
* The current electrical report explicitly lacks exact cards for the
  fitted order codes and reports incomplete rule 7.20. Local pin and
  model evidence does not close those gaps. A complete component review,
  bias, cascade timing, startup, current and actual return-path checks
  remain necessary. Bench tests of edge integrity, current, brightness,
  polarity, solderability, fit and supply ramp remain external holds.
  The floorplan is not an accepted PCB. No native placement, routing,
  publication, interactive BOM or handover ran.

## Separate platform repair

The bounded owner now validates a native input and its project ID against
the shared brief grammar before claiming a native attempt. The producer
checks the ID again before output. Historical native records remain readable.
Schematic reporting and circuit calculations now share prefix and embedded
decimal semantics. In particular lowercase m is milli and uppercase M is
mega. Check any external input that previously relied on lowercase m for
mega. Explicit resistor tolerances, strict capacitor voltage and selected
dielectric annotations are supported. The bypass contract rejects an allowed
voltage exceeding a printed rating. Unrecognized trailing text, conflicting
decimals, understated tolerance and XML identity drift still fail.

The 150 focused circuit-pattern, board-job and schematic tests passed.
The workflow audit classified 213 entries. The read-only replay in
`review-standard-post-trial/passive-replay.json` in the verification
workspace rehashed all nine diagnostic inputs and checked each of 23
native passives against its intended nominal and rating or tolerance.
It also rejected the old ID and accepted the retained corrected one.
The shorted-LED DC bound was 2.41047 mA and 12.655 mW per 2.2 kΩ branch
at 5.25 V and minus 1% resistance. This is a calculated limit, with no
physical test or source-review approval implied.

Resume only after explicit authorization using `board-job continue-authorized`
with the same predecessor, assessment and hashed repair evidence. Use only
the unstarted approval, initial placement and pinned routing stages, plus
required reviews and verification. Preserve all original counters and clocks.
No automatic renewal, correction, new root or regenerated schematic.

The user explicitly answered “Approve the bounded continuation” conditional
on the post-trial full standard suite passing. Scope is 7,200 s evaluation,
1,800 s supervised execution including 360 s verification, no restart and
no further corrections. The original allowance was stopped through
`board-job cancel` for recovery at 1,610.03 s evaluation, 29.05 s execution,
1,639.08 s wall including elapsed time during platform work. If interrupted,
check the new verification result, then check the single job and existing
continuation before using this approval. Never repeat a consumed scope.

The first post-repair standard run, `review-standard-post-trial`, recorded
5,094 passed, 51 skipped and three failures. The synthetic schematic
presentation example used `functional_blocks`, a project ID incompatible
with production briefs. Its ID now matches its filename, `functional-blocks`.
The existing wiring and power-flag assertions remain intact and all 28
presentation tests passed. Concept approval also uses the shared ID grammar.
The full repeat uses `review-standard-post-trial-02` in the same workspace.

All six gates passed on that repeat at 17:01:54 UTC. Of 5,148 tests,
5,097 passed and 51 skipped, with zero failures or errors in 1,399.900 s.
The shared owner consumed the one approved `continuation.json` at
17:02:23 UTC. Retained resolution evidence is under `resolution`.
Use the existing scope only. The absolute outer deadline is 19:32:23 UTC
and the independent evaluation and execution allowances may end earlier.

## First continuation outcome

The exact `plan/predesign.json` passed the supervised approval. Both bank
orientations, polarity and IC controls were checked from the vector, overlays,
manufacturer source and native XML. `engineering-preview.json` replayed 16
separate indicator contracts. Bypass nominal and geometry were reviewed with
the local decoupling obligations. The Yageo sheet does not establish broadband
ESR, so no ESR qualification was asserted. The exact PWR supply bounds were
checked from TI. Automatic 7.20 coverage remains incomplete.

The registered initial placement is `placement/design/signalloom16.kicad_pcb`,
SHA-256 `e381edc1980d187ea6992fad398a2b106ca4438901990c037d2d1225a85cf81f`.
The local placement checks reported zero ERC findings, zero DRC violations,
zero parity differences and 77 explicitly deferred opens. Model replay through
the selected policy passed for all 41 fitted proxies. `component-result.json`
completed the 15 applicable IC obligations including both external clock
inputs, both ends of CHAIN and unused U2.9. This review alone cannot grant
routing entry. The seven unpopulated wire lands have no installed bodies.

All eleven 2D placement PNGs were viewed. The contact row reads GND, +5V,
BLANK, LATCH, SHIFT, GND, DATA. The front shows separate references above
the emitters, marks at the top of each LED and a right-side positive mark
on C3. Rear placement views are empty as expected. The top populated
3904 × 3904 high-quality KiCad render timed out at 180 s. The supervised
worker failed after 196.45 s. No 3D acceptance or placement publication
was recorded. `diagnosis-placement-render.json` binds 28 retained inputs
and outputs. No routing operation ran. Nothing is ready for manufacture.

The original continuation stopped via the shared owner with 491.38 s
evaluation and 207.42 s execution, 698.80 s scope wall and 4,447.77 s
end-to-end wall including the gap between scopes. Lifetime supervised
execution through that stop was 236.47 s. The earlier approval is consumed.
Preserve the original failed visual worker and both stop windows.

## Camera reliability work outside the board job

The visual CLI can explicitly select a 1920-pixel 3D target instead of
the unchanged default of 3840. All ten high-quality views, profile checks,
2D settings, inspection and source bindings remain required. Failed camera
bytes are isolated. A timeout stops further camera work and identifies
unattempted images as missing in a failed manifest. Existing review directories
containing 3D outputs or a manifest must be preserved. The five focused
controls passed, including a timed-out partial file, nonzero return with a
readable PNG, undersized output and the normal ten-camera path.

One separate installed KiCad multichannel mixer demo top view completed in
51.235 s. The overscanned 1984 × 1984 request produced a verified 1960 × 1960
PNG. KiCad also reported denied access to its registry settings. The demo
image showed the board and pads without populated model bodies. This only
checks rendering and dimensions. It cannot predict SignalLoom throughput.
The demonstration and software logs are in `review-standard-camera`.

Only after a new explicit decision, use `board-job continue-authorized`
on the stopped predecessor, binding the second diagnosis and fresh resolution
evidence. Use a fresh render directory and update the diagnostic source paths
to the corresponding newly generated views. Apply the same explicit camera
target to placement and final review. Keep the already approved floorplan,
placement, selected model requirements and native identities intact. Before
routing, resolve every model crop and review every required artifact. One
initial pinned automatic route remains unattempted. No new placement,
correction, manual routing or retry is authorized by this record.

Final software verification at 17:41:29 UTC passed all six standard gates
with localhost fixtures enabled. Of 5,153 cases, 5,102 passed, 51 skipped,
zero failed and zero errored in 1,476.300 s. The workflow audit reported
213 classified entries. The diff check passed and all 28 diagnosis hashes
matched again. See `review-standard-camera/verification-run.json` and
`tests.xml` under the chat's visualization workspace. At this checkpoint
usage was 91% of the five-hour allowance and 57% of the weekly allowance.
The next five-hour reset was scheduled for 21:33:38 Budapest on December 14.
The job is stopped with its continuation diagnostic complete. The request
for a separate camera recovery has not been answered at this checkpoint.

## Second continuation after the reset

The user answered “Approve this same-job recovery”. The owner consumed
`camera-continuation.json` on the existing root after the 28 earlier
evidence hashes matched. Its allowances were 7,200 s evaluation, 1,800 s
execution with 360 s reserved for verification, and 9,000 s outer wall.
Only the saved placement, reviews and one initial automatic route were
in scope. No corrections, regeneration or alternate root.

The native placement snapshot and pre-route integrity passed. All 192
pose checks for the 48 footprints agreed with the reviewed floorplan.
The eleven 2D PNGs matched the previously viewed bytes. The populated
top camera timed out again after 180 s with high quality and a 1920
target. The resolved input was identical to the prior camera input.
`placement-1920/review/manifest.json` correctly reports generation failure,
one timed-out camera and nine unattempted views. No 3D acceptance,
placement publication, route, interactive BOM, release or handover.
The 77 placement opens on 39 routable nets are still deferred.

The bounded diagnostic is complete. All 32 entries in
`diagnosis-camera-1920.json` matched again after stopping. The shared
owner stopped the job at 21:31:08 UTC. Evaluation took 75.389 s and
supervised execution 193.102 s in the second continuation, for 268.490 s
of scope wall. End-to-end elapsed time including gaps was 19,873.952 s.
Lifetime supervised execution was 429.57 s. Both continuation approvals
are consumed. Preserve the stopped state and failed evidence.

## Independent camera qualification

In the separate software investigation, an installed populated KiCad
demo took 29.515 s for the top view. An independent mechanical test scene
uses 50 installed STEP instances across five families. It has no circuit.
The ten cameras alone with minimal layer declarations took 93.782 s.
The first full sequence wrote all 32 artifacts but the external report
reader tried to use `status`. Reading the retained manifest with
`package_status` and `state` verified all ten camera hashes and sizes.
Inspection showed that the minimal layer table omitted mask and silk.

With eight additional wire lands and text, the minimal-layer top view
took 7.97 s. Enabling the technical layers and 0.04 mm mask expansion
gave visible mask openings and markings. The populated top process took
72.17 s, including KiCad reload of 0.575 s and rendering of 70.454 s.
The complete sequence of 2D exports and ten high-quality cameras took
265.156 s. All ten camera hashes, dimensions and PNGs verified. Artifacts
are under `camera-qualification/layers-sequence` in the chat visualization
workspace. These observations show sensitivity to the layer setup. They
do not establish the stage or precise cause of either SignalLoom timeout.

The shared visual package now logs individual camera durations and reports
bounded output on timeout. A real three-second forced stop captured
`Rendering: 35` and a separate KiCad registry access warning. The warning
also occurred on successful controls. The opt-in `--guard-slow-cameras`
uses the same camera command and checks advancing percentage at fixed
milestones, capped at 360 s within the worker and job deadlines. See
[production usage](../production-usage.md). Ordinary commands retain the
180 s cutoff. The renderer still requires all images and actual inspection.

The same fully layered independent fixture also exercised the slow path
with a single 3904 × 3904 top request. KiCad reached 52% at 120 s and
85% at 180 s. The original process finished in 209.719 s including worker
startup. The 3896 × 3896 PNG verified and showed the populated matrix,
wire pads and markings. No second process or reduced quality was needed.
See `camera-qualification/qualification-summary.json` for input, log,
result and software hashes. This is evidence that a slow progressing
camera can finish. A stalled camera still blocks the trial.

The user subsequently answered “Approve the final same-job scope”,
conditional on the final standard suite passing. One finite completion
inventory only, on the stopped second continuation and the registered
placement. Use guarded 1920-pixel views, required reviews, one initial
automatic route and handover checks. Evaluation 7,200 s, supervised
execution 1,800 s including 360 s for verification. No restart, correction
or retry. Before using this decision verify the latest suite, the stopped
predecessor and the absence of a consumed completion inventory.

## Final completion scope and inspection collision

The intermediate suite passed with 5,102 passes and 51 skips. The clean
guarded-camera suite then passed all six gates with 5,112 passes, 51 skips
and no failures or errors in 1,485.307 s. See
`review-standard-camera-guarded`. All 32 diagnosis bindings and the
qualification hashes matched before consuming the approval via the shared
owner at 22:26:07 UTC. Preserve `guard-continuation.json`. There is no
second completion inventory. The outer deadline is December 15 at
00:56:07 UTC. The evaluation limit will end the window earlier if idle.

The placement worker generated 37 verified review artifacts in 266.669 s.
The populated top completed in 55.50 s. The progress allowance did not
need to engage on that camera. All 41 fitted bodies were checked in
position-specific top crops, both populated and bare views were viewed
from five cameras each, and all eleven 2D profiles were viewed via their
PNGs. The five diagnostics matched those views byte for byte. The two IC
pin-one markings and right-hand C3 polarity mark were visible. The seven
wire pads were exposed. All 37 hashes matched the published review.
The placement publication took 8.001 s and committed `placement-r001`.

I incorrectly reused the source ID as the inspection destination. The
transaction owner refused to overwrite it. The failed 4.140 s operation
is `b772061ae5164d728e91abdf54635d0a`. The review decisions remain in
`acceptance/placement-decisions.json`. The source is current with
transaction fingerprint
`aaa556017aba9634d1e54d749a1988aea16a7d5a806ff20e91778e71c9c03f22`.
At completion of `diagnosis-inspection-collision.json`, the scope recorded
211.853 s evaluation, 278.810 s execution and 490.663 s wall. Total elapsed
was 23,663.121 s. The evaluation clock continues during software work.

The software fix preflights the successor path before a new operation.
For a completion inventory the existing collision resolver now requires
an explicit authorization, completed platform diagnosis, unchanged source
transaction, hash-bound original decisions, exact rejection and absent
output. Only the successor ID may change. The owner preserves the failed
attempt and records the authorization. No extra time, design corrections,
render calls or routes. Do not invoke the resolver without the user's
answer to the ID-only recovery question and a live original allowance.
No inspection publication, automatic route, release, BOM or handover has
been established by this record.

## December 15 checkpoint

The user answered “Approve the ID-only recovery”. The first resolution
call correctly stopped before changing the state because the original
operation fingerprint also includes all Python source. The owner now
checks the diagnosed decisions, pointer and log hashes and replays the
current generation. It separately pins the repaired implementation for
the exact successor invocation. The original attempt stays unchanged.
The seven focused tests and Ruff passed on that change. The supervisor
accepted the same command with only the ID changed. Attempt
`6457db0bb9604af19e9aae1a64b17019` took 5.246 s. The 37 decisions in
`acceptance/placement-inspection.json` are accepted. The current immutable
generation is `placement-r001-inspected`. The extra invocation is spent.

The wider board-job tests passed 180 cases before the two new preflight
tests. All six gates passed in `review-standard-camera-inspection` with
5,115 passes, 51 skips, zero failures or errors in 1,398.627 s. That suite
started before the final implementation-fingerprint adjustment, so repeat
the standard profile on the settled tree after reset. Diff check passed.

The shared owner stopped the job at 95% five-hour usage and 72% weekly
usage. This window consumed 1,936.577 s evaluation, 284.056 s execution
and 2,220.633 s wall. End-to-end elapsed was 25,393.092 s including gaps.
No routing attempt was made. The 03:25 Budapest account reset follows
the 01:56 outer deadline. No clock pause or renewal is permitted. The
final inventory cannot be reissued. Any additional board runtime needs
a fresh explicit decision and a supported continuation mechanism.

Remaining work includes the source-backed project context, engineering
gate, routing preparation, pinned Freerouting, routed engineering and
native checks, final views and actual inspection, release, interactive
BOM and handover. Use the retained placement snapshot, native inputs,
pre-route checks and prospective loop limits only after revalidating
them. No manufacturing or physical qualification is implied.

## December 15 routed completion

The user approved a fresh bounded scope on the same job after verification.
The reset run `standard-reset-15` passed 5,115 cases with 51 skips. The
existing completion inventory could not be renewed. The new shared
`inspected_placement_pointer` path requires a stopped, inspected placement,
an exact current transaction, a new authorization, an evidence-bound
assessment and unused operations. It carries only the first automatic
route, final visual generation, routed publication and inspection in order.
No placement, correction cycles or board regeneration are available.
The full repeat in `standard-inspected-15` passed 5,119 cases with 51 skips.
The owner retained the predecessor and consumed `routing-continuation.json`
with 7,200 s evaluation, 1,800 s execution and a 540 s verification reserve.

The shared routing entry replay passed with two explicit deferred bypass
checks. The first worker exported a DSN. Java then failed to open its
Windows loopback pipe during VersionChecker startup. No SES or candidate
delta existed. See `routing-attempt-01` and `diagnosis-java-loopback.json`.
The user separately approved one startup recovery. The Windows preflight
reproduced the denial in the sandbox and passed with loopback available.
The owner checked the diagnosed command, retained hashes, error logs,
unchanged pinned configuration and absence of a routed session. It recorded
the decision and kept both attempts and all charged time. The approved
launch outside the sandbox used the same inputs and a new destination.
No search retry, manual copper or alternate engine was used.

Freerouting 2.3.0 completed all 39 routable nets with 232 segments and
37 vias. Both supply and ground use 0.4 mm tracks. The two local bypass
loops have no vias and conservative projected envelopes of 24.39 and
28.78 mm² against the declared 100 mm² bounds. Exact synthetic closure
remains non-simple. No continuous ground plane is present. The reviewed
timing envelope, startup, current, supply droop and simultaneous switching
need bench validation. Automatic electrical rule 7.20 lacks exact cards.
The retained engineering review documents the independent supply check.

The routed project retained all placement dependencies. Replaying the
selected model policy resolved a rationale-only mismatch from the direct
preflight. All 41 proxy bodies passed the crop checks. The initial native
worklist identified four ignored ERC checks and five ignored DRC checks.
The additive source observations in `acceptance/native-review-completion.json`
bind the original policy and exact inputs. None of the required checks was
disabled. The successor evidence in `plan-final` retains the original
mandatory review. Final all-severity ERC, DRC, opens and schematic parity
reported zero. All 37 final visual artifacts were reviewed and accepted
through the immutable successor `final-r001-inspected`.

The first release used the byte-identical working copy. Handover replay
rejected its different path fingerprint. Preserve the failed
`acceptance/handover-result.json`. Release from the committed generation
produced `acceptance/release-inspected.json`. The authoritative
`acceptance/handover-inspected-result.json` passed without blockers and
replayed identically. InteractiveHtmlBom 2.11.2 produced a self-contained
HTML BOM. Decoding its embedded data verified 41 fitted references in six
groups and seven excluded wire pads. No interactive browser test was run.
The separate parts CSV supplies exact MPNs. The archive includes the
native project, local libraries, five pinned package proxies, floorplan,
preview, reviews, handover, qualification holds and checksums.

* PCB SHA-256 `634f4b6da4cef5617819723ee0ae3ed521c0f9558aef6a5916abc37b41648813`
* Archive SHA-256 `1d2e069b3efc1c5a61f3d1d17adad38a649138c73d6215364d017bfe30ac4569`
* 92 ZIP entries, 91 verified payloads plus the checksum index.

The final `standard-startup-15` run passed all six gates. Of 5,172 cases,
5,121 passed, 51 skipped and none failed or errored in 762.952 s.
The audit reported no unclassified, changed, stale or invalid entries.
This is the standard profile and one supervised complex board trial.
Live golden regenerations and physical qualification remain outside it.
The same job finished after 1,604.004 s evaluation and 125.391 s execution
in this scope, 1,729.395 s wall. Total elapsed including previous scopes
and pauses between them was 57,733.700 s with 839.018 s lifetime execution.
The extended run establishes no pass against the original timing window.
