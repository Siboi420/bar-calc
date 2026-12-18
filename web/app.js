// bar-calc page: state, Pyodide worker RPC, plan canvas, mesh forms, tables.
// All rebar maths happens in Python (web_api.py) — this file only edits state.
import { Scene3D } from './scene3d.js';

const GRID_M = 0.100;          // 100 mm snap, same as the desktop canvas
const HIT_PX = 10;
const MESH_PALETTE = ['#e41a1c', '#4daf4a', '#984ea3', '#ff7f00',
  '#377eb8', '#a65628', '#f781bf', '#999999'];
const BAR_CATALOGUE = [6, 8, 10, 12, 13, 16, 19, 22, 25, 29, 32];
const EDGE_COLOUR = '#00ff3c';
const MIN_VERTICES = 3;

const state = {
  points: [[0, 0], [6, 0], [6, 4], [0, 4]],   // metres
  thicknessMm: 150, coverBottomMm: 25, coverTopMm: 25,
  slopeRunMm: 0, slopeStartMm: 0,
  meshes: [],
  result: null,
  history: [],
  drawing: false,
  circleTool: false,
  circleCentre: null,
  cursor: null,
};

// --------------------------------------------------------------- worker RPC

const worker = new Worker('worker.js', { type: 'module' });
let nextId = 0;
const pending = new Map();
worker.addEventListener('error', (event) => {
  setStatus(`worker error: ${event.message || event.type}`, true);
});
worker.addEventListener('messageerror', () => setStatus('worker message error', true));
let stageSince = Date.now();
let stageTicker = null;
function showStage(text) {
  stageSince = Date.now();
  const paint = () => {
    const seconds = Math.round((Date.now() - stageSince) / 1000);
    setStatus(seconds >= 3 ? `${text} — ${seconds} s` : text);
  };
  paint();
  if (stageTicker) clearInterval(stageTicker);
  stageTicker = setInterval(paint, 1000);
}
function stopStageTicker() {
  if (stageTicker) clearInterval(stageTicker);
  stageTicker = null;
}

worker.addEventListener('message', (event) => {
  const { id, result, error } = event.data;
  if (id === 'stage') { showStage(String(result)); return; }
  if (id === 'boot') { console.info('worker:', result); return; }
  const entry = pending.get(id);
  if (!entry) return;
  pending.delete(id);
  if (error) entry.reject(new Error(error));
  else entry.resolve(result);
});

function call(command, args = {}) {
  const id = ++nextId;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    worker.postMessage({ id, command, args });
  });
}

// --------------------------------------------------------------- payloads

function payload() {
  return {
    slab: {
      points_m: state.points.map(([x, y]) => [x, y]),
      thickness_m: state.thicknessMm / 1000,
      cover_bottom_m: state.coverBottomMm / 1000,
      cover_top_m: state.coverTopMm / 1000,
      slope_run_m: state.slopeRunMm ? state.slopeRunMm / 1000 : null,
      slope_start_m: state.slopeStartMm ? state.slopeStartMm / 1000 : null,
    },
    meshes: state.meshes.map((mesh) => ({
      direction: mesh.direction,
      spacing_m: (mesh.valueMm || 150) / 1000,
      n_bars: mesh.mode === 'No. bars' ? (mesh.nBars || 1) : null,
      cover_m: mesh.coverMm ? mesh.coverMm / 1000 : null,
      layer_side: mesh.side,
      layer_index: mesh.layer,
      hook_angle_deg: mesh.hookDeg ? Number(mesh.hookDeg) : null,
      hook_length_m: mesh.hookLenMm ? mesh.hookLenMm / 1000 : null,
      bend2_angle_deg: mesh.bend2Deg ? Number(mesh.bend2Deg) : null,
      bend2_length_m: mesh.bend2LenMm ? mesh.bend2LenMm / 1000 : null,
      extend_into_support_m: (mesh.extendMm || 0) / 1000,
      lap: mesh.laps || 0,
      colour: mesh.colour,
      bar_type: {
        name: `D${mesh.diameterMm}`,
        diameter_mm: mesh.diameterMm,
        colour: mesh.colour,
      },
    })),
  };
}

