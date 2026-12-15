# Restart provenance

The project's goal is that every stored snapshot can be continued in the exact code that
produced it. Format 0.2.0 records the code, build and environment each job ran with,
and a content hash of every frame. It doesn't yet record native checkpoints or evidence
that a continuation was run. The current gate therefore checks what the file *can*
show, which is restart provenance.

## The `--require-restart` gate

`python ddd_h5.py validate --require-restart FILE` adds these checks for **every**
`jobs/job_<N>`. Each failure is reported in `restart_gaps`, and the file is then invalid.

1. **Inputs**: `inputs/prms/` and a driver script (`*_py`) are embedded.
2. **Source code**: `provenance/` has at least one repository. Each repository and
   each of its submodules (recursively) has:
   - a full commit identifier (40 or 64 hex digits; a short hash isn't enough);
   - a boolean `dirty` flag;
   - a `diff` dataset with `git diff HEAD` when `dirty` is true, so that a modified
     working tree can be rebuilt;
   - no `error` attr (the record failed).
3. **Environment**: `environment/host` and `environment/build` exist and contain more than
   an `error` attr. `build` holds the compilers, build type, Kokkos/backend options and
   the Python extension used. `host` holds the machine, CPU and GPUs.

`runtime/` (threads, modules) and `slurm/` are read and shown but not gated.

## What passing does and doesn't show

Passing shows that the file names the code version, local modifications, build options,
hardware and inputs of every job, and that each snapshot's content matches its
`snapshot_id`. It does **not** show that any snapshot has been continued, that a
continuation reproduces the original trajectory, or that the physics is right.

These are not recorded in format 0.2.0 and are not gated:

- **Native checkpoints.** The frames hold the ExaDiS restart header, integrator block and
  network. DDJB `tools/scripts/h5/h5_to_restart.py` rebuilds a `.exadis` restart file from
  them, and that file hashes to the stored `snapshot_id`. The original checkpoint bytes are not
  stored separately.
- **Continuation verification**: a record that a frame was loaded and advanced, with its
  environment, tolerances and result.
- **Untracked files**: `provenance/<repo>@untracked` lists them, but their contents are not
  stored.
- **Descriptive metadata**: `/about` title, license and contributors are checked for form,
  but are not required.

[FUTURE.md](FUTURE.md) lists candidate profiles that would gate these.

## Reading and reproducing a snapshot

- `Run.snapshot(step)` returns the header, integrator, nodes and segments.
- `Run.prms(job)`, `Run.input_text(job, name)`, `Run.provenance(job)` and
  `Run.environment(job)` give each job's inputs and how it ran.
- To continue a frame in ExaDiS, extract it with DDJB `h5_to_restart.py` and run the
  embedded driver with `initial_condition.method = "from_restart"`. Neither this
  repository nor its validator executes anything.

Chaotic dynamics, parallel reductions and stochastic events mean a continuation may not
match the original bit for bit. Any future verification record must say whether
agreement is bitwise, within a tolerance, or statistical.
