# Possible future additions

Ideas considered for format 0.2.0 but left out. Several came from the 0.1.0 draft, which kept
them in a hand-written JSON manifest. Format 0.2.0 has no manifest. Anything added
later should go in the file structure, as DDJB's layout does.

## Candidate gate profiles

- **Descriptive metadata**: require `/about` `title`, `license` (a data license) and at
  least one contributor. DDJB already records these when they're given at setup.
- **Native checkpoints**: two options.
  1. Embed each native checkpoint verbatim (`snapshots/step_<N>/restart_payload`, uint8,
     with a `sha256` attr).
  2. Accept `snapshot_id` and a named, tested exporter instead. DDJB `to_restart` already
     rebuilds an ExaDiS restart file whose hash equals the stored `snapshot_id`. A profile
     could name the exporter and its version and require the round trip to be tested.
- **Continuation verification**, per frame: procedure, environment, acceptance criteria,
  result and whether agreement is bitwise, within tolerances or statistical. It could live under
  `jobs/` or `snapshots/step_<N>/` and be produced by an automated continuation job.
- **Source bundle**: an archive of the exact source tree, including untracked files that affect
  execution, so the code can be rebuilt without the original remotes.

## Conventions not yet stated in the file

From the 0.1.0 `conventions` block. These matter for cross-code use:

- coordinate frame of positions, Burgers vectors and slip-plane normals (crystal vs.
  sample frame; `crystal orientation` is in the header);
- whether the cell matrix `H` stores cell vectors as rows or columns;
- segment direction and the sign of the Burgers vector relative to `node1_id → node2_id`;
- periodic segments: how to recover a segment's physical displacement (minimum image
  or stored image shifts);
- node ID scope: unique within a frame, or persistent across frames;
- the meaning of the `constraints` codes;
- readout definitions: stress/strain measures, tensor component order, engineering
  vs. tensor shear, and reference frame.

## Physics, numerics and recipe

- Resolved physics (material constants, mobility and force laws, temperature, loading
  history) and numerics (integrator, tolerances, timestep control, collision, topology,
  remesh). Today these are partly in the embedded driver and prms, and partly code defaults.
- Build instructions and a portable restart recipe (working directory and argv per
  frame, without machine-specific paths).
- Dependency locks for the run environment beyond what `environment/build` records.

## Tooling

- A generated JSON summary (`ddd_h5.py inspect` covers part of this) for dataset cards.
- Checking a `jobs/parent` link against the parent file, as DDJB `verify_h5.py -p` does.
- Parsing restart initial conditions to recompute their `snapshot_id` (needs a port of
  DDJB's ExaDiS restart parser).