function setStatus(text, isError = false) {
  const node = document.getElementById('status');
  node.textContent = text;
  node.classList.toggle('err', isError);
}

async function recalculate() {
  if (state.points.length < MIN_VERTICES) {
    state.result = null;
    drawPlan();
    return;
  }
  try {
    setStatus('calculating…');
    state.result = await call('calc', { payload: payload() });
    stopStageTicker();
    setStatus(`${state.result.instances.length} bars`);
    drawPlan();
    renderMeshes();
    render3D();
    renderResults();
  } catch (error) {
    setStatus(error.message, true);
  }
}

// --------------------------------------------------------------- plan canvas

const planCanvas = document.getElementById('plan');
const ctx = planCanvas.getContext('2d');
const view = { scale: 60, offsetX: 60, offsetY: 460 };
let dragVertex = null;
let panOrigin = null;

function toScreen([x, y]) {
  return [view.offsetX + x * view.scale, view.offsetY - y * view.scale];
}

function toModel(px, py) {
  return [(px - view.offsetX) / view.scale, (view.offsetY - py) / view.scale];
}

function snap(value) { return Math.round(value / GRID_M) * GRID_M; }

function fitView() {
  if (!state.points.length) return;
  const xs = state.points.map((p) => p[0]);
  const ys = state.points.map((p) => p[1]);
  const w = planCanvas.clientWidth;
  const h = planCanvas.clientHeight;
  const spanX = Math.max(...xs) - Math.min(...xs) || 1;
  const spanY = Math.max(...ys) - Math.min(...ys) || 1;
  view.scale = Math.min((w - 60) / spanX, (h - 60) / spanY);
  view.offsetX = 30 - Math.min(...xs) * view.scale;
  view.offsetY = h - 30 + Math.min(...ys) * view.scale;
  drawPlan();
}

function drawPlan() {
  const dpr = window.devicePixelRatio || 1;
  const w = planCanvas.clientWidth || 1;
  const h = planCanvas.clientHeight || 1;
  planCanvas.width = Math.round(w * dpr);
  planCanvas.height = Math.round(h * dpr);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, w, h);

  const top = state.result?.slab?.top_points;
  const stroke = (points, colour, width, close = true) => {
    if (points.length < 2) return;
    ctx.strokeStyle = colour;
    ctx.lineWidth = width;
    ctx.beginPath();
    points.forEach((p, i) => {
      const [sx, sy] = toScreen(p);
      if (i) ctx.lineTo(sx, sy);
      else ctx.moveTo(sx, sy);
    });
    if (close) ctx.closePath();
    ctx.stroke();
  };

  for (const inst of state.result?.instances ?? []) {
    ctx.strokeStyle = inst.colour;
    ctx.lineWidth = 1;
    ctx.beginPath();
    inst.polyline_m.forEach((p, i) => {
      const [sx, sy] = toScreen(p);
      if (i) ctx.lineTo(sx, sy);
      else ctx.moveTo(sx, sy);
    });
    ctx.stroke();
  }

  stroke(state.points, EDGE_COLOUR, 1.8);
  if (top && state.slopeRunMm) stroke(top, '#00b32b', 1.2);

  // vertices + drawing preview
  state.points.forEach((point) => {
    const [sx, sy] = toScreen(point);
    ctx.fillStyle = '#00ff3c';
    ctx.fillRect(sx - 3, sy - 3, 6, 6);
  });
  const preview = state.cursor;
  if (state.drawing && preview && state.points.length) {
    const [lx, ly] = toScreen(state.points[state.points.length - 1]);
    const [cx, cy] = toScreen(preview);
    ctx.strokeStyle = '#ffd400';
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(lx, ly);
    ctx.lineTo(cx, cy);
    ctx.stroke();
    ctx.setLineDash([]);
  }
  if (state.circleTool && state.circleCentre && preview) {
    const radius = Math.hypot(preview[0] - state.circleCentre[0], preview[1] - state.circleCentre[1]);
    ctx.strokeStyle = '#ffd400';
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    const [cx, cy] = toScreen(state.circleCentre);
    ctx.arc(cx, cy, radius * view.scale, 0, Math.PI * 2);
    ctx.stroke();
    ctx.setLineDash([]);
  }
}

