"""get_pipe_profile(): head at every grid point inside a pipe, for live web callers."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

import rthym_moc as m

WASM_JS = Path(__file__).resolve().parents[3] / "build" / "wasm" / "rthym_moc.js"
DT = 0.01
STEPS = 60  # 0.6 s at 4,000 ft/s: the wave front is about 1,400 ft inside P1

NODE_PROGRAM = """
const create = require(WASM_JS);
create().then((M) => {
  const make = (withProfile) => {
    const s = new M.MOCSolver();
    const add = (T, fn, f) => { const o = new M[T](); Object.assign(o, f); s[fn](o); };
    add('NodeInput', 'add_node', { id: 'R1', type: 'PressureBoundary', head: 300 });
    add('NodeInput', 'add_node', { id: 'MID', type: 'Junction', head: 299 });
    add('NodeInput', 'add_node', { id: 'DE', type: 'Junction', head: 298 });
    add('PipeInput', 'add_pipe', { id: 'P1', from_node: 'R1', to_node: 'MID', length: 3000, diameter: 12, roughness: 130, flow_gpm: 500 });
    add('PipeInput', 'add_pipe', { id: 'P2', from_node: 'MID', to_node: 'DE', length: 1000, diameter: 12, roughness: 130, flow_gpm: 500 });
    s.set_dt(DT); s.initGrid();
    for (let i = 0; i < STEPS; i++) { s.stepMOC(); if (withProfile) s.get_pipe_profile(['P1', 'P2'], true); }
    return s;
  };
  const s = make(true), plain = make(false);
  const heads = (x) => { const r = x.get_step_results().nodes; return Object.keys(r).sort().map((k) => r[k].upstreamHead); };
  const both = s.get_pipe_profile(['P2', 'nowhere', 'P1'], true);
  console.log(JSON.stringify({
    kind: both.constructor.name,
    both: Array.from(both),
    live: Array.from(s.get_pipe_profile(['P1'], false)),
    none: Array.from(s.get_pipe_profile([], true)),
    segments: Object.fromEntries(s.get_pipe_grid().map((g) => [g.id, g.segments])),
    same: JSON.stringify(heads(s)) === JSON.stringify(heads(plain)),
  }));
}).catch((e) => { console.error(e); process.exit(1); });
"""


def _python_run() -> dict:
    solver = m.MOCSolver()
    for nid, kind, head in (("R1", "PressureBoundary", 300.0), ("MID", "Junction", 299.0), ("DE", "Junction", 298.0)):
        node = m.NodeInput()
        node.id, node.type, node.head = nid, kind, head
        solver.add_node(node)
    for pid, a, b, length in (("P1", "R1", "MID", 3000.0), ("P2", "MID", "DE", 1000.0)):
        pipe = m.PipeInput()
        pipe.id, pipe.from_node, pipe.to_node = pid, a, b
        pipe.length, pipe.diameter, pipe.roughness, pipe.flow_gpm = length, 12.0, 130.0, 500.0
        solver.add_pipe(pipe)
    return solver.run(STEPS * DT, DT)


@pytest.mark.wasm_runtime
def test_pipe_profile_equals_the_engine_grid_and_changes_nothing() -> None:
    if shutil.which("node") is None or not WASM_JS.exists():
        pytest.fail("needs node and the WASM artifacts: run bash build_wasm.sh first")
    program = NODE_PROGRAM.replace("WASM_JS", json.dumps(str(WASM_JS))).replace("STEPS", str(STEPS)).replace("DT", str(DT))
    done = subprocess.run(["node", "-e", program], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr[-800:]
    out = json.loads(done.stdout)
    assert out["kind"] == "Float32Array"
    assert out["none"] == []

    # Packed as [points, live..., highest..., lowest...] per pipe, in the order asked; 0 points for an unknown pipe.
    flat, at, got = out["both"], 0, {}
    for pid in ("P2", "nowhere", "P1"):
        n = int(flat[at])
        got[pid] = np.array(flat[at + 1 : at + 1 + 3 * n]).reshape(3, n) if n else None
        at += 1 + 3 * n
    assert at == len(flat)
    assert got["nowhere"] is None

    ref = _python_run()
    for pid in ("P1", "P2"):
        live, high, low = got[pid]
        assert len(live) == out["segments"][pid] + 1 > 2
        np.testing.assert_allclose(high, ref["pipe_max_head_ft"][pid], rtol=1e-6)
        np.testing.assert_allclose(low, ref["pipe_min_head_ft"][pid], rtol=1e-6)
        assert np.all(low <= live) and np.all(live <= high)
    assert np.ptp(got["P1"][0]) > 100.0, "the steep front is inside P1"
    assert got["P1"][0][-1] == pytest.approx(got["P2"][0][0]), "both pipes share the head at their joint"
    assert out["live"] == [len(got["P1"][0]), *got["P1"][0]]
    assert out["same"], "reading the profile must not change a result"
