# AGENTS.md — bar-calc

RC rebar take-off tool: draw/import a slab footprint, lay out mesh layers, get a
cut-length schedule (CSV/XLSX) and a 3D preview. Desktop app is PySide6; the
calculation core is pure Python (shapely + numpy) and CLI-testable.

## How to run

- Python env: `.venv/bin/python` (3.12). Never system python.
- CLI (Case-1 acceptance take-off): `.venv/bin/python cli.py`
- Browser app (full feature set, no install): `.venv/bin/python serve.py`
  → http://127.0.0.1:8000 (see "Browser app" below). Run
  `.venv/bin/python vendor.py` once first: it stores the Pyodide runtime and
  the shapely/numpy/openpyxl wheels in web/vendor/ (gitignored, ~16 MB), after
  which the page loads in ~2 s and works offline. Without it the page pulls
  ~12.5 MB from jsDelivr on the first load (tens of seconds on a slow link).
- WebGPU by browser on this machine: chromium needs `--enable-unsafe-webgpu`;
  Firefox needs `dom.webgpu.enabled=true` in about:config. Without those the
  3D view runs on the WebGL2 fallback, which is expected, not a bug.
- GUI: `.venv/bin/python main_window.py` (native Wayland). NVIDIA open
  kernel module (620.x) + Wayland spams `eglSwapBuffers failed with
  0x3003` (known driver-side issue, KDE bko#480800 / NVIDIA #784) while
  rendering stays correct — main_window.py silences that category via
  `QT_LOGGING_RULES=qt.qpa.wayland=false` (setdefault; an explicit env
  value wins; note the bare-category rule — `qt.qpa.wayland.*=false`
  does NOT match the bare category). `QT_QPA_PLATFORM=xcb` also works
  if Wayland misbehaves.
- UI lag (fullscreen + 3D viewport stuttering for seconds) is NOT the
  app logic: the whole 3D mechanism is fast (`set_scene` 64 ms incl.
  axes/lights/camera, per-frame `render()` avg 1.6 ms on a 956-bar
  scene; 2D paints 0.2 ms; 60 Hz synthetic pan and 3D camera rotation
  in fullscreen show 0 stalls >60 ms, 3D render 3.9 ms/frame). The
  stall is VRAM exhaustion, confirmed by the in-process watchdog
  `/tmp/lag_watch.py`: the stall lands in a `MouseMove` on QtInteractor
  (2.29 s), window close 2.5 s, tab button release 1.2 s — all GL paths.
  Kernel log has 1290x `nvidia-drm ... Failed to allocate NVKMS memory
  for GEM object` and KWin logs `Failed to allocate a graphics buffer
  for a swapchain` (110 NVKMS in the stall minute alone). Cause:
  strata holds ~9.6 GiB of 11.3 GiB; free VRAM is 357 MiB before the
  app, 180 MiB with the app fullscreen on the 3D tab (bar-calc needs
  ~177 MiB there, VTK 8x MSAA alone ~54 MiB — SetMultiSamples(0) would
  free that). Fullscreen + 3D is the worst case because the swapchain
  and the MSAA FBO are biggest. Real-pointer injection is unavailable
  (uinput device registers ID_INPUT_MOUSE=1 but KWin never moves the
  pointer; XWayland XTest is a no-op). Fix on the machine: free VRAM
  (close Firefox ~229 MiB / Slack ~95 / Hermes ~104) or raise strata's
  `--vram-reserve-mib` (currently 512; strata settings key
  `vram_reserve_mib`, needs a strata restart). Not a bar-calc fix.
- IFC import sample: `samples/slab.ifc` (used by tests/test_calc.py)

## How to verify

- Tests (GUI runs offscreen, no display needed):
  `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` → currently 93 passed
- Lint: `.venv/bin/ruff check .`
- Acceptance numbers (Case-1: 6.0 × 4.0 m slab, t=150, covers 25, d10@150 both
  directions): **318.650 m / 196.46 kg**, area 24.00 m². These exact values are
  asserted in tests/test_gui.py — never "fix" them.

## Module map

| File | Role |
|------|------|
| model.py | Domain dataclasses (Slab, Mesh, BarType, CalculationResult) |
| units.py | mm↔m conversion — the ONLY place conversions happen |
| calc.py | Rebar length/weight pipeline (inward buffer, centrelines, clips, hooks, 3D polylines; shared layer coordinate across faces; `inset_polygon` mitre-insets the top face for sloped slabs; slope-wrapped top mesh — top bars run down the sloped face parallel to it at constant cover, legs counted in plan/cutting length; slope CONTOUR bars — every top mesh grows plain bars parallel to the base edge on its two termination faces, rows distributed along the sloped face with exact perpendicular cover) |
| geometry_view.py | Geometry tab: interactive plan canvas + vertex table + slab params + shape Template dialog (square/circle/trapezoid/triangle) + Circle tool + Slope run / Slope start spins; parameter edits (thickness, covers, slopes) emit `canvas.changed` so Results and the 3D viewport refresh on every geometry update; the status label word-wraps (its text width used to be the left pane's minimumSizeHint) |
| reinf_view.py | Reinforcement tab: bar library + collapsible mesh list (QTreeWidget, no table grid: a collapsed mesh row shows only its mesh ID/number; expanding lists every variable — Direction, Bar, Mode, Spacing, Cover, Side, Layer, Hook, Bend 2, Extend, Laps, Colour — one per line as labelled combos/edits/a swatch button on the detail child, collapsed by default; the widget maps are stored on the detail item via `Qt.ItemDataRole.UserRole`); Spacing / No. bars modes, custom hook + bend 2 lengths, per-mesh colour |
| results_view.py | Results tab: schedule table + CSV/XLSX export |
| view_3d.py | 3D tab: pyvista scene in Qt (hooked bars drawn with bent legs; corner XYZ axes; reset view; sloped prisms — inset top cap + sloped wall quads; `slope_start_m` adds a vertical wall band under the sloped one; black background + green feature edges + sun + headlight lights — NO slab faces at all (100% transparent: only edges + bar tubes are drawn), no shadow pass, no ground plane, no opacity slider; `_setup_rendering` reinstalls the lights after every `clear()`) |
| ifc_import.py | Read-only IfcSlab footprint recovery |
| project_io.py | JSON save/load (SI units, PROJECT_VERSION = 7; older versions load with the new fields = None) |
| export.py | CSV/XLSX writers (openpyxl) |
| main_window.py | QMainWindow: horizontal QSplitter — left QTabWidget (Geometry, 3D), right QTabWidget (Reinforcement, Results, ~1/4 of window width by default, stretch 3:1); File menu; 3D scene rebuild deferred until the 3D tab (in the LEFT panel) is shown — `_recalculate` checks `_left_tabs.currentWidget() is view_3d` |
| cli.py | CLI entry + `case1_inputs()` shared with tests |
| serve.py | Static server for the browser app (stdlib http.server): web/ as the document root plus `/core/<module>.py` for the whitelist in `CORE_MODULES` |
| web/index.html, web/app.js | Browser app: geometry canvas (Canvas2D), mesh forms, schedule, file IO; talks to the Python core through web/worker.js |
| web/scene3d.js | 3D viewport in the browser: three.js WebGPURenderer (WebGL2 fallback), green edges + per-mesh bar lines, mesh visibility, cut plane, reset view |
| web/worker.js | Pyodide worker: loads shapely, the core modules and `web_api`, answers `{id, command, args}` |
| web_api.py | The browser's only Python entry point (`handle_json`): default/calc/save/csv/xlsx/ifc/template commands, JSON in and out |
| ifc_lite.py | ifcopenshell-free IFC slab reader (STEP text + extruded area solid), used by the browser |
| shapes.py | Qt-free outline maths shared by both front ends: `GRID_M`, `circle_points`, `template_points` |

## Browser app

- Runs the SAME calculation code in the browser: `web/worker.js` boots Pyodide
  (0.28.2 from jsDelivr), loads shapely, writes the core modules
  (`serve.CORE_MODULES`) into the MEMFS and calls `web_api.handle_json`. No
  calculation is reimplemented in JavaScript — keep it that way.
- Why JSON at the boundary: Pyodide turns a JS `null` into `JsNull`, not
  `None`, so proxy conversion broke `parse_project` on a flat slab. `handle_json`
  is JSON in / JSON out and `worker.js` does `JSON.stringify`/`parse`.
- Firefox quirk that bit us: a module worker whose top level `await`s drops
  messages posted before that await returns, so `web/worker.js` keeps NO
  top-level await — `self.onmessage` is assigned synchronously and all async
  setup (runtime resolve, `import()` of pyodide.mjs) lives inside `boot()`.
  Symptom when broken: the page sits with an empty status and never loads.
- First load downloads ~12.5 MB (pyodide.asm.wasm 8.6 MB + numpy 3.1 MB +
  shapely 0.8 MB) from jsDelivr and takes ~10 s here; the browser cache makes
  the next load ~2 s. `worker.js` forwards Pyodide's own stdout/stderr and the
  package `messageCallback` as `stage` messages and `app.js` adds an elapsed
  counter, so a slow load shows progress ("Loading numpy, shapely — 6 s")
  instead of looking stuck. Keep that feedback when touching the boot path.
- Commands: `default` (Case-1 sample), `calc`, `save` (project-file text),
  `csv`, `xlsx` (openpyxl via micropip, bytes back), `ifc`, `template`.
- `ifc_lite.py` replaces ifcopenshell in the browser (it cannot run in WASM).
  It reads STEP text and covers an IfcSlab whose representation holds an
  IfcExtrudedAreaSolid with a polyline/composite or rectangle profile, placed
  by the extrusion Position + ObjectPlacement. Rect profiles are
  corner-anchored at their Position, matching `ifc_import._profile_points_xy`
  — the two readers must agree on `samples/slab.ifc`
  (`test_ifc_lite_matches_ifcopenshell_on_the_sample`). Anything else is
  refused with the element named; the desktop app keeps ifcopenshell.
- Outline maths lives in `shapes.py` (no Qt): the desktop canvas imports
  `GRID_M`, `circle_points`, `template_points` from it and so does `web_api`,
  so a circle or a template is one implementation, not two.
- 3D: `WebGPURenderer` with `forceWebGL` when `navigator.gpu` is missing; if
  even WebGL2 fails the badge says "no 3D (GPU unavailable)" and the plan plus
  the schedule keep working (3D init must never block loading — it is not
  awaited by `boot()`). On this machine chromium needs
  `--enable-unsafe-webgpu` for WebGPU, and the three.js CDN import needs
  network.
- 3D edges are built as rings + band seams: one ring per band boundary
  (bottom, `slope_start_m` when set, top face) and a seam at every matching
  outline vertex between consecutive rings. That is what draws the vertical
  corner edges of a flat slab and the hips of a sloped one — gating the seams
  on `slope_run_m` (as an earlier version did) leaves flat slabs edgeless.
- 3D gestures follow VTK's trackball mapping, because that is what the
  desktop viewport does: left drag rotates, middle drag (or shift + left)
  pans the focal point, right drag dollies by drag distance / canvas height,
  the wheel dollies per notch, right-click opens no menu, and "Reset view"
  restores the iso camera (camera along +X+Y+Z) — pixel-identical to the
  initial view. Don't make every drag rotate: pan and dolly must stay
  separate gestures.
- UI mirrors the desktop: left tabs Geometry (draw / circle / template / undo /
  fit, t + covers + slope spins, vertex table) and 3D (mesh toggles, cut
  axis + slider, reset view); right tabs Reinforcement (bar, direction, mode,
  spacing or count, cover, side, layer, hook + hook len, bend 2 + len, extend,
  laps, colour, add/remove) and Results (schedule, CSV, XLSX).
- Edits recalculate through the worker on every change; `payload()` builds the
  project shape from the UI state, so the browser and the desktop files are
  the same format.

## Conventions

- Internal computation is SI (metres, kg). The UI speaks mm. All conversion at
  the units.py boundary only — never scatter `*1000`/`/1000` elsewhere.
  Bar diameters are the exception: catalogued in mm (model.py docstring).
- Every rebar segment from a clipped centreline is one bar — no bounding boxes,
  keep short stubs (L-shaped slabs yield multiple lengths per direction).
- Flat layout: modules import each other by bare name (conftest.py puts the
  root on sys.path). No package structure, no setup.py.
- `shortcut:` comments mark deliberate deferrals (see view_3d.py) — keep the form.

## Reinforcement / mesh specifics

- Layer numbering is shared across faces (`calc._top_layer_offset` +
  `_bar_z_m`): bottom layers count UP from the bottom cover (layer 0 =
  bottom cover line); top layers continue after them (`offset = max bottom
  layer + 1`) and count DOWN from the top cover — the first top layer sits
  on the top cover line. A top layer index below the offset lands above the
  top cover line. Asserted by `test_layer_index_shared_across_faces`.

- Mesh rows support two placement modes via the Mode combo: "Spacing" (n =
  floor((L_db)/spacing)+1, centred) and "No. bars" (`Mesh.n_bars`, exactly n
  rows, derived spacing = span/n, wins over `spacing_m`). The value column is
  shared; in count mode its text is parsed as the bar count. `Mesh.n_bars`
  must be None or >= 1.
- `MeshSubtotal.effective_spacing_m` reports the spacing actually used (the
  derived span/n in count mode); the reinf preview appends it for count-mode
  meshes.
- Every `BarInstance` carries `polyline_m`: the 3D drawing polyline (hook leg
  → extension end A → extension end B → hook leg; legs bend into the slab,
  +z bottom / −z top; 180° return legs fold back over the bar offset by 1 db).
  Cutting/plan lengths are unaffected. `view_3d.build_bar_lines` emits each
  polyline as consecutive two-point cells — the per-cell point duplication is
  what keeps `truncate_for_cut`'s pairing exact; don't "share" points across
  cells.
- Project files: PROJECT_VERSION = 7. v2 adds `n_bars`, v3 `hook_length_m`,
  v4 the `bend2_*` pair, v5 `slope_run_m`, v6 `slope_start_m`, v7 `Mesh.colour`;
  older files load with the new fields defaulting to None. `load_project`
  accepts every supported version.
- Custom hook length: the "Hook len (mm)" column (right of Hook (deg)) sets
  `Mesh.hook_length_m` — the straight leg per hooked end. It overrides the
  factor×db formula INCLUDING the 65 mm floor; the bend deduction still applies
  to the cut length, and the 3D leg draws at the custom length. It only takes
  effect when a hook angle is set (no angle → ignored).
- Second bend: "Bend 2 (deg)" + "Bend 2 len (mm)" (`Mesh.bend2_angle_deg`,
  `Mesh.bend2_length_m`). The second bend starts at the END of the first hook
  leg, uses the same direction convention (cos θ·outward + sin θ·ŝ) and the
  same cut-length treatment (leg − bend deduction per end). Requires a hook
  angle (validated in `Mesh.__post_init__`); its length override wins over the
  formula like `hook_length_m`. Hooked+second-bend bars draw as 5 two-point
  cells (6-point polyline).
- 3D lag: every `changed` signal marks the scene dirty (`_pending_scene`);
  `view_3d.set_scene` runs only when the 3D tab is already active or gets
  selected (`main_window._flush_scene`). Don't call `set_scene` directly from
  `_recalculate` again — that rebuild on every edit was the lag cause. This
  includes geometry PARAMETER edits (thickness/covers/slopes): `_on_param_changed`
  emits `canvas.changed` (not just a panel refresh), so Results and the 3D
  viewport update on every geometry change.
- Per-mesh colour: each mesh row has a Colour swatch button (`Mesh.colour`,
  hex string, v7) — independent of the bar size. The button initialises to
  `mesh.colour or bar_type.colour`; the 3D actor and legend swatch use the
  same fallback (`mesh.colour or mesh.bar_type.colour`). New rows get a
  distinct colour from `MESH_PALETTE` (deliberately different from the bar
  library palette). Parsing a row always yields an explicit colour string —
  an old file's None becomes the bar colour on first save.
- 3D orientation reference: `set_scene` adds a stationary (non-interactive)
  XYZ widget in the viewport corner via `interactor.add_axes(interactive=False)`
  after `interactor.clear()`; add_axes self-replaces a stale widget, so it is
  safe on every rebuild. Scene rebuilds keep the user's camera: `set_scene`
  grabs position/focal/up while `_slab_full` is set and restores them after
  the rebuild — only the first build (or after `clear_scene`) resets to iso.
  "Reset view" (`_reset_camera`) sets
  `camera_position = "iso"` before `reset_camera()` — it restores the default
  isometric orientation, not just a re-fit of the current one.
- QtInteractor has no public `axes_widget` attribute (pyvista stores the widget
  on an internal Renderer); the offscreen tests in tests/test_view_3d.py find
  the widget by diffing `gc.get_objects()` for `vtkOrientationMarkerWidget`
  instances around `set_scene`.

## Sloped footings / templates / circle tool

- Sloped footing = `Slab.slope_run_m` (None = flat). The top face is the base
  outline mitre-inset by the run (`calc.inset_polygon`); thickness stays
  constant, so wall quads become exact sloped faces. Mitre (not shapely
  buffer) keeps vertex count/order and 1:1 pairing for the 3D walls. An
  over-large run collapses/inverts the polygon — `inset_polygon` checks area
  AND `within(original)` (a symmetrically inverted mitre still has area > 0).
  `calc._offset_polygon` applies the inset before top-layer cover offsetting.
- Top reinforcement of a sloped slab sits on the reduced face: span shrinks by
  2×run, z stays at the top-cover line. Asserted by
  `test_sloped_slab_top_reinforcement_on_reduced_face` (6×4 slab, run 0.6 →
  top X-bar centreline on the reduced face — 4.75 m span, z 0.27 — wrapped
  plan length 4.75 + 2·hypot(0.54, 0.27) — the legs run parallel to the face;
  bottom X-bar 5.9).
- Slope wrap: on a sloped slab every top-mesh bar continues past the reduced
  top face DOWN the sloped face to the bottom of the slope. The leg runs
  PARALLEL to the inclined face (`calc._slope_leg_end_m`), so the bar keeps
  its cover to the sloped surface the whole way down — a chord to the corner
  used to taper that cover to zero at the toe, which reads as bars that leave
  the surface. Start point from `_wrap_leg_endpoint_m` (a ray along the
  outward normal of the offset-boundary edge, vertex normals averaged as in
  `inset_polygon`); the leg travels `(z − z_end)·run/Δt` in plan, capped by
  the distance to the base outline, ending at z = `slope_start_m or 0`. Both
  leg lengths count in plan AND cutting length;
  `centreline_m` stays the flat reduced-face pair (the wrap lives in
  `polyline_m` only), so flat-slab tests and Case-1 numbers are untouched.
  Wrapped plain bars draw as 3 cells, hooked as 5
  (`test_wrapped_bars_render_expected_cells`); leg ends stay inside the
  footprint at the slope bottom, never dragged out to the corner
  (`test_slope_wrap_legs_land_on_base_outline`, L-shaped outline).
  Hooks/bends and the extension attach at the LEG ends and follow the layer
  rule — a top bar's 90° hook points DOWN there too (user preference: never
  upward), so on a full slope the hook may dip below the base plane.
- Slope contour bars (`calc._slope_contour_bars`): every top mesh on a sloped
  slab also grows contour bars ON the sloped face, parallel to the mesh bars:
  a Y mesh gets Y-running bars on the x=min/x=max slope faces, an X mesh gets
  X-running bars on the y=min/y=max faces. Rows fill the cover band
  (`_contour_rows_m`): z from `max(slope_start, cover)` (the bottom of the
  sloped face, one cover above the bottom plate) up to `thickness − cover`
  (cover to the top face), anchored at the bottom of the band and stepping
  up-slope at the mesh spacing — so the slope grid reaches the edge with
  cover instead of a spacing short. A band thinner than two covers
  (`slope_start_m` near the thickness) cannot hold a full-cover layer, so its
  cover drops to half the band and rows survive (the old
  perpendicular→horizontal clear term blew up as Δt → 0 and silently deleted
  every slope bar). A row whose cover offset pushes its plan inset past `run`
  (the top-face edge) is DROPPED, never clamped onto that edge: clamping put
  every row of a short steep band on the top-face outline, which reads as
  "bars only on the flat top" (t=600/run=500/start=500 with 50 cover now gets
  2 rows per face at 255 and 402 mm from the base edge). Row s
  sits at z = thickness − s·Δt and its cross-section is
  `inset_polygon(base, run·(1−s) + cover·L_face/Δt)` — the horizontal cover
  offset is the exact perpendicular→horizontal conversion, so the true
  perpendicular cover to the inclined face equals the mesh cover. Each row's
  bar is the extreme boundary edge on that cross-section (cut just inside the
  extreme edge, running the mesh direction) — a PLAIN chord lying on the
  slope, no corner legs: a leg down the adjacent face would have to bend 90°,
  and the flat mesh's wrap legs already carry bars down the slope. Extension,
  hooks and the second bend attach at its ends via `_bar_polyline_m` /
  `_cutting_length_m` like any flat bar (plain: 2-point polyline, hooked:
  4-point, hooked+bend2: 6-point). A zero-length leg is handled by
  `_extend_along_leg_m`'s `fallback` (extensions/hooks run along the bar
  axis). They share
  the parent `mesh_index` (mesh colour + subtotal) and form separate schedule
  marks by their distinct lengths. `slope_start_m` shortens the face (Δt) and
  the leg end z. Bottom meshes get none. Asserted by `test_slope_contour_*`.