function pushHistory() {
  state.history.push(JSON.stringify({
    points: state.points, thicknessMm: state.thicknessMm,
    coverBottomMm: state.coverBottomMm, coverTopMm: state.coverTopMm,
    slopeRunMm: state.slopeRunMm, slopeStartMm: state.slopeStartMm,
  }));
  if (state.history.length > 100) state.history.shift();
}

function undo() {
  const previous = state.history.pop();
  if (!previous) return;
  const snapshot = JSON.parse(previous);
  Object.assign(state, snapshot);
  syncParams();
  recalculate();
}

function hitVertex(px, py) {
  const radius = HIT_PX;
  return state.points.findIndex((point) => {
    const [sx, sy] = toScreen(point);
    return Math.hypot(sx - px, sy - py) <= radius;
  });
}

planCanvas.addEventListener('mousedown', (event) => {
  const rect = planCanvas.getBoundingClientRect();
  const px = event.clientX - rect.left;
  const py = event.clientY - rect.top;
  if (event.button === 1) {
    panOrigin = [px, py, view.offsetX, view.offsetY];
    event.preventDefault();
    return;
  }
  if (event.button === 2) {
    const index = hitVertex(px, py);
    if (index >= 0 && state.points.length > MIN_VERTICES) {
      pushHistory();
      state.points.splice(index, 1);
      recalculate();
    }
    return;
  }
  const index = hitVertex(px, py);
  if (index >= 0 && !state.drawing && !state.circleTool) {
    dragVertex = index;
    return;
  }
  if (state.circleTool) {
    if (!state.circleCentre) {
      const [mx, my] = toModel(px, py);
      state.circleCentre = [snap(mx), snap(my)];
    } else {
      const [mx, my] = toModel(px, py);
      const radius = Math.hypot(mx - state.circleCentre[0], my - state.circleCentre[1]);
      applyCircle(radius);
    }
    return;
  }
  if (!state.drawing) {
    pushHistory();
    state.points = [];
    state.drawing = true;
  }
  const [mx, my] = toModel(px, py);
  state.points.push([snap(mx), snap(my)]);
  recalculate();
});

planCanvas.addEventListener('mousemove', (event) => {
  const rect = planCanvas.getBoundingClientRect();
  const px = event.clientX - rect.left;
  const py = event.clientY - rect.top;
  if (panOrigin) {
    view.offsetX = panOrigin[2] + (px - panOrigin[0]);
    view.offsetY = panOrigin[3] + (py - panOrigin[1]);
    panOrigin = null;
    panOrigin = [px, py, view.offsetX, view.offsetY];
    drawPlan();
    return;
  }
  if (dragVertex !== null) {
    const [mx, my] = toModel(px, py);
    state.points[dragVertex] = [snap(mx), snap(my)];
    recalculate();
    return;
  }
  const [mx, my] = toModel(px, py);
  state.cursor = [snap(mx), snap(my)];
  if (state.drawing || state.circleTool) drawPlan();
});

window.addEventListener('mouseup', () => {
  dragVertex = null;
  panOrigin = null;
});

planCanvas.addEventListener('contextmenu', (event) => event.preventDefault());
planCanvas.addEventListener('wheel', (event) => {
  event.preventDefault();
  const rect = planCanvas.getBoundingClientRect();
  const px = event.clientX - rect.left;
  const py = event.clientY - rect.top;
  const [mx, my] = toModel(px, py);
  const factor = event.deltaY < 0 ? 1.15 : 1 / 1.15;
  view.scale *= factor;
  view.offsetX = px - mx * view.scale;
  view.offsetY = py + my * view.scale;
  drawPlan();
}, { passive: false });

