// Runs the Python core inside Pyodide: the page posts {id, command, args} and
// gets {id, result} or {id, error} back. No calculation lives in JavaScript.
const PYODIDE_VERSION = '0.28.2';
const CDN = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;

// Prefer the copy `vendor.py` put in web/vendor (fast, works offline); fall
// back to the CDN when it is absent.
async function resolveRuntime() {
  try {
    const head = await fetch('/vendor/pyodide-lock.json', { method: 'HEAD' });
    if (head.ok) return { indexURL: '/vendor/', local: true };
  } catch { /* no local copy */ }
  return { indexURL: CDN, local: false };
}


const CORE = ['model.py', 'units.py', 'shapes.py', 'calc.py', 'project_io.py',
  'export.py', 'ifc_lite.py', 'cli.py', 'web_api.py'];

let ready = null;

const stage = (text) => self.postMessage({ id: 'stage', result: text });

let runtime = null;

async function boot() {
  // Firefox drops messages posted before a module worker's first await
  // returns, so every await lives here and self.onmessage is assigned
  // synchronously below.
  runtime = await resolveRuntime();
  const { loadPyodide } = await import(
    new URL('pyodide.mjs', new URL(runtime.indexURL, self.location.href)).href);
  stage(runtime.local ? 'starting python (local runtime)' : 'downloading pyodide (~9 MB, first run only)');
  // Pyodide's own messages ("Loading numpy, shapely") become status updates,
  // so a slow first load shows progress instead of looking stuck.
  const pyodide = await loadPyodide({
    indexURL: runtime.indexURL,
    stdout: (line) => stage(line),
    stderr: (line) => stage(line),
  });
  stage(runtime.local ? 'loading shapely (local)' : 'downloading shapely + numpy (~4 MB, first run only)');
  await pyodide.loadPackage(['shapely'], {
    messageCallback: (msg) => stage(msg),
    errorCallback: (err) => stage(`package error: ${err}`),
  });
  stage('loading core modules');
  for (const module of CORE) {
    const text = await (await fetch(`/core/${module}`)).text();
    pyodide.FS.writeFile(`/home/pyodide/${module}`, text);
  }
  pyodide.runPython(`
import sys
sys.path.insert(0, "/home/pyodide")
import web_api
`);
  stage('ready');
  // openpyxl is pure Python: only install it when a workbook is asked for,
  // from the vendored wheel when available (else PyPI through micropip).
  const ensureXlsx = async () => {
    try {
      pyodide.runPython('import openpyxl');
    } catch {
      await pyodide.loadPackage('micropip');
      const wheel = runtime.local ? '/vendor/openpyxl-3.1.5-py2.py3-none-any.whl' : null;
      if (wheel) {
        pyodide.FS.writeFile('/tmp/openpyxl.whl', await (await fetch(wheel)).arrayBuffer());
      }
      await pyodide.runPythonAsync(`
import micropip
await micropip.install(${JSON.stringify(wheel ? 'file:///tmp/openpyxl.whl' : 'openpyxl')})
`);
    }
  };
  return { pyodide, ensureXlsx };
}

function call({ pyodide, ensureXlsx }, command, args) {
  return (async () => {
    if (command === 'xlsx') await ensureXlsx();
    const api = pyodide.globals.get('web_api');
    const fn = api.handle_json;
    return JSON.parse(fn(command, JSON.stringify(args || {})));
  })();
}

self.onmessage = async (event) => {
  const { id, command, args } = event.data;
  try {
    ready = ready || boot();
    const core = await ready;
    let result = await call(core, command, args || {});
    if (command === 'xlsx') {
      // Python returns a list of ints; hand back a transferable byte array
      result = new Uint8Array(result).buffer;
    }
    self.postMessage({ id, result }, command === 'xlsx' ? [result] : []);
  } catch (error) {
    self.postMessage({ id, error: String(error?.message || error) });
  }
};

self.postMessage({ id: 'boot', result: 'loading' });