- 3D sloped prism: `view_3d.build_slab_mesh` earcuts the inset polygon for the
  top cap; cell-count invariant `2*len(tris) + len(points)` still holds
  (`test_slab_prism_sloped`).
- Partial-depth slope = `Slab.slope_start_m` (None/0 = taper from the bottom
  face). The walls stay vertical from the bottom up to that height, then taper
  to the same inset top outline — so bar placement is UNCHANGED (top mesh still
  on the inset outline, bottom on the full one; asserted by
  `test_slope_start_wraps_to_slope_bottom` — only the wrap legs move, ending at
  `slope_start_m` instead of the slab bottom, so the top lengths differ).
  Validation: needs `slope_run_m`,
  must be ≥ 0 and < thickness. In 3D `build_slab_mesh` adds a ring at
  `slope_start_m` (full outline) → the wall becomes two bands and the cell
  count grows by `len(points)` (`test_slab_prism_sloped_partial`). The "Slope
  start" spin is 0 = slope from the bottom face; 0 saves as None (v6).
- Circle tool (canvas): toggle Circle in the Geometry panel, click the centre,
  move the mouse for the radius, click (or type mm + Enter) to place. The
  circle is approximated by `circle_points` with chords ≤ GRID_M so every
  vertex lands on the 100 mm snap grid — no new primitive, the point pipeline
  is unchanged. Radius below GRID_M/2 cancels with a readout; Esc cancels.