function applyCircle(radius) {
  if (!state.circleCentre || radius < GRID_M / 2) {
    state.circleCentre = null;
    drawPlan();
    return;
  }
  pushHistory();
  const [cx, cy] = state.circleCentre;
  const n = Math.max(24, Math.ceil(2 * Math.PI * radius / GRID_M));
  state.points = Array.from({ length: n }, (_, i) => {
    const angle = (2 * Math.PI * i) / n;
    return [Math.round((cx + radius * Math.cos(angle)) / GRID_M) * GRID_M,
            Math.round((cy + radius * Math.sin(angle)) / GRID_M) * GRID_M];
  });
  state.circleCentre = null;
  state.circleTool = false;
  document.getElementById('btnCircle').classList.remove('active');
  recalculate();
}

window.addEventListener('keydown', (event) => {
  if (event.target instanceof HTMLInputElement || event.target instanceof HTMLSelectElement) return;
  if (event.key === 'Escape') {
    state.drawing = false;
    state.circleCentre = null;
    state.circleTool = false;
    document.getElementById('btnCircle').classList.remove('active');
    drawPlan();
  } else if (event.key === 'z' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    undo();
  } else if (event.key === 'f' || event.key === 'F') {
    fitView();
  } else if (event.key === 'Enter' && state.drawing) {
    state.drawing = false;
    drawPlan();
  }
});

// --------------------------------------------------------------- geometry form

const paramInputs = {
  pThickness: 'thicknessMm', pCoverB: 'coverBottomMm', pCoverT: 'coverTopMm',
  pSlopeRun: 'slopeRunMm', pSlopeStart: 'slopeStartMm',
};

function syncParams() {
  document.getElementById('pThickness').value = state.thicknessMm;
  document.getElementById('pCoverB').value = state.coverBottomMm;
  document.getElementById('pCoverT').value = state.coverTopMm;
  document.getElementById('pSlopeRun').value = state.slopeRunMm;
  document.getElementById('pSlopeStart').value = state.slopeStartMm;
}

for (const [id, key] of Object.entries(paramInputs)) {
  document.getElementById(id).addEventListener('change', (event) => {
    const value = Number(event.target.value) || 0;
    if (key === 'thicknessMm' && value < 20) return;
    pushHistory();
    state[key] = value;
    recalculate();
  });
}

document.getElementById('btnDraw').addEventListener('click', () => {
  state.drawing = true;
  state.points = [];
  state.circleTool = false;
  document.getElementById('btnCircle').classList.remove('active');
  drawPlan();
});

document.getElementById('btnCircle').addEventListener('click', (event) => {
  state.circleTool = !state.circleTool;
  state.drawing = false;
  state.circleCentre = null;
  event.target.classList.toggle('active', state.circleTool);
  drawPlan();
});

document.getElementById('btnUndo').addEventListener('click', undo);
document.getElementById('btnFit').addEventListener('click', fitView);

const templateDlg = document.getElementById('templateDlg');
document.getElementById('btnTemplate').addEventListener('click', () => templateDlg.showModal());
document.getElementById('tplOk').addEventListener('click', async (event) => {
  event.preventDefault();
  const shape = document.getElementById('tplShape').value;
  const dims = {};
  if (shape === 'Square' || shape === 'Circle') {
    dims[shape === 'Circle' ? 'd' : 'b'] = Number(document.getElementById('tplB').value) / 1000;
  } else {
    dims.b = Number(document.getElementById('tplBt').value) / 1000;
    dims.l = Number(document.getElementById('tplL').value) / 1000;
    if (shape === 'Trapezoid') dims.B = Number(document.getElementById('tplBB').value) / 1000;
  }
  try {
    const { points } = await call('template', { kind: shape, dims });
    pushHistory();
    state.points = points;
    state.drawing = false;
    templateDlg.close();
    recalculate();
    fitView();
  } catch (error) {
    setStatus(error.message, true);
  }
});

