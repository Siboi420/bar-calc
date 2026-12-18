// 3D viewport: green CAD edges + one tube of lines per mesh, WebGPU first.
// Scene units are metres; plan XY becomes X/Z with the slab bottom at y = 0.
import * as THREE from 'three';

const EDGE_COLOUR = 0x00ff3c;

export class Scene3D {
  constructor(canvas, badge) {
    this.canvas = canvas;
    this.badge = badge;
    this.renderer = null;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(45, 1, 0.05, 2000);
    this.group = new THREE.Group();
    this.scene.add(this.group);
    // iso by default, like the desktop viewport's first build
    this.orbit = { theta: Math.PI / 4, phi: Math.acos(1 / Math.sqrt(3)),
      dist: 10, target: new THREE.Vector3() };
    this.meshVisible = new Set();
    this.cut = { axis: 0, fraction: 1 };
  }

  async init() {
    try {
      this.renderer = new THREE.WebGPURenderer({
        canvas: this.canvas, antialias: true, forceWebGL: !navigator.gpu,
      });
      await this.renderer.init();
      const webgpu = this.renderer.backend?.isWebGPUBackend === true;
      this.badge.textContent = webgpu ? 'WebGPU' : 'WebGL2 fallback';
      this.badge.classList.toggle('webgl', !webgpu);
    } catch (error) {
      this.renderer = null;
      this.badge.textContent = 'no 3D (GPU unavailable)';
      this.badge.classList.add('webgl');
      console.warn('3D renderer unavailable:', error);
      return false;
    }
    this.scene.background = new THREE.Color(0x000000);
    this._bindInput();
    this.renderer.setAnimationLoop(() => this.renderer.render(this.scene, this.camera));
    this.resize();
    return true;
  }

