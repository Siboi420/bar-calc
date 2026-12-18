// Runs the Python core inside Pyodide: the page posts {id, command, args} and
// gets {id, result} or {id, error} back. No calculation lives in JavaScript.
import { loadPyodide } from 'https://cdn.jsdelivr.net/pyodide/v0.28.2/full/pyodide.mjs';

const CORE = ['model.py', 'units.py', 'shapes.py', 'calc.py', 'project_io.py',
  'export.py', 'ifc_lite.py', 'cli.py', 'web_api.py'];

let ready = null;

const stage = (text) => self.postMessage({ id: 'stage', result: text });

async function boot() {
  stage('downloading pyodide (~9 MB, first run only)');
  // Pyodide's own messages ("Loading numpy, shapely") become status updates,
  // so a slow first load shows progress instead of looking stuck.
  const pyodide = await loadPyodide({
    indexURL: 'https://cdn.jsdelivr.net/pyodide/v0.28.2/full/',
    stdout: (line) => stage(line),
    stderr: (line) => stage(line),
  });
  stage('downloading shapely + numpy (~4 MB, first run only)');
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
  // openpyxl is pure Python: only fetch it when a workbook is asked for
  const ensureXlsx = async () => {
    try {
      pyodide.runPython('import openpyxl');
    } catch {
      await pyodide.loadPackage('micropip');
      await pyodide.runPythonAsync(`
import micropip
await micropip.install("openpyxl")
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