function renderVertexTable() {
  const body = document.getElementById('vertexRows');
  body.replaceChildren();
  state.points.forEach((point, index) => {
    const row = document.createElement('tr');
    for (const text of [index + 1, (point[0] * 1000).toFixed(0), (point[1] * 1000).toFixed(0)]) {
      const cell = document.createElement('td');
      cell.textContent = String(text);
      row.append(cell);
    }
    body.append(row);
  });
}

// --------------------------------------------------------------- mesh forms

function defaultMesh(index) {
  return {
    direction: 'X', diameterMm: 10, mode: 'Spacing', valueMm: 150, nBars: 1,
    coverMm: 0, side: 'bottom', layer: 0, hookDeg: 0, hookLenMm: 0,
    bend2Deg: 0, bend2LenMm: 0, extendMm: 0, laps: 0,
    colour: MESH_PALETTE[index % MESH_PALETTE.length],
  };
}

function fieldRow(labelText, control) {
  const label = document.createElement('label');
  label.append(document.createTextNode(labelText), control);
  return label;
}

function numberInput(value, step, onChange, min = null) {
  const input = document.createElement('input');
  input.type = 'number';
  input.step = step;
  input.value = value;
  if (min !== null) input.min = min;
  input.addEventListener('change', () => onChange(Number(input.value)));
  return input;
}

function selectInput(options, value, onChange) {
  const select = document.createElement('select');
  for (const option of options) {
    const node = document.createElement('option');
    node.value = node.textContent = option;
    if (option === String(value)) node.selected = true;
    select.append(node);
  }
  select.addEventListener('change', () => onChange(select.value));
  return select;
}

function renderMeshes() {
  const list = document.getElementById('meshList');
  list.replaceChildren();
  state.meshes.forEach((mesh, index) => {
    const card = document.createElement('div');
    card.className = 'mesh';

    const head = document.createElement('div');
    head.className = 'mesh-head';
    const title = document.createElement('strong');
    const subtotal = state.result?.subtotals?.[index];
    title.textContent = subtotal
      ? `Mesh ${index + 1} — ${subtotal.bar_count} bars`
      : `Mesh ${index + 1}`;
    const swatch = document.createElement('input');
    swatch.type = 'color';
    swatch.value = mesh.colour;
    swatch.addEventListener('change', () => { mesh.colour = swatch.value; recalculate(); });
    if (mesh.side === 'bottom') {
      const hint = document.createElement('span');
      hint.className = 'hint';
      hint.style.padding = '0';
      hint.textContent = 'bottom: no slope wrap/contour';
      head.append(hint);
    }
    const remove = document.createElement('button');
    remove.textContent = 'Remove';
    remove.addEventListener('click', () => { state.meshes.splice(index, 1); recalculate(); });
    head.append(title, swatch, remove);
    card.append(head);

    const grid = document.createElement('div');
    grid.className = 'mesh-grid';
    const touch = () => recalculate();
    grid.append(
      fieldRow('Direction', selectInput(['X', 'Y'], mesh.direction,
        (v) => { mesh.direction = v; touch(); })),
      fieldRow('Bar', selectInput(BAR_CATALOGUE.map((d) => `D${d}`), `D${mesh.diameterMm}`,
        (v) => { mesh.diameterMm = Number(v.slice(1)); touch(); })),
      fieldRow('Mode', selectInput(['Spacing', 'No. bars'], mesh.mode,
        (v) => { mesh.mode = v; touch(); })),
      fieldRow(mesh.mode === 'No. bars' ? 'No. bars' : 'Spacing (mm)',
        mesh.mode === 'No. bars'
          ? numberInput(mesh.nBars, 1, (v) => { mesh.nBars = Math.max(1, v); touch(); }, 1)
          : numberInput(mesh.valueMm, 10, (v) => { mesh.valueMm = v; touch(); }, 10)),
      fieldRow('Cover (mm)', numberInput(mesh.coverMm, 5, (v) => { mesh.coverMm = v; touch(); }, 0)),
      fieldRow('Side', selectInput(['bottom', 'top'], mesh.side,
        (v) => { mesh.side = v; touch(); })),
      fieldRow('Layer', numberInput(mesh.layer, 1, (v) => { mesh.layer = v; touch(); }, 0)),
      fieldRow('Hook (deg)', selectInput(['0', '90', '135', '180'], String(mesh.hookDeg),
        (v) => { mesh.hookDeg = Number(v); touch(); })),
      fieldRow('Hook len (mm)', numberInput(mesh.hookLenMm, 5, (v) => { mesh.hookLenMm = v; touch(); }, 0)),
      fieldRow('Bend 2 (deg)', selectInput(['0', '90', '135', '180'], String(mesh.bend2Deg),
        (v) => { mesh.bend2Deg = Number(v); touch(); })),
      fieldRow('Bend 2 len', numberInput(mesh.bend2LenMm, 5, (v) => { mesh.bend2LenMm = v; touch(); }, 0)),
      fieldRow('Extend (mm)', numberInput(mesh.extendMm, 5, (v) => { mesh.extendMm = v; touch(); }, 0)),
      fieldRow('Laps', numberInput(mesh.laps, 1, (v) => { mesh.laps = v; touch(); }, 0)),
    );
    card.append(grid);
    list.append(card);
  });

  const toggles = document.getElementById('meshToggles');
  toggles.replaceChildren();
  // an empty visibility set means "not initialised yet": show everything, so
  // the checkboxes never claim a mesh is visible while nothing renders
  if (scene3d.meshVisible.size === 0) scene3d.showAllMeshes(state.meshes.length);
  state.meshes.forEach((mesh, index) => {
    const label = document.createElement('label');
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = scene3d.meshVisible.has(index);
    box.addEventListener('change', () => scene3d.setMeshVisibility(index, box.checked));
    label.append(box, document.createTextNode(`Mesh ${index + 1} (${mesh.direction})`));
    toggles.append(label);
  });
}

