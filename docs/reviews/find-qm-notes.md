# qsim8 × Qiskit Metal / PyAEDT fact check

**Audience:** Q (to relay to Res). Ex owns the code review; this file is API/fact checking only. **User code was not modified.**

**Sources:** `/workspace/qsim8-review/projects/qsim8/`, `/workspace/qsim8-review/level5/`, local Metal clone `/workspace/qiskit-metal` (`main` @ `911b3e83`, 2026-10-25, package **0.9.0**), official [v0.10.1](https://github.com/qiskit-community/qiskit-metal/releases/tag/v0.10.1) (published 2026-11-16 11:08 Asia/Shanghai; release says **no breaking changes**), plus earlier notes in `/workspace/quantum-metal-architecture.md` and `/workspace/aedt-parse/pyaedt-api-notes.md`.

User environments commonly pin Metal **0.9.0**. Upstream is already **0.10.1**. Import path is still `qiskit_metal`. Version deltas that matter for this project are called out in §7; nothing below requires 0.10.1 to be true.

---

## 1. Custom QComponents vs the current Metal API

The five devices (`PurcellFilter`, `MeanderHanger`, `Cbit`, `FlipUnit` / `FlipQ` / `FlipCoupler`, `QubitMoat`) are real `QComponent` subclasses. The core usage is official and consistent with 0.9.0 and 0.10.1:

| Pattern | Official API | qsim8 |
| --- | --- | --- |
| Options | `default_options = Dict(...)`, `self.parse_options()` / `self.p` | Used. `self.p` is the documented parsed-options property (`qlibrary/core/base.py`). |
| Geometry | `add_qgeometry(kind, dict, subtract=..., layer=..., chip=...)` | All use `"poly"`. `chip` defaults to `self.options.chip`. |
| Pins | `add_pin(name, points, width, gap=..., input_as_norm=..., chip=...)` | Used. `gap` default is `0.6 * width`. |
| Placement | `options.pos_x` / `pos_y` / `orientation`, then `rebuild()` | Assembly does this, then rebuilds after every option change. |
| Design | `DesignFlipChip({}, overwrite_enabled=True)` | Official constructor. |
| Metadata | `component_metadata` + `_qgeometry_table_poly="True"` | Present on all except `PurcellFilter` (optional; GUI/table hint only). |

Units are Metal’s: `parse_value("10um") == 0.01` (mm). Export converts to µm for the JSON. That split is correct.

### 1.1 What is solid

- **`Cbit`, `MeanderHanger`, `FlipUnit`, `QubitMoat`** all draw in local coordinates and then `draw.rotate` + `draw.translate` with `p.orientation` / `p.pos_x` / `p.pos_y` before `add_qgeometry` / `add_pin`. This is the official component pattern (same as `TransmonPocket`).
- Flip-layer devices default `chip="Q_chip"` and pass `chip=p.chip` into `add_qgeometry` / `add_pin`. Base-layer devices get `chip=BASE_CHIP` (`"C_chip"`) from `assemble.py`. That is the right `DesignFlipChip` convention (chips are `C_chip` and `Q_chip` only).
- `component.rebuild()` after option edits is required; geometry truth lives in `design.qgeometry` only after `make()`. Assembly does this.
- `place_by_pin` (probe component → `delete()` → place the real one) is a valid use of the public constructor/`delete` API. It needs `overwrite_enabled=True`, which they set. It does **not** call `design.connect_pins`. That is fine: `connect_pins` only writes a QNet pin-pair; it does not merge metal. The hanger–Cbit joint is geometric abutment, and they already correct an ~0.8 µm pin-vs-centerline offset.

### 1.2 API footguns (real, but some are currently papered over by assembly)

**`PurcellFilter.make()` does not apply `pos_x` / `pos_y` / `orientation`.** Geometry and pins are drawn at the local origin only (`level5/purcell_filter.py`). Official components must transform before `add_qgeometry`. Today `assemble.py` always sets `pos_x=0`, `pos_y=0` and moves the *array* instead of the PF, so the current flow works. If anyone later sets `pf.options.pos_x` and `rebuild()`s, the bus will not move. This is the main Metal-API incompleteness in the device pack.

**Default `chip` is still `"main"`** (`QComponent` template in both 0.9.0 and 0.10.1). `DesignFlipChip` has no `main` chip. `MeanderHanger`, `Cbit`, and `PurcellFilter` do not set `chip` in `default_options`. Assembly passes `chip="C_chip"`. Instantiating them in MetalGUI or a scratch script without that option would land geometry on a chip the design does not have; `fit_chips` / export would miss it.

**`add_pin(..., input_as_norm=True)` fails quietly if the points are the wrong kind** (official docstring in `base.py`: the pin sits at mid-segment and the normal is rotated 90°; routes then attach in the wrong place). `FlipUnit` pins and `MeanderHanger.end` use `input_as_norm=True`. Assembly uses those pins as placement anchors, not `QRoute` starts, so a wrong flag would show up as a placement error rather than a route error. Worth asserting `pins[name]["middle"]` / `["normal"]` in tests (the official recommendation).

**`MeanderHanger` is a custom `poly`, not a `QRoute`.** That is allowed. It means official path fillets, `route_airbridges()`, and path-table width buffering are unused. Their fillets are baked into the centerline (`_fillet_polyline`) and their airbridges are computed later from exported rings, which is consistent with skipping `QRenderer`.

**No `junction` qgeometry, no `hfss_inductance` / Lj.** `FlipUnit` unions the JJ lead into the pad as ordinary metal (`q_shapes()`). Official HFSS eigenmode rendering of a transmon expects a `junction` LineString, which `QHFSSRenderer.render_element_junction` turns into a lumped inductor. qsim8’s custom renderer never emits that either. For PF / hanger eigenmodes this may be intentional (qubit as a capacitive island). It is **not** a transmon with a Josephson inductance. If qubit frequencies are in scope, this is a model gap, not a Metal API violation.

**Library install path.** Assembly imports `qiskit_metal.qlibrary.level5.*`. The review tree has the sources at `/workspace/qsim8-review/level5/`. They must be installed (or pathed) into the Metal package; they are not discovered automatically. 0.10.1 still does not list external QComponents in the Library pane ([#1178](https://github.com/qiskit-community/qiskit-metal/issues/1178)).

---

## 2. Skipping `QRenderer`, going JSON IR → `build_hfss.py` (PyAEDT)

This is a supported *engineering* choice, not an official Metal pipeline. Official Ansys paths are `design.renderers.hfss` (`QHFSSRenderer`, Windows COM / pyEPR) and the still-incomplete `aedt_hfss` pyaedt renderer ([#1139](https://github.com/qiskit-community/qiskit-metal/issues/1139)). Avoiding them is reasonable (see `/workspace/qm-nocode-research.md`). The cost is that qsim8 must re-implement everything the official renderer does: chip boxes, ground subtract, PEC, ports, mesh, junction (if any), vacuum.

Known pits of this path, checked against official APIs and their own comments:

1. **Unit split.** Metal qgeometry is in mm; JSON and AEDT model units are µm (`model_units = "um"`). `lib/qm_tables.py` (`um()`, `chip_z_um`) and export do the conversion. A single missed `* 1e3` (they already convert Cbit fillet targets with `* 1e3`) will misplace a feature by 1000×.
2. **`subtract(..., keep_originals=True)`.** PyAEDT’s default is `keep_originals=True` in some versions and not others; they abort if the kwarg is missing, which is the right instinct. If originals are deleted, later `unite` has nothing to stitch back.
3. **Boolean order.** Subtract etches *and* the metals that will be united, then unite metals back into ground, so hole and metal edges coincide. That is a sound way to avoid the Parasolid coplanar-overlap failure. `--keep-unite-metal` is only for comparison and will hit that failure mode.
4. **Polyline / CoverLines.** Official PyAEDT is `create_polyline(..., close_surface=True, cover_surface=True)` or `add_sheet`. They already fall back, and they rotate rings so the first segment is not an Arc (AEDT is unstable if the first segment is an Arc). Good.
5. **gRPC coloring.** Color set at create time often does not stick; they recolor after unite/fillet. Matches earlier Pi_all notes.
6. **Name sanitizing.** `qm_tables.clean()` strips leading digits. 0.10.1 independently started prefixing digits-only Ansys names as `_0`. Same class of bug; they already handle it on the IR side.
7. **Geometry simplification vs `fillet_targets`.** Export simplifies rings at 0.02 µm *after* computing some targets from analytic coordinates (not from the simplified vertices). A 2 µm pick tolerance usually absorbs this, but a target can miss after a simplify/unite.
8. **PyAEDT version pin.** Official Metal `[ansys]` extra is `pyaedt>=0.21,<0.24` (CPython &lt; 3.14) because **0.24 had bugs**, and `pyaedt>=1.0.1` on 3.14. The custom script should stay inside that window unless they have tested 0.24+/1.x against `AssignLumpedRLC` / `fillet` / `subtract`.
9. **`DesignFlipChip(..., enable_renderers=True)` is the default.** Unused renderers are started and may be skipped if extras are missing. Harmless if Ansys is not installed; set `enable_renderers=False` if startup or import noise is a problem.
10. **Airbridges and ports live only in the JSON**, not in `design.qgeometry`. `qm.view` / Metal DRC will not show them. That is expected once you leave `QRenderer`.
11. **Material name.** They create `Si_12.09` with εᵣ=`12.09025`, tanδ=`1e-6`. Earlier AEDT inventories used `SI_12.09025`. Permittivity matches; the *name* does not. Harmless unless someone diffs materials by name.
12. **Substrate thickness.** `fit_chips` updates `center` / `size_x` / `size_y` only. `size_z` stays the official `DesignFlipChip` default **±280 µm** unless changed elsewhere. Pi_all / L_OH boxes were 500 µm. Confirm this is the intended wafer thickness.

None of these make the IR path illegitimate. They are the checklist the official renderer would have hidden.

---

## 3. Airbridges

qsim8 does **not** use Metal’s built-in `qiskit_metal.qlibrary.tlines.airbridge.Airbridge` / `route_airbridges()`. That official component already exists in **0.9.0** (and 0.10.1 only fixed `route_airbridges(crossover_length="40um")` TypeError). It is a 2D `QComponent` (pads + span on separate layers). 3D elevation is documented as experimental (`airbridge_layer_stack_rows`); the Ansys span is “tracked separately.” So a custom 3D rebuild in PyAEDT is actually closer to an HFSS model than official Metal is today.

Their implementation is consistent and physically plausible:

- Layout is pure geometry in `lib/bridges.py` (µm), default **off** (`spec.BRIDGES = False`).
- Each bridge = 1 plate sheet at `z+h` + 2 PEC boxes (posts) from `z` to `z+h`.
- `AB_H = 2.47` µm, on `C_chip` (`z=0`). Flip gap is **14 µm**, so the bridge sits well below `Q_chip`. No clash with `DesignFlipChip` z.
- Process rules (`sg ≥ 2 µm`, outer margin ≥ 4 µm) and `DuplicateAlongLine` batching are AEDT modeling choices, not Metal API issues.
- Resonator bridges are derived from exported trace rings, not from a `QRoute` path. That matches the custom `MeanderHanger` poly.

Risks (not API violations): landing pads must sit on ground and the span must clear the CPW center conductor; `qm.view` will not show them; `--bridges` must be used on *both* export and `build_hfss.py`. Official `Airbridge` should not be mixed in unless they also teach the custom renderer to honor those layers.

---

## 4. Fillets (`fillet_targets` / `--fillet-after-unite`)

This split is coherent:

| Corner | Where it is filleted | Why |
| --- | --- | --- |
| Meander turns (`TURN_FILLET=25 µm`) | Inside `MeanderHanger` (centerline) | Waveguide bend radius, not a 1.5 µm corner chamfer. |
| Cbit neck metal A/B | Inside `Cbit` (`neck_fillet`, shapely close) | Official-enough 2D rounding. |
| PF stub–bus metal A/B | Export, on merged `bus_pf` | Same idea, done once after union. |
| Ground corners (Cbit C/D, shorted ends, stub tips, 23° line–arc) | JSON `fillet_targets` → AEDT vertex fillet after unite | Avoid zero-width slits in etch polys. |

`--fillet-after-unite` using `Object3d.fillet(vertices=[id], radius="1.5um")` on a **2D sheet** is the correct PyAEDT/AEDT API (sheets cannot reliably fillet edges). Filleting one vertex at a time to avoid Parasolid multi-blend stalls is a known practical constraint.

Risks that remain (their probe path already acknowledges them):

- Vertex IDs are not stable across unite / AEDT versions. They pick by XY proximity (`tol_um=2`) and skip near-180° arc samples. That is the right algorithm; it can still miss or pick a neighbor after simplify/unite.
- Official Metal path fillets (`qgeometry` `fillet` column on `path` rows) are irrelevant here because these features are `poly`.
- Shapely `buffer` rounding of metal is not identical to an AEDT vertex fillet of the same radius. A/B (component) vs C/D (AEDT) can look slightly different even at 1.5 µm.

---

## 5. `DesignFlipChip`

Usage is official and appropriate for a flip-chip stack.

- Class: `qiskit_metal.designs.design_flipchip.DesignFlipChip`.
- Chips: `C_chip` at `center_z=0`, `size_z` negative; `Q_chip` at `chips["Q_chip"]["size"]["center_z"]`, `size_z` positive.
- Official default gap is **`"20 um"`**, documented as a placeholder; the docstring says to set it to the real bump height, e.g. `"8 um"`. qsim8 sets `FLIP_GAP = "14um"`, same as the Pi_all / L_OH inventories. Correct.
- `fit_chips()` writing `center_x/y` and `size_x/y` as unit strings back into `design.chips[chip]["size"]` is valid. Making `Q_chip` at least cover `C_chip` is the right geometric precaution.
- Substrate thickness left at the official **280 µm** default — confirm on purpose (see §2.12).
- `Q_chip` ground is later cropped in `export_ir.py`. That is an IR policy, not a Metal API; just don’t expect `design.chips["Q_chip"]["size"]` and the JSON ground rectangle to stay identical.

`MultiPlanar` / `LayerStackHandler` is the other official flip-chip option. Not required here; `DesignFlipChip` already matches two device-facing chips and a vacuum gap.

---

## 6. Ports: Eigenmode + 50 Ω lumped RLC

**This is the official Metal eigenmode practice, not a workaround.**

`QHFSSRenderer.create_ports` (`renderers/renderer_ansys/hfss_renderer.py`):

- Driven modal: `make_lumped_port(..., z0="<Z>ohm")`.
- Eigenmode: **does not** assign a lumped *port* (no excitation). It assigns `make_rlc_boundary(..., r="<Z>ohm")` on the same sheet.

qsim8’s `AssignLumpedRLC` with `RLC Type:= Parallel`, `UseResist:= True`, `Resistance:= 50ohm`, and a `CurrentLine` is the same boundary. Their comment that Eigenmode cannot take an excitation is correct. Using this for loaded Q is sound.

Caveats:

- Official Metal also calls `add_endcaps` first: a rectangular cutout is subtracted from ground so the sheet sits in the pin gap, width = pin width, depth = pin gap, along the pin normal. qsim8 does **not** use `pf.pins["p1"/"p2"]` to build that sheet, with a documented reason (those pins span the gap, not the conductor). They instead build an end-gap rectangle from `L_bus` / `L_ext` / `w` / `gap_bus`, current line from the metal end through the gap to ground. That is a valid end-launch layout **if** the sheet actually touches the center-conductor end and the ground inner edge, and is **not** later united or given the metal PEC boundary. Worth a check-model assertion.
- Fallback `AssignImpedance` with `50ohm` is **not** equivalent: it is Ω/sq and equals 50 Ω only for a square sheet. They already document this. Treat a fallback as a failed port, not a silent substitute.
- COM property names: they use `UseResist` / `UseInduct` / `UseCap` (not `UseResistance`). That matches AEDT’s official script format; do not “fix” these to PyAEDT-ish names without a live check.
- Default `cfg["solution_type"]` is `DrivenModal`; Eigenmode is a flag. Driven vs Eigenmode boundary assignment must stay in sync with the actual design type (`"eigen" in solution_type.lower()` is the same test Metal uses via `is_eigenmode()`).

---

## 7. 0.9.0 vs 0.10.1 (only what matters here)

[v0.10.1 release](https://github.com/qiskit-community/qiskit-metal/releases/tag/v0.10.1): **no breaking changes.** Relevant bits:

- `QComponent` default `chip` is still `"main"`. `DesignFlipChip` chip names and the 20 µm default gap are unchanged.
- `Airbridge` / `route_airbridges` already existed in 0.9.0; 0.10.1 only accepts unit strings for `crossover_length` and warns if `pitch` is smaller than the bridge footprint. qsim8 does not call these.
- Ansys renderer: digits-only object names become `_0`. qsim8 already sanitizes names in `clean()`.
- Python `>=3.11,<3.15`; PyAEDT extra pin unchanged (`>=0.21,<0.24` or `>=1.0.1` on 3.14).
- New headless helpers (`python -m qiskit_metal.watch`, component catalog) do not change the QComponent or PyAEDT contracts this project uses.

Recommendation: staying on 0.9.0 is API-safe for this stack. If they move to 0.10.1, re-run the assembly/export tests; do not expect to have to rewrite components.

---

## 8. Bottom line for Q to relay

- Custom components generally **do** use the current Metal API correctly (options, `add_qgeometry` poly, pins, `rebuild`, `DesignFlipChip` chip names, 14 µm gap).
- The one real API hole is **`PurcellFilter` ignoring `pos_x` / `pos_y` / `orientation`**; harmless only because PF is pinned at the origin.
- Skipping `QRenderer` for JSON + PyAEDT is justified; the pits are units, `keep_originals`, boolean order, fillet-vertex picking, PyAEDT 0.24, and anything official Metal would have drawn that they must now own (especially **no JJ lumped L**).
- Airbridges as 3D PyAEDT plates/posts at 2.47 µm are reasonable and clear the 14 µm flip gap; they are not Metal `Airbridge` components and will not appear in `qm.view`.
- `fillet_targets` after unite is a sound AEDT-sheet approach; the risk is missed/wrong vertices, not a bad API choice.
- Eigenmode **50 Ω lumped RLC** on a retained port sheet **is official Metal behavior** (`make_rlc_boundary`). Do not fall back to a 50 Ω/sq impedance boundary and call it the same thing.

---

## 9. Follow-up (Ex report §7)

Ex 主审第 7 节的五项补查写在 [`find-followup.md`](./find-followup.md)（2026-11-24）。未改用户代码。短结论：交付支节金属是 20 µm（文档写 10 µm，参考源码缺失）；既有 HFSS 衬底是 500 µm，280 来自 Metal 默认；无辐射空气盒与 Pi_all/工程 B 的 PEC 腔一致；集总 JJ 只在要对齐 Pi_all 或求比特/g 时才需要；2024.2 gRPC 应在 `finally` 里按场景调用 `release_desktop`。
