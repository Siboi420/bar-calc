// bar-calc web UI: plan on a 2D canvas, 3D in WebGPU, schedule in the table.
// The take-off itself is computed by the Python core behind /api/calc.
import * as THREE from 'three';

const EDGE_COLOUR = 0x00ff3c;
const planCanvas = document.getElementById('plan');
const sceneCanvas = document.getElementById('scene');
const planCtx = planCanvas.getContext('2d');
const backendBadge = document.getElementById('backend');

let data = null;          // last /api response
let renderer = null;      // three WebGPURenderer
let scene = null;
let camera = null;
let barGroup = null;

// ---------------------------------------------------------------- data load

async function loadDefault() {
  const res = await fetch('/api/default');
  applyData(await res.json());
}

async function loadProject(text) {
  showError('');
  const res = await fetch('/api/calc', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: text,
  });
  const payload = await res.json();
  if (!res.ok || payload.error) { showError(payload.error || res.statusText); return; }
  applyData(payload);
}

function showError(msg) { document.getElementById('err').textContent = msg; }

function applyData(payload) {
  data = payload;
  drawPlan();
  drawTable();
  build3D();
}

// ---------------------------------------------------------------- 2D plan

function drawPlan() {
  if (!data) return;
  const dpr = window.devicePixelRatio || 1;
  const w = planCanvas.clientWidth;
  const h = planCanvas.clientHeight;
  planCanvas.width = Math.round(w * dpr);
  planCanvas.height = Math.round(h * dpr);
  const ctx = planCtx;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, w, h);

  const pts = data.slab.points;
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => p[1]);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const minY = Math.min(...ys), maxY = Math.max(...ys);
  const pad = 24;
  const s = Math.min((w - 2 * pad) / (maxX - minX || 1), (h - 2 * pad) / (maxY - minY || 1));
  // plan y grows downward on screen
  const X = (x) => pad + (x - minX) * s;
  const Y = (y) => h - pad - (y - minY) * s;

  // footprint + reduced top face
  ring(pts, '#00ff3c');
  if (data.slab.slope_run_m) ring(data.slab.top_points, '#00b32b');

  // bar centrelines, coloured per mesh
  ctx.lineWidth = 1;
  for (const inst of data.instances) {
    const line = inst.polyline_m;
    ctx.strokeStyle = inst.colour;
    ctx.beginPath();
    ctx.moveTo(X(line[0][0]), Y(line[0][1]));
    for (let i = 1; i < line.length; i++) ctx.lineTo(X(line[i][0]), Y(line[i][1]));
    ctx.stroke();
  }

  function ring(points, colour) {
    ctx.strokeStyle = colour;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    points.forEach((p, i) => (i ? ctx.lineTo(X(p[0]), Y(p[1])) : ctx.moveTo(X(p[0]), Y(p[1]))));
    ctx.closePath();
    ctx.stroke();
  }
}

// ---------------------------------------------------------------- schedule

function cell(row, text, span) {
  const td = document.createElement('td');
  td.textContent = text;
  if (span) td.colSpan = span;
  row.append(td);
  return td;
}

function drawTable() {
  if (!data) return;
  const tbody = document.querySelector('#rows');
  tbody.replaceChildren();
  for (const r of data.rows) {
    const tr = document.createElement('tr');
    for (const value of [r.mark, r.bar_type_name, r.diameter_mm.toFixed(0),
      r.cutting_length_m.toFixed(3), r.quantity, r.total_length_m.toFixed(3),
      r.total_weight_kg.toFixed(2)]) {
      cell(tr, String(value));
    }
    tbody.append(tr);
  }

  const tfoot = document.querySelector('#totals');
  tfoot.replaceChildren();
  const totals = document.createElement('tr');
  cell(totals, `${data.slab.area_m2.toFixed(2)} m² slab`, 5);
  cell(totals, data.grand_total_length_m.toFixed(3));
  cell(totals, data.grand_total_weight_kg.toFixed(2));
  const ratio = document.createElement('tr');
  cell(ratio, `Reinforcement ratio ${data.reinforcement_ratio_kg_m2.toFixed(2)} kg/m²`, 7);
  tfoot.append(totals, ratio);
}

// ---------------------------------------------------------------- 3D (WebGPU)