document.getElementById('btnAddMesh').addEventListener('click', () => {
  state.meshes.push(defaultMesh(state.meshes.length));
  scene3d.setMeshVisibility(state.meshes.length - 1, true);
  recalculate();
});

// --------------------------------------------------------------- results

function renderResults() {
  const body = document.getElementById('resultRows');
  const foot = document.getElementById('resultTotals');
  body.replaceChildren();
  foot.replaceChildren();
  const result = state.result;
  if (!result) return;

  for (const row of result.rows) {
    const tr = document.createElement('tr');
    for (const value of [row.mark, row.bar_type_name, row.diameter_mm.toFixed(0),
      row.cutting_length_m.toFixed(3), row.quantity, row.total_length_m.toFixed(3),
      row.total_weight_kg.toFixed(2)]) {
      const cell = document.createElement('td');
      cell.textContent = String(value);
      tr.append(cell);
    }
    body.append(tr);
  }

  const totals = document.createElement('tr');
  const label = document.createElement('td');
  label.colSpan = 5;
  label.textContent = `${result.slab.area_m2.toFixed(2)} m² slab`;
  const length = document.createElement('td');
  length.textContent = result.grand_total_length_m.toFixed(3);
  const weight = document.createElement('td');
  weight.textContent = result.grand_total_weight_kg.toFixed(2);
  totals.append(label, length, weight);

  const ratio = document.createElement('tr');
  const ratioCell = document.createElement('td');
  ratioCell.colSpan = 7;
  ratioCell.textContent = `Reinforcement ratio ${result.reinforcement_ratio_kg_m2.toFixed(2)} kg/m²`;
  ratio.append(ratioCell);
  foot.append(totals, ratio);
}

function download(name, blob) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

