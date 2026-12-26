# CAD repair assistant

An agent inspects a synthetic mounting plate, changes its dimensions and holes through tools,
and then submits the result to an independent geometric verifier. The designer reviews the
before-and-after drawings and approves or rejects the correction. Approved models can be exported
as OpenSCAD, DXF, or JSON.

```bash
pip install -e .
maintenance-web
```

Open http://127.0.0.1:8080/cad. The default mode uses a scripted agent, not an LLM.
To use Mistral, set `MISTRAL_API_KEY` and run:

```bash
maintenance-web --mistral-model mistral-small-latest
```

Both modes send model requests through the AI gateway. In online mode, the plate model and tool
results are sent to Mistral.

## Static browser demo

```bash
cad-repair-export --out demos/cad-repair/index.html
```

Copy the generated HTML file to any static host. It needs no server and uses relative links only.
The static version implements the same scripted correction and geometric checks in JavaScript.
It does not call an LLM.

## Verification and approval

The required plate is 120 × 80 × 8 mm with four 10 mm holes at fixed positions. The verifier
checks dimensions, hole positions and diameters, and a minimum clearance of 5 mm between holes
and from hole edges. It runs again after the agent finishes, so a model's claim of success cannot
approve an incorrect model. A missing hole is reported as insufficient evidence.

The agent edits a draft. Only a completed proposal that passes verification can be approved,
and each proposal can be resolved once. Proposals are held in memory.

This demo supports one family of rectangular extruded plates. It does not import STEP files or
use a general-purpose CAD kernel.