- Template dialog ("Template…" button): square / circle / triangle / trapezoid
  footings (the shapes from the reference diagram) placed centred on the
  origin via `template_points`; replaces the outline, undoable.
- Slope run UI: "Slope run" spin in mm; 0 → `None` (flat). Stored as metres on
  the canvas; `get_slab`/`set_slab` plumb it through, and `main_window` needs
  no changes — it already passes the Slab object through.

## Geometry canvas specifics

- Scene units are metres; 100 mm snap grid; overlay geometry (edges, handles,
  crosshair, dimension line) is drawn in device pixels in `drawForeground` via
  `painter.worldTransform()` so it stays constant-size at any zoom.
- Hit radius is pixel-based: `HIT_RADIUS_PX / transform().m11()` in scene units.
- Black CAD look: bg `#000000` + green edges (`EDGE_COLOR`) is the intended
  look — don't "restore" the grid. The 100 mm snap still runs on `GRID_M`
  (invisible logic); only the visual grid was removed.
- Drawing mode: a left-click on empty space enters it (the entering click also
  places the point); Esc pauses it (crosshair/dimension/HUD hidden, typed
  digits cleared); the next click resumes appending. While drawing, type a
  distance in mm + Enter to place an exact (unsapped) vertex along the
  crosshair direction — falls back to last-segment extension, then +X.
  Distance-entry appends go through `append_vertex`, so they are undoable.