async function init3D() {
  // WebGPU first; without navigator.gpu (or a device) fall back to WebGL2,
  // and if even that fails keep the 2D plan and the schedule usable.
  try {
    renderer = new THREE.WebGPURenderer({
      canvas: sceneCanvas,
      antialias: true,
      forceWebGL: !navigator.gpu,
    });
    await renderer.init();
  } catch (err) {
    console.warn('3D renderer unavailable:', err);
    renderer = null;
    backendBadge.textContent = 'no 3D (GPU unavailable)';
    backendBadge.classList.add('webgl');
    return;
  }
  const isWebGPU = renderer.backend?.isWebGPUBackend === true;
  backendBadge.textContent = isWebGPU ? 'WebGPU' : 'WebGL2 fallback';
  backendBadge.classList.toggle('webgl', !isWebGPU);

  scene = new THREE.Scene();
  scene.background = new THREE.Color(0x000000);
  camera = new THREE.PerspectiveCamera(45, 1, 0.05, 500);
  barGroup = new THREE.Group();
  scene.add(barGroup);

  // orbit by dragging, wheel to zoom — a dozen lines beats a controls add-on
  let down = null;
  sceneCanvas.addEventListener('pointerdown', (e) => { down = [e.clientX, e.clientY]; });
  window.addEventListener('pointerup', () => { down = null; });
  window.addEventListener('pointermove', (e) => {
    if (!down) return;
    orbit.theta -= (e.clientX - down[0]) * 0.01;
    orbit.phi = Math.max(0.05, Math.min(1.55, orbit.phi - (e.clientY - down[1]) * 0.01));
    down = [e.clientX, e.clientY];
    placeCamera();
  });
  sceneCanvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    orbit.dist = Math.max(1.5, orbit.dist * (1 + Math.sign(e.deltaY) * 0.12));
    placeCamera();
  }, { passive: false });

  renderer.setAnimationLoop(() => renderer.render(scene, camera));
  resize3D();
  window.addEventListener('resize', () => { drawPlan(); resize3D(); });
}

const orbit = { theta: -0.9, phi: 0.75, dist: 10, target: new THREE.Vector3() };

function resize3D() {
  if (!renderer) return;
  const w = sceneCanvas.clientWidth;
  const h = sceneCanvas.clientHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / (h || 1);
  camera.updateProjectionMatrix();
}

function placeCamera() {
  const { theta, phi, dist, target } = orbit;
  camera.position.set(
    target.x + dist * Math.sin(phi) * Math.cos(theta),
    target.y + dist * Math.cos(phi),
    target.z + dist * Math.sin(phi) * Math.sin(theta),
  );
  camera.up.set(0, 1, 0);
  camera.lookAt(target);
}

function build3D() {
  if (!renderer || !data) return;
  // wake the initialised renderer once it is ready
  if (!scene) { setTimeout(build3D, 50); return; }

  while (barGroup.children.length) {
    const child = barGroup.children.pop();
    child.geometry?.dispose();
    child.material?.dispose();
  }

  // scene units: metres, plan XY -> X/Z with slab bottom at y = 0
  const toVec = (p) => new THREE.Vector3(p[0], p[2], -p[1]);
  const addLines = (segments, colour, width) => {
    if (!segments.length) return;
    const geo = new THREE.BufferGeometry().setFromPoints(segments);
    const mat = new THREE.LineBasicMaterial({ color: colour, linewidth: width });
    barGroup.add(new THREE.LineSegments(geo, mat));
  };

  // green CAD edges: base ring, top-face ring, and the slope hips
  const base = data.slab.points;
  const top = data.slab.top_points;
  const t = data.slab.thickness_m;
  const edges = [];
  const pushRing = (points, y) => {
    points.forEach((p, i) => {
      const q = points[(i + 1) % points.length];
      edges.push(new THREE.Vector3(p[0], y, -p[1]), new THREE.Vector3(q[0], y, -q[1]));
    });
  };
  pushRing(base, 0);
  pushRing(top, t);
  if (data.slab.slope_run_m) {
    base.forEach((p, i) => {
      const q = top[i] ?? top[0];
      edges.push(new THREE.Vector3(p[0], 0, -p[1]), new THREE.Vector3(q[0], t, -q[1]));
    });
    if (data.slab.slope_start_m) {
      const startM = data.slab.slope_start_m;
      base.forEach((p, i) => {
        const q = base[(i + 1) % base.length];
        edges.push(new THREE.Vector3(p[0], startM, -p[1]), new THREE.Vector3(q[0], startM, -q[1]));
      });
    }
  }
  addLines(edges, EDGE_COLOUR, 2);

  // bars, one LineSegments per mesh colour
  const byColour = new Map();
  for (const inst of data.instances) {
    const list = byColour.get(inst.colour) || [];
    const line = inst.polyline_m;
    for (let i = 1; i < line.length; i++) {
      list.push(toVec(line[i - 1]), toVec(line[i]));
    }
    byColour.set(inst.colour, list);
  }
  for (const [colour, segments] of byColour) addLines(segments, new THREE.Color(colour), 1.5);

  // frame the slab
  const xs = base.map((p) => p[0]);
  const ys = base.map((p) => p[1]);
  orbit.target.set((Math.min(...xs) + Math.max(...xs)) / 2, t / 2,
                   -(Math.min(...ys) + Math.max(...ys)) / 2);
  const span = Math.hypot(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
  orbit.dist = span * 1.5;
  placeCamera();
  renderer.render(scene, camera);
}

// ---------------------------------------------------------------- wiring

document.getElementById('reset').onclick = () => loadDefault();
document.getElementById('load').onclick = () => document.getElementById('file').click();
document.getElementById('file').onchange = async (e) => {
  const file = e.target.files?.[0];
  if (file) loadProject(await file.text());
};

// the take-off must load even when no 3D backend works
init3D().then(loadDefault).catch((e) => showError(String(e)));
