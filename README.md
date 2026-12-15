# DDD community data — starter proposal

A common HDF5 format for discrete dislocation dynamics, with a small reference reader,
a validator and a restart-provenance check. The intended community resource accepts
uploads only when **every stored snapshot can be continued in the exact simulation code
that produced it**.

This is a discussion seed, not an adopted community standard. Format version: `0.2.0`,
the packed-simulation layout of DislocationDynamicsJonBlack (DDJB) `ddtools`, recorded in
each file as `about/format_version`. Expect changes before a stable release.

## Included

- `examples/sparse_uniaxial.h5` (2 MB): an OpenDiS/ExaDiS run of uniaxial tension
  (strain direction [1 2 3], strain rate 100/s, up to 0.01% strain) of sparse dislocation loops in FCC Cu,
  started from step 1000 of a relaxation sim (`jobs/parent`; that file isn't included).
  It holds 101 complete network snapshots (steps 0 to 1000, every 10 steps), the stress–strain–density table,
  the timer, the embedded inputs, driver and job log, and the code commits, build and machine
  of the run. It is stored exactly as DDJB packed it.
- `ddd_h5.py`: NumPy/h5py reader and validator.
- [Format](docs/FORMAT.md), [restart provenance](docs/RESTART.md),
  [possible future additions](docs/FUTURE.md) and [contribution procedure](CONTRIBUTING.md).

## Try it

Python 3.10 or later:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python ddd_h5.py inspect examples/sparse_uniaxial.h5
python ddd_h5.py validate examples/sparse_uniaxial.h5
python -m unittest discover -s tests -v
```

Read one frame without loading the whole trajectory:

```python
from ddd_h5 import Run

with Run("examples/sparse_uniaxial.h5") as run:
    print(run.steps)                    # from snapshots/index, in step order
    frame = run.snapshot(500)
    positions = frame["nodes"]["position"]          # units: run.units("snapshots")
    endpoints = frame["segments"][["node1_id", "node2_id"]]
    burgers = frame["segments"]["burgers_vector"]
    time = frame["header"]["tottime"]
    table = run.readouts()["raw_table"]  # resumed jobs' repeated rows dropped
    prms = run.prms(0)                   # job 0's parameters
    commits = run.provenance(0)          # repos, commits, dirty flags, diffs
    about = run.about()                  # title, summary, contributors, notes
```

The reader keeps source values and units and doesn't convert units. Endpoint
values are node IDs, not row indices. It never executes embedded scripts.
Files in older layouts (no `/about`) raise `OldFormatError`. Upgrade them with DDJB
`tools/scripts/h5/maint/upgrade_h5.py`.

## Restart provenance

```sh
python ddd_h5.py validate --require-restart examples/sparse_uniaxial.h5
```

This adds a check that every job records its inputs, driver, full code commits (with a
diff for any modified working tree, including submodules), and its build and host
environment. The example passes. Passing doesn't mean a snapshot has been continued:
format 0.2.0 has no place yet for native checkpoints or continuation reports. See
[RESTART.md](docs/RESTART.md) for what is and isn't checked.

The validator never executes the simulation or certifies physical correctness.

## Repository and dataset roles

Use GitHub for the evolving specification, reader, validators, converter adapters,
issues and this small fixture. Store production trajectories on Hugging Face.
Pin each dataset release to a format version and reader/converter commit. Archive
release versions of code and documentation with Zenodo when ready to publish.

## Rights and publication

Code and data licenses have not been chosen yet. The example's `/about` has no
`license`, and this draft assigns no blanket license to the data or embedded scripts.
Choose code and data licenses separately before a public community release. The example
keeps the original job log, machine names and paths for provenance.