- Tests issue synthetic mouse events at 20 px/m (`_canvas_with_points`); the
  docstring there explains the pixel-rounding budget. Key events are built as
  `QKeyEvent(type, key, NoModifier, "*")` and dispatched straight to
  `canvas.keyPressEvent` (offscreen, no focus needed); the canvas reads key
  codes, not text.
- Wheel zoom pins the scene point under the cursor, done explicitly in
  `_zoom_step` via scrollbar adjustment — Qt's own AnchorUnderMouse does
  NOT work here because `mouseMoveEvent` never calls super, so Qt's
  `lastMouseMoveScenePoint` anchor input is never updated. Don't "simplify"
  it back to relying on the anchor setting.
- Middle-button drag pans the view (scrollbar values driven from a press-time
  anchor — the same mechanism as Qt's `ScrollHandDrag`, which is left-button
  only). The `sceneRect` is a fixed, deliberately oversized rect (`SCENE_RECT_M`)
  so the scroll range is never zero — pan works at any zoom, even when the
  drawing fits the viewport (the old small workspace rect made pan a silent
  no-op in exactly that state). Pan never touches `_drag_index`/`_cursor` or
  emits `changed`.
- `fit_view` targets the drawn footprint (+ 2 m margin), not the fixed sceneRect.
  The view re-centres on the content on resize until the user pans/zooms/fits
  (`_view_touched`), so the initial framing survives the layout resizing the
  canvas after construction.
- The vertex table (bottom-left of the tab) mirrors `canvas.points_m` as
  #/X/Y (mm), read-only, refreshed on every `changed` signal — appends, undo,
  deletes and imports all stay in sync for free.
- Undo history: canvas edits only; `set_points()` (import/load) clears it.

## Git

- Repo initialised 2026-12-16; history starts at baseline commit `e2534b5`
  (there is nothing before it). Commit after each finished run with
  `git -c user.name=... -c user.email=...` if git identity is unset; keep the
  tree clean at the end.