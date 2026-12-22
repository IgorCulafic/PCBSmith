# Multilayer rule checks and fill-identity repair — November 13, 2026

Separately scoped platform work requested by the user ("fix, improve and
continue… started moving to 4 layers… add rules you know"). No board job,
delivery or retained evidence was changed by the changes in this record.

## Fixed

- **Fill identity hashed unvalidated input.** `KiCadFilledCopperRegion.build`
  and `KiCadZoneIntentRecord.build` fingerprinted a `model_construct` copy of
  raw arguments. Nested mappings were serialized as supplied instead of as the
  typed value the model stores, and Pydantic's serializer warning failed three
  tests under the verification gate's `-W error` policy (the three failures
  recorded in the November 13 takeover review). Both builders now coerce every
  field to its declared type before any identity is computed
  (`final_fill_adapter._validated_fields`). The same `model_construct`
  pattern exists in about 140 other builders; they were not changed here
  because no failing case is known. Audit them when one is touched.
- **Trace-current check ignored inner layers.** `_check_trace_currents`
  rated every segment with the outer copper thickness, and
  `inner_copper_thickness_um` had no consumer anywhere. On the target
  four-layer stack (35 µm outer, 15.2 µm inner) an inner track was over-rated
  by roughly 1.8×. Each layer is now rated on its own foil, the limiting
  segment is the lowest-capacity one rather than the narrowest, and an inner
  current path with no declared inner copper is a blocker.
  The legacy "internal = half the external current" derating is **not**
  applied: the reconciled knowledge base records it as unmeasured
  (`docs/reference/current-materials-knowledge-base-2026-07-14.md`, Coombs
  ch. 22). A first draft of this change did add `k = 0.024` and was withdrawn
  after reading that entry. The model remains the labeled legacy IPC-2221A
  external fit; it is not an inner-layer or plane ampacity qualification.

- **Plane graph rejected every finely-routed board.** Found by LogicBridge's
  first real routing attempt on November 13.
  `native_fill_graph._item_points` compared saved track/via text with the
  in-memory routed layout by exact Decimal equality, but the board serializer
  saves three decimals while Freerouting returns four. The expected inventory
  is now built by `saved_conductor_inventory` at serializer resolution, each
  saved item is bound to the routed graph's own node (previously the rounded
  text, which would not have joined the traced graph), and two routed objects
  that collapse to one saved object are rejected. Regression tests:
  `tests/unit/kicad/test_native_fill_graph_inventory.py` (5 cases, no KiCad
  needed), using the retained candidate's actual coordinates.

- **Retained plane candidates could not be revalidated.** After a checker
  repair the supported recovery is exact revalidation without a router launch,
  but `route_saved_placement_candidate` refused any `post_route_planes` request
  with `--revalidate-result`. It is now permitted only when the retained
  candidate is exactly `append_post_route_planes(retained external route, plan)`;
  the transaction still requires byte-identical board output. Exercised on the
  real LogicBridge candidate, which was accepted. No synthetic regression test
  exists for this path yet (it needs native KiCad); add one to the native lane.

- **Publication did not recognize the plane stage's router identity.**
  `append_post_route_planes` relabels the pinned Freerouting result with
  adapter `pcbsmith.production_routing.freerouting_with_native_planes`, but
  routed publication accepted only the plain external adapter, so no four-layer
  board could be published. The identity is now registered (same pinned engine,
  version and executable hash required); four-layer readiness still demands the
  full native plane proof. Tests added to
  `tests/unit/test_production_generators.py`.

## Added

`FabricationGeometryProfile` gains two optional declarations. Both are omitted
from serialization when absent, so every existing profile fingerprint is
unchanged (pinned by a test against the pre-change default identity).

- `layer_stack` — copper layers top to bottom (thickness, role
  `signal`/`plane`/`mixed`, plane nets) and the dielectric between each pair
  (core/prepreg, thickness, optional permittivity). Contradictions with
  `copper_layer_count`, the outer/inner copper thickness, layer order or
  plane-net declarations are rejected when the profile is built.
- `maximum_plated_hole_aspect_ratio` — a declared process limit. No default is
  assumed.

New design checks (rulebook section 13, `docs/pcb-design-rules.md`):

| Rule | Check | Severity |
| --- | --- | --- |
| 13.1 | More than two copper layers with no declared stack | warning |
| 13.2 | Dielectrics not mirrored about the centre (type or thickness) | blocker |
| 13.3 | Copper + dielectric total not within 10 % of board thickness | blocker |
| 13.4 | Routing layer with no adjacent plane layer | blocker |
| 13.5 | Routing layer referenced only across the thickest dielectric | warning |
| 13.6 | Foreign-net track on a layer reserved as a plane | blocker |
| 13.7 | Plated hole deeper than the declared aspect-ratio limit | blocker |
| 13.8 | Inner-layer track current rated on inner foil (rule 5.3) | blocker |

Rules 13.9–13.12 point at the October native checks that already enforce
them; 13.11 (antipad slotting predicted at placement time), 13.13 (per-layer
copper balance) and 13.14 (interplane capacitance) are recorded as pending or
advisory, not silently assumed.

**Production wiring.** `run_design_checks` is not called by the native-project
production path, so the stack rules are also enforced at the shared routing
entry: `production_planes.require_buildable_layer_stack` refuses to launch the
router when a *declared* stack has a section 13 blocker, or when the
post-route plane plan names a plane the stack does not declare on In1/In2.
An undeclared stack is not refused there, so inputs frozen before stacks were
declarable remain usable.

## Behaviour change to know about

A four-layer profile with no `layer_stack` now produces the 13.1 **warning**
in `run_design_checks`. LogicBridge's retained `profile.json` is such a
profile; its hash is bound into the job and was not edited. The warning is
truthful for that board: its stack is described in prose
(`logicbridge-checkpoint-2026-10-10.md`) but was never machine-declared.

## Verification

`tools/verify.py --profile standard` on the final tree: all six gates pass
(lock, ruff, board-workflow audit, strict mypy, import contracts, full
pytest). **4947 tests, 0 failures, 0 errors, 50 standard-profile skips**
(784 s). That is the takeover review's 4922 plus 25 new tests (20 in
`test_multilayer_design_checks.py`, 5 in
`test_native_fill_graph_inventory.py`); the three previous
failures now pass under `-W error`.

Each new rule has a deliberate-violation test and a clean-case test. The
default profile's fingerprint is pinned to its pre-change value, and
LogicBridge's retained `profile.json` was confirmed to hash identically
before and after.

Retained failures during this work: the first routing-entry wiring ran before
the existing entry gate and broke
`test_default_production_entry_preflights_freerouting_without_flag`; it was
moved after the saved-layout check. An earlier draft of rule 13.5 compared
against the thinnest dielectric and fired on a normal outer layer; it now
fires only when the sole reference is across the thickest dielectric. Two
earlier full runs passed but overlapped source edits and are not cited.

After the later revalidation and publication-adapter changes the same standard
verification was rerun on the final tree: six gates pass, **4949 tests, 0 failures,
0 errors, 50 skips** (839 s).

The deep/native profile (live KiCad golden lane) was not run. Verification
output is in the session scratchpad, not retained in the repository.

## Not done

- No fabricator capability values were added to the library. The published
  stack figures appear only as test inputs; a reusable factory profile needs
  pinned source evidence first.
- Via/barrel, plane-neck and thermal-spoke current capacity remain
  unevaluated, as before.
- Rule 13.11's placement-time prediction and 13.13's copper balance are not
  implemented.