async function exportSchedule(kind) {
  if (!state.result) return;
  try {
    if (kind === 'csv') {
      const text = await call('csv', { payload: payload() });
      download('bar-schedule.csv', new Blob([text], { type: 'text/csv' }));
    } else {
      const buffer = await call('xlsx', { payload: payload() });
      download('bar-schedule.xlsx', new Blob([buffer],
        { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
    }
    setStatus(`${kind.toUpperCase()} exported`);
  } catch (error) {
    setStatus(error.message, true);
  }
}

document.getElementById('btnCsv').addEventListener('click', () => exportSchedule('csv'));
document.getElementById('btnXlsx').addEventListener('click', () => exportSchedule('xlsx'));

// --------------------------------------------------------------- files

async function saveProject() {
  try {
    const text = await call('save', { payload: payload() });
    download('slab-project.json', new Blob([text], { type: 'application/json' }));
    setStatus('project saved');
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function openProject(text) {
  try {
    const data = await call('calc', { payload: JSON.parse(text) });
    const slab = data.slab;
    pushHistory();
    state.points = slab.points.map(([x, y]) => [x, y]);
    state.thicknessMm = slab.thickness_m * 1000;
    state.coverBottomMm = slab.cover_bottom_m * 1000;
    state.coverTopMm = slab.cover_top_m * 1000;
    state.slopeRunMm = (slab.slope_run_m || 0) * 1000;
    state.slopeStartMm = (slab.slope_start_m || 0) * 1000;
    const project = JSON.parse(text);
    state.meshes = project.meshes.map((mesh, index) => ({
      ...defaultMesh(index),
      direction: mesh.direction,
      diameterMm: mesh.bar_type.diameter_mm,
      mode: mesh.n_bars ? 'No. bars' : 'Spacing',
      valueMm: mesh.spacing_m * 1000,
      nBars: mesh.n_bars || 1,
      coverMm: (mesh.cover_m || 0) * 1000,
      side: mesh.layer_side,
      layer: mesh.layer_index,
      hookDeg: mesh.hook_angle_deg || 0,
      hookLenMm: (mesh.hook_length_m || 0) * 1000,
      bend2Deg: mesh.bend2_angle_deg || 0,
      bend2LenMm: (mesh.bend2_length_m || 0) * 1000,
      extendMm: mesh.extend_into_support_m * 1000,
      laps: mesh.lap,
      colour: mesh.colour || MESH_PALETTE[index % MESH_PALETTE.length],
    }));
    syncParams();
    scene3d.showAllMeshes(state.meshes.length);
    await recalculate();
    fitView();
    setStatus('project loaded');
  } catch (error) {
    setStatus(error.message, true);
  }
}

async function importIfc(name, buffer) {
  try {
    setStatus('reading IFC…');
    const bytes = Array.from(new Uint8Array(buffer));
    const data = await call('ifc', { name, data: bytes });
    const first = data.slabs[0];
    pushHistory();
    state.points = first.slab.points.map(([x, y]) => [x, y]);
    state.thicknessMm = first.slab.thickness_m * 1000;
    state.slopeRunMm = 0;
    state.slopeStartMm = 0;
    syncParams();
    await recalculate();
    fitView();
    setStatus(data.slabs.length === 1 ? `imported ${first.name}`
      : `imported ${first.name} (${data.slabs.length} slabs, first used)`);
  } catch (error) {
    setStatus(error.message, true);
  }
}

document.getElementById('btnSave').addEventListener('click', saveProject);
document.getElementById('btnOpen').addEventListener('click',
  () => document.getElementById('fileProject').click());
document.getElementById('fileProject').addEventListener('change', async (event) => {
  const file = event.target.files?.[0];
  if (file) await openProject(await file.text());
  event.target.value = '';
});
document.getElementById('btnIfc').addEventListener('click',
  () => document.getElementById('fileIfc').click());
document.getElementById('fileIfc').addEventListener('change', async (event) => {
  const file = event.target.files?.[0];
  if (file) await importIfc(file.name, await file.arrayBuffer());
  event.target.value = '';
});

document.getElementById('btnNew').addEventListener('click', () => {
  pushHistory();
  state.points = [[0, 0], [6, 0], [6, 4], [0, 4]];
  state.thicknessMm = 150;
  state.coverBottomMm = 25;
  state.coverTopMm = 25;
  state.slopeRunMm = 0;
  state.slopeStartMm = 0;
  state.meshes = [defaultMesh(0), defaultMesh(1)].map((mesh, index) => ({
    ...mesh, direction: index === 0 ? 'X' : 'Y',
  }));
  state.meshes[1].colour = MESH_PALETTE[1];
  syncParams();
  scene3d.showAllMeshes(state.meshes.length);
  recalculate();
  fitView();
});

// --------------------------------------------------------------- tabs

function selectTab(button) {
  for (const sibling of button.parentElement.querySelectorAll('button')) {
    sibling.classList.toggle('active', sibling === button);
  }
  const pane = button.closest('.pane');
  for (const viewNode of pane.querySelectorAll('.view')) viewNode.classList.remove('active');
  const target = document.getElementById(`view-${button.dataset.view}`);
  target.classList.add('active');
  if (button.dataset.view === 'geometry') {
    drawPlan();
    fitViewIfNeeded();
  }
  if (button.dataset.view === 'view3d') {
    scene3d.resize();
    if (state.result) render3D();
  }
}

let framedOnce = false;
function fitViewIfNeeded() {
  if (framedOnce) {
    drawPlan();
    return;
  }
  framedOnce = true;
  fitView();
}

for (const tabs of [document.getElementById('leftTabs'), document.getElementById('rightTabs')]) {
  tabs.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (!button) return;
    selectTab(button);
  });
}

// --------------------------------------------------------------- 3D hooks

const scene3d = new Scene3D(document.getElementById('scene'), document.getElementById('backend'));

function render3D() {
  if (!state.result) return;
  scene3d.build(state.result, state.meshes);
}

document.getElementById('btnResetView').addEventListener('click', () => {
  scene3d.resetView();
  scene3d.build(state.result, state.meshes);
});

document.getElementById('cutAxis').addEventListener('change', (event) => {
  const axis = Number(event.target.value);
  document.getElementById('cutRow')?.classList.toggle('on', axis !== 0);
  scene3d.setCut(axis, Number(document.getElementById('cutSlider').value) / 100);
});

document.getElementById('cutSlider').addEventListener('input', (event) => {
  scene3d.setCut(Number(document.getElementById('cutAxis').value), Number(event.target.value) / 100);
});

window.addEventListener('resize', () => {
  drawPlan();
  scene3d.resize();
});

// --------------------------------------------------------------- boot

async function boot() {
  // The 3D renderer may take a while (or never start without a GPU): the plan
  // and the schedule must not wait for it.
  scene3d.init().then((ok) => {
    // the badge already reports the 3D backend: don't clobber the boot status
    if (ok && state.result) render3D();
  }).catch((error) => console.warn(error));
  try {
    const data = await call('default');
    state.points = data.slab.points.map(([x, y]) => [x, y]);
    state.thicknessMm = data.slab.thickness_m * 1000;
    state.coverBottomMm = data.slab.cover_bottom_m * 1000;
    state.coverTopMm = data.slab.cover_top_m * 1000;
    state.meshes = [
      { ...defaultMesh(0), direction: 'X' },
      { ...defaultMesh(1), direction: 'Y', colour: MESH_PALETTE[1] },
    ];
    scene3d.showAllMeshes(state.meshes.length);
    syncParams();
    await recalculate();
    fitView();
    renderVertexTable();
    if (state.result) setStatus('ready');
  } catch (error) {
    setStatus(`core failed to load: ${error.message}`, true);
  }
}

// keep the vertex table in step with every recalculation
const originalDraw = drawPlan;
drawPlan = function patchedDrawPlan() {
  originalDraw();
  renderVertexTable();
};

boot();