  resize() {
    if (!this.renderer) return;
    const w = this.canvas.clientWidth || 1;
    const h = this.canvas.clientHeight || 1;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  // VTK's trackball mapping, as the desktop viewport behaves: left drag
  // rotates, middle drag (or shift + left) pans, right drag (or the wheel)
  // dollies, and the right button never opens a menu.
  _bindInput() {
    let drag = null;
    const begin = (e) => {
      const mode = e.button === 1 || (e.button === 0 && e.shiftKey) ? 'pan'
        : e.button === 2 ? 'zoom' : 'rotate';
      drag = { x: e.clientX, y: e.clientY, mode };
      this.canvas.setPointerCapture?.(e.pointerId);
      e.preventDefault();
    };
    this.canvas.addEventListener('pointerdown', begin);
    this.canvas.addEventListener('contextmenu', (e) => e.preventDefault());
    window.addEventListener('pointerup', () => { drag = null; });
    window.addEventListener('pointermove', (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x;
      const dy = e.clientY - drag.y;
      drag.x = e.clientX;
      drag.y = e.clientY;
      if (drag.mode === 'rotate') this._rotate(dx, dy);
      else if (drag.mode === 'pan') this._pan(dx, dy);
      // dragging the full height doubles/halves the zoom, as VTK does
      else this._dolly((dy * Math.LN2) / (this.canvas.clientHeight || 1));
      this._placeCamera();
    });
    this.canvas.addEventListener('wheel', (e) => {
      e.preventDefault();
      this._dolly(Math.sign(e.deltaY) * 0.12);
      this._placeCamera();
    }, { passive: false });
  }

  _rotate(dx, dy) {
    const { orbit } = this;
    orbit.theta -= dx * 0.01;
    orbit.phi = Math.max(0.06, Math.min(1.55, orbit.phi - dy * 0.01));
  }

  _dolly(amount) {
    this.orbit.dist = Math.max(0.2, Math.min(5000, this.orbit.dist * Math.exp(amount)));
  }

  // Pan slides the focal point across the view plane (the camera follows it).
  _pan(dx, dy) {
    const height = this.canvas.clientHeight || 1;
    const scale = (2 * this.orbit.dist
      * Math.tan(((this.camera.fov / 2) * Math.PI) / 180)) / height;
    const right = new THREE.Vector3().setFromMatrixColumn(this.camera.matrix, 0);
    const up = new THREE.Vector3().setFromMatrixColumn(this.camera.matrix, 1);
    this.orbit.target
      .addScaledVector(right, -dx * scale)
      .addScaledVector(up, dy * scale);
  }

  _placeCamera() {
    const { theta, phi, dist, target } = this.orbit;
    this.camera.position.set(
      target.x + dist * Math.sin(phi) * Math.cos(theta),
      target.y + dist * Math.cos(phi),
      target.z + dist * Math.sin(phi) * Math.sin(theta),
    );
    this.camera.up.set(0, 1, 0);
    this.camera.lookAt(target);
  }

  // VTK's "iso" view: the camera sits along +X+Y+Z from the focal point.
  resetView() {
    this.orbit.theta = Math.PI / 4;
    this.orbit.phi = Math.acos(1 / Math.sqrt(3));
    this._frame();
    this._placeCamera();
  }

  _frame() {
    if (!this.lastSlab) return;
    const xs = this.lastSlab.points.map((p) => p[0]);
    const ys = this.lastSlab.points.map((p) => p[1]);
    const t = this.lastSlab.thickness_m;
    this.orbit.target.set((Math.min(...xs) + Math.max(...xs)) / 2, t / 2,
                          -(Math.min(...ys) + Math.max(...ys)) / 2);
    const span = Math.hypot(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
    this.orbit.dist = span * 1.6;
    this._placeCamera();
  }

  setCut(axis, fraction) {
    this.cut = { axis, fraction };
    if (this.data) this.build(this.data, this.lastMeshes);
  }

  build(data, meshes) {
    if (!this.renderer) return;
    this.data = data;
    this.lastSlab = data.slab;
    this.lastMeshes = meshes;

    while (this.group.children.length) {
      const child = this.group.children.pop();
      child.geometry?.dispose();
      child.material?.dispose();
    }

    const lines = (segments, colour, width) => {
      if (!segments.length) return;
      const geometry = new THREE.BufferGeometry().setFromPoints(segments);
      this.group.add(new THREE.LineSegments(geometry,
        new THREE.LineBasicMaterial({ color: colour, linewidth: width })));
    };

    const base = data.slab.points;
    const top = data.slab.top_points;
    const t = data.slab.thickness_m;
    const startM = data.slab.slope_start_m;
    const edges = [];
    const v = (p, y) => new THREE.Vector3(p[0], y, -p[1]);
    const addRing = (points, y) => {
      points.forEach((p, i) => {
        const q = points[(i + 1) % points.length];
        edges.push(v(p, y), v(q, y));
      });
    };
    // One ring per band boundary: bottom, the straight band's top (partial
    // slope), and the top face. Consecutive rings are joined at matching
    // vertices — those are the vertical corner edges of a flat slab and the
    // hips of a sloped one, so every outline vertex gets its edge.
    const rings = [{ points: base, y: 0 }];
    if (startM) rings.push({ points: base, y: startM });
    rings.push({ points: top, y: t });
    for (const ring of rings) addRing(ring.points, ring.y);
    for (let i = 1; i < rings.length; i++) {
      const lower = rings[i - 1];
      const upper = rings[i];
      lower.points.forEach((p, index) => {
        const q = upper.points[index] ?? upper.points[0];
        edges.push(v(p, lower.y), v(q, upper.y));
      });
    }
    lines(edges, EDGE_COLOUR, 2);

    const byColour = new Map();
    for (const inst of data.instances) {
      if (!this.meshVisible.has(inst.mesh_index)) continue;
      const list = byColour.get(inst.colour) || [];
      const polyline = this._cutPolyline(inst.polyline_m);
      for (let i = 1; i < polyline.length; i++) {
        const a = polyline[i - 1];
        const b = polyline[i];
        list.push(new THREE.Vector3(a[0], a[2], -a[1]), new THREE.Vector3(b[0], b[2], -b[1]));
      }
      byColour.set(inst.colour, list);
    }
    for (const [colour, segments] of byColour) lines(segments, new THREE.Color(colour), 1.5);

    if (!this.framed) {
      this._frame();
      this.framed = true;
    }
    this.renderer.render(this.scene, this.camera);
  }

  // The desktop cut plane clips the bars at a world position on one axis.
  _cutPolyline(polyline) {
    const { axis, fraction } = this.cut;
    if (!axis || !this.lastSlab) return polyline;
    const points = this.lastSlab.points;
    const index = axis === 1 ? 0 : 1;
    const values = points.map((p) => p[index]);
    const limit = Math.min(...values) + fraction * (Math.max(...values) - Math.min(...values));
    const out = [];
    for (const point of polyline) {
      if (point[index] > limit) break;
      out.push(point);
    }
    return out;
  }

  setMeshVisibility(index, visible) {
    if (visible) this.meshVisible.add(index);
    else this.meshVisible.delete(index);
    if (this.data) this.build(this.data, this.lastMeshes);
  }

  showAllMeshes(count) {
    this.meshVisible = new Set(Array.from({ length: count }, (_, i) => i));
  }
}

