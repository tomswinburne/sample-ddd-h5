# HDF5 format 0.2.0

Format 0.2.0 is the packed-simulation layout written by the `ddtools` package of
DislocationDynamicsJonBlack (DDJB) for OpenDiS/ExaDiS runs. The community format adopts
it unchanged. The attr-by-attr reference is the docstring of DDJB
`tools/ddtools/h5/__init__.py`, and this page summarizes it. If the two disagree, DDJB is right.

One **sim** (simulation) per file. A sim runs as one or more **jobs**: the original
submission, then each resumption. Every fact is stored in the file structure itself;
there is no manifest.

## Layout

```text
/                        @sim_name, @sim_id
  about/                 @file_type = "OpenDiS simulation"
                         @format_version = "0.2.0"
                         @created_timestamp (YYYYMMDDTHHMMSSZ)
                         ACDD text attrs, each only if not blank: title, summary, keywords,
                           license, institution, project, program, references, acknowledgement
    contributors         strings: name, role, orcid (https://orcid.org/...), email, institution
    notes                strings: utc, author, text (resizable; appended over time)
  jobs/                  in order: parent, job_0, job_1, ..., other, pack
    parent/              only for a sim started from another sim's snapshot:
                         @sim_id, @sim_name, @step, @snapshot_id of that snapshot
    job_<N>/             @utc, @start_step, @raw_table_row, @timer_row
      inputs/
        prms/            the job's JSON parameters as attrs (nested dicts are subgroups)
        initial_configuration   text of the initial condition. A restart file carries
                                @snapshot_id and @step
        <name>_py, <name>_sbat  text of the driver and job script, never executed
      provenance/<repo>/ @url, @branch, @commit, @dirty, [@untracked]; diff (text) if dirty
        submodules/<path with / as __>/   same, + @path, @matches_gitlink
      environment/       host/ (+ cpu/, gpus/<i>/), runtime/, slurm/, build/
                         a section that couldn't be recorded has only @error;
                         one read back from a log has @source = "log"
      logs/              text of the job's log(s)
    other/               logs, provenance or environment that match no job
    pack/                @utc, @host, and the packing tool's repo commit
  global_outputs/
    raw_table            one record per output step: Step, Strain, Stress, Density, Time, ...
    edir, R, S, Bp, ...  arrays aligned row for row with raw_table
    timer                wall-clock timer (Step, then seconds per part); not aligned
    units/               @<field or dataset> = unit
  snapshots/
    index                records (step int64, ref object reference), sorted by step
    units/               @<field or header key> = unit
    latest               soft link to the step_<N> with the largest N
    step_<N>/            N = the step in the restart header
                         attrs: the ExaDiS restart header (step, tottime, strain, stress,
                           H, origin, pbc, ...), @snapshot_id, @_source_path, @file_number
      integrator/        the integrator block: @name, then its keys in file order
      nodes              compound records: node_id int32, position float64[3], constraints int8
      segments           compound records: node1_id, node2_id int32,
                           burgers_vector float64[3], slip_plane_normal float64[3]
```

There are only those four top-level groups. A file without `/about` is an older layout. The reader
refuses it and points to DDJB `tools/scripts/h5/maint/upgrade_h5.py`.

## Rules for readers

- **Find snapshots through `snapshots/index`**, never by building or parsing `step_<N>` names.
- **Join tables by Step**, not by row number. Snapshots are usually less frequent than
  `raw_table` rows, and `timer` has its own rows.
- **Resumed jobs repeat rows.** `raw_table` and `timer` are full copies of what each job
  wrote, so a resumption's rows follow the earlier jobs' rows and repeat the steps after its restart.
  `job_<N>@raw_table_row` marks where job N's rows start. For the sim's history, drop the
  earlier rows with Step at or above that row's Step (`Run.readouts(history=True)`).
  Step strictly increases within each job.
- **Units.** Every `raw_table` field and aligned array has an entry in
  `global_outputs/units`. `snapshots/units` covers positions, Burgers vectors, the cell
  `H` and `origin`, times and stresses. `"1"` means dimensionless. `"burgmag"` means multiples of
  the Burgers vector magnitude, so positions and cells are in units of b.
- **Generic names.** Repo groups under `provenance/` are named after the repository and
  vary by code. Input and log dataset names are file names with every character other than a
  letter, digit or `_` replaced by `_` (`strainhard.py` → `strainhard_py`). Use the
  `Run` accessors rather than fixed paths.
- Endpoint values are node IDs, not row indices. Node counts change between frames.
  `Time`/`tottime` is physical simulation time. `Walltime` and `timer` are wall-clock time.

## snapshot_id

Each `step_<N>` has `@snapshot_id`, a SHA-256 hex digest of the frame's content.
DDJB computes it with `ddtools.h5.format.snapshot_hash` (`ddtools-snapshot-v1`):

1. Start from the bytes `ddtools-snapshot-v1`.
2. Hash every header attr in sorted key order, except the bookkeeping attrs `_source_path`,
   `source_path`, `file_number` and `snapshot_id`.
3. Hash the integrator block in its stored order. ExaDiS reads it back in sequence.
4. Hash every node field (`node_id`, `position`, `constraints`), then every segment field.

Each value is canonicalized before hashing: strings as UTF-8, bools as uint8, integers as
little-endian int64, floats as little-endian float64, each with its name, shape and length.
Re-encoding the HDF5 file therefore doesn't change the id. An ExaDiS restart file extracted
from the snapshot (DDJB `to_restart`) hashes to the same id. That lets a child sim's
`jobs/parent@snapshot_id` and a restart initial condition's `@snapshot_id` name the exact
parent frame they came from. `ddd_h5.py` recomputes every id when it validates a file.

## What `ddd_h5.py validate` checks

- `about/file_type`, `about/format_version == "0.2.0"`, the root `sim_id` and `sim_name`,
  and that the file has only the four top-level groups.
- Index sorted, one entry per step group, each ref pointing to the group with that step;
  `latest` pointing to the last step.
- For each snapshot: the group name matches its step; time is finite, non-negative and increases
  with step; node IDs are unique integers; positions, Burgers vectors and normals are finite
  with shape 3; segment endpoints exist; the cell `H` is invertible; `origin` and `pbc` are
  present; the recomputed snapshot_id matches.
- `raw_table` Step strictly increases within each job; times along the history are
  non-decreasing; aligned arrays have the table's length; units cover every field.
- Jobs are numbered without gaps. A restart initial condition has `@snapshot_id` and `@step`.
  `jobs/parent@snapshot_id` is 64 hex digits. Contributors have names and valid ORCID iDs.
- With `--require-restart`, also the restart provenance gate in [RESTART.md](RESTART.md).

It doesn't check a `jobs/parent` link against the parent's file (use DDJB
`verify_h5.py SIM.h5 -p PARENT.h5`), parse initial-condition text, or certify
physical correctness.

## Scope

This layout is the output of one code (OpenDiS/ExaDiS through DDJB). Other DDD codes need
converters into it. Expect the conventions that are ExaDiS-specific today (header keys,
`constraints` encoding, `burgmag` lengths) to need explicit definitions before a
cross-code release. See [FUTURE.md](FUTURE.md).
