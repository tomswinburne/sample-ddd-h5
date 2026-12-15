"""DDD HDF5 reader and validator for community format 0.2.0.

Format 0.2.0 is the packed-simulation layout of DislocationDynamicsJonBlack
(DDJB) ddtools, about/format_version "0.2.0"; see docs/FORMAT.md.

Reads data only. Embedded scripts and logs are never executed.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

import h5py
import numpy as np

FORMAT_VERSION = "0.2.0"
FILE_TYPE = "OpenDiS simulation"
TOP_GROUPS = ("about", "jobs", "global_outputs", "snapshots")
UPGRADE_HINT = "upgrade it with DDJB tools/scripts/h5/maint/upgrade_h5.py"

# snapshot_id: port of DDJB tools/ddtools/h5/format.py snapshot_hash
SNAPSHOT_HASH_VERSION = b"ddtools-snapshot-v1"
SNAPSHOT_PACK_ATTRS = {"_source_path", "source_path", "file_number", "snapshot_id"}
OLD_INTEGRATOR_KEY = re.compile(r"nextdt(sub(\d+))?$")
NODE_FIELDS = ("node_id", "position", "constraints")
SEGMENT_FIELDS = ("node1_id", "node2_id", "burgers_vector", "slip_plane_normal")
# Snapshot quantities that must have a unit in snapshots/units
SNAPSHOT_UNIT_KEYS = ("position", "burgers_vector", "H", "origin", "tottime")

HASH64 = re.compile(r"[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}")
ORCID = re.compile(r"https://orcid\.org/(\d{4})-(\d{4})-(\d{4})-(\d{3}[\dX])")
JOB = re.compile(r"job_(\d+)")
RESTART_METHOD = "from_restart"


class OldFormatError(ValueError):
    """A file in a layout older than format 0.2.0 (no /about group)."""


def _plain(value):
    """HDF5 attr/dataset values as JSON-ready Python values."""
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, np.ndarray):
        return _plain(value.tolist())
    if isinstance(value, np.generic):
        return _plain(value.item())
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _attrs(obj, skip=()):
    return {k: _plain(v) for k, v in obj.attrs.items() if k not in skip}


def _tree(group, skip=()):
    """A group's attrs, with subgroups nested as dicts (datasets left out)."""
    out = _attrs(group, skip)
    for name, child in group.items():
        if isinstance(child, h5py.Group):
            out[name] = _tree(child, skip)
    return out


def _records(ds):
    """A compound dataset of strings as a list of dicts."""
    rows = ds[()]
    return [{name: _plain(row[name]) for name in rows.dtype.names} for row in rows]


def _text(ds):
    return ds.asstr()[()]


# --- snapshot_id ----------------------------------------------------------

def _hash_value(h, name, val):
    """Feed one named value to h, canonicalized by kind (port of DDJB)."""
    if isinstance(val, bytes):
        val = val.decode()
    if isinstance(val, str):
        tag, data, shape = b"s", val.encode(), ()
    else:
        arr = np.asarray(val)
        kinds = {"b": (b"b", "u1"), "i": (b"i", "<i8"), "u": (b"i", "<i8"),
                 "f": (b"f", "<f8")}
        if arr.dtype.kind not in kinds:
            raise TypeError(f"Can't hash {name} (dtype {arr.dtype})")
        tag, dtype = kinds[arr.dtype.kind]
        data = np.ascontiguousarray(arr, dtype=dtype).tobytes()
        shape = arr.shape
    h.update(name.encode() + b"\0" + tag + b"\0")
    h.update(np.asarray(shape, dtype="<i8").tobytes())
    h.update(np.int64(len(data)).astype("<i8").tobytes())
    h.update(data)


def snapshot_integrator(group):
    """The integrator block of a step group as an ordered dict, or None."""
    if "integrator" in group:
        return dict(group["integrator"].attrs)
    if "integrator" in group.attrs:  # flat attrs of files packed before the subgroup
        keys = [k for k in group.attrs if OLD_INTEGRATOR_KEY.match(k)]
        keys.sort(key=lambda k: int(OLD_INTEGRATOR_KEY.match(k)[2] or -1))
        return {"name": group.attrs["integrator"], **{k: group.attrs[k] for k in keys}}
    return None


def snapshot_id(group):
    """Recompute the snapshot_id of a snapshots/step_<N> group.

    sha256 over "ddtools-snapshot-v1", then the restart header attrs in sorted
    order (pack bookkeeping attrs excluded), then the integrator block in its
    stored order, then every node and segment field.
    """
    h = hashlib.sha256(SNAPSHOT_HASH_VERSION)
    for key in sorted(group.attrs):
        if key in SNAPSHOT_PACK_ATTRS or key == "integrator" or OLD_INTEGRATOR_KEY.match(key):
            continue
        _hash_value(h, f"header/{key}", group.attrs[key])
    integrator = snapshot_integrator(group)
    if integrator is not None:
        for key, val in integrator.items():
            _hash_value(h, f"integrator/{key}", val)
    for name, fields in (("nodes", NODE_FIELDS), ("segments", SEGMENT_FIELDS)):
        arr = group[name][()]
        for field in fields:
            _hash_value(h, f"{name}/{field}", arr[field])
    return h.hexdigest()


# --- global output history ------------------------------------------------

def _job_starts(run, table, steps):
    """Rows of a global_outputs table where each job after the first starts.

    From the jobs' <table>_row attrs; if any is missing or -1, every row where
    Step doesn't increase instead. Returns (starts, from_attrs).
    """
    attr = f"{table}_row"
    starts = [int(a.get(attr, -1)) for a in list(run.jobs().values())[1:]]
    if run.jobs() and all(0 < r < len(steps) for r in starts):
        return starts, True
    return [i for i in range(1, len(steps)) if steps[i] <= steps[i - 1]], False


def _history_rows(steps, starts):
    """Indices of the rows not rewritten by a later job's resumption."""
    keep = np.ones(len(steps), dtype=bool)
    for r in starts:
        keep[:r] &= steps[:r] < steps[r]
    return np.flatnonzero(keep)


class Run:
    """Context-managed reader for one format 0.2.0 simulation file.

    Snapshots are loaded one at a time. Raises OldFormatError on older layouts.
    """

    def __init__(self, path):
        self.file = h5py.File(path, "r")
        if "about" not in self.file:
            self.file.close()
            raise OldFormatError(f"{path}: no /about group, so an older layout than "
                                 f"format {FORMAT_VERSION}; {UPGRADE_HINT}")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.file.close()

    # identity and descriptive metadata
    @property
    def sim_name(self):
        return _plain(self.file.attrs.get("sim_name"))

    @property
    def sim_id(self):
        return _plain(self.file.attrs.get("sim_id"))

    @property
    def format_version(self):
        return _plain(self.file["about"].attrs.get("format_version"))

    def about(self):
        """/about attrs, plus contributors and notes as lists of dicts."""
        grp = self.file["about"]
        out = _attrs(grp)
        for name in ("contributors", "notes"):
            out[name] = _records(grp[name]) if name in grp else []
        return out

    @property
    def parent(self):
        """jobs/parent attrs (the snapshot this sim started from), or None."""
        grp = self.file.get("jobs/parent")
        return None if grp is None else _attrs(grp)

    # jobs
    def jobs(self):
        """{job number: attrs} for every jobs/job_<N>, in order."""
        found = {}
        for name, grp in self.file.get("jobs", {}).items():
            m = JOB.fullmatch(name)
            if m and isinstance(grp, h5py.Group):
                found[int(m[1])] = _attrs(grp)
        return dict(sorted(found.items()))

    def _job(self, job):
        return self.file[f"jobs/job_{int(job)}"]

    def prms(self, job=0):
        """The job's parameters as a nested dict."""
        return _tree(self._job(job)["inputs/prms"], skip=("_source_path",))

    def inputs(self, job=0):
        """Names of the job's embedded input files (prms excluded)."""
        return [k for k, v in self._job(job)["inputs"].items() if isinstance(v, h5py.Dataset)]

    def input_text(self, job, name):
        """An embedded input of a job as text; never executed."""
        if "/" in name:
            raise ValueError("Use a dataset name directly under the job's inputs/")
        return _text(self._job(job)[f"inputs/{name}"])

    def provenance(self, job=0):
        """{repo: attrs (+ "diff" text, + "submodules": {path: ...})}."""
        out = {}
        grp = self._job(job).get("provenance")
        for repo, rgrp in (grp or {}).items():
            if isinstance(rgrp, h5py.Group):
                out[repo] = _repo(rgrp)
        return out

    def environment(self, job=0):
        """The job's environment/ (host, cpu, gpus, runtime, slurm, build)."""
        grp = self._job(job).get("environment")
        return {} if grp is None else _tree(grp)

    def units(self, group):
        """{name: unit} for "global_outputs" or "snapshots"."""
        grp = self.file.get(f"{group}/units")
        return {} if grp is None else _attrs(grp)

    # snapshots
    def _index(self):
        return self.file["snapshots/index"][()]

    @property
    def steps(self):
        """Snapshot steps, from snapshots/index."""
        return [int(s) for s in self._index()["step"]]

    def _step_group(self, step):
        for s, ref in self._index():
            if int(s) == int(step):
                return self.file[ref]
        raise KeyError(f"No snapshot at step {step}")

    def snapshot(self, step):
        """One frame: nodes, segments, restart header and integrator."""
        group = self._step_group(step)
        integrator = snapshot_integrator(group)
        return {
            "nodes": group["nodes"][...],
            "segments": group["segments"][...],
            "header": {k: _plain(v) for k, v in group.attrs.items()
                       if k != "integrator" and not OLD_INTEGRATOR_KEY.match(k)},
            "integrator": None if integrator is None else _plain(integrator),
        }

    # global outputs
    def readouts(self, history=True):
        """raw_table and the arrays aligned with it (edir, R, S, ...).

        history=True drops the rows a resumed job rewrote, so steps increase.
        """
        glo = self.file["global_outputs"]
        table = glo["raw_table"]
        out = {name: ds for name, ds in glo.items()
               if isinstance(ds, h5py.Dataset) and name != "timer"
               and ds.shape and ds.shape[0] == table.shape[0]}
        if not history:
            return {name: ds[...] for name, ds in out.items()}
        steps = table["Step"]
        rows = _history_rows(steps, _job_starts(self, "raw_table", steps)[0])
        return {name: ds[...][rows] for name, ds in out.items()}

    def timer(self):
        """The wall-clock timer table as stored (times restart in each job)."""
        ds = self.file["global_outputs"].get("timer")
        return None if ds is None else ds[...]


def _repo(grp):
    out = _attrs(grp)
    if "diff" in grp:
        out["diff"] = _text(grp["diff"])
    if "submodules" in grp:
        out["submodules"] = {k: _repo(v) for k, v in grp["submodules"].items()}
    return out


# --- validation -----------------------------------------------------------

def validate(path, require_restart=False):
    """Check structure, snapshot_ids and (optionally) restart provenance.

    Never runs a simulator. Passing the restart gate shows that the file records
    the code, build and environment each job ran with; it does not show that a
    snapshot has been continued. See docs/RESTART.md.
    """
    errors, warnings, restart_gaps = [], [], []
    result = {"file": str(path), "errors": errors, "warnings": warnings,
              "restart_gaps": restart_gaps}

    def check(condition, message):
        if not condition:
            errors.append(message)
        return condition

    try:
        run = Run(path)
    except OldFormatError as exc:
        errors.append(str(exc))
        return {**result, "valid": False, "restart_provenance_complete": False}
    with run:
        f = run.file
        about = f["about"].attrs
        check(_plain(about.get("file_type")) == FILE_TYPE,
              f"about/file_type must be {FILE_TYPE!r}")
        check(run.format_version == FORMAT_VERSION,
              f"about/format_version is {run.format_version!r}, not {FORMAT_VERSION!r}; {UPGRADE_HINT}")
        check(bool(run.sim_id), "Missing root attr sim_id")
        check(bool(run.sim_name), "Missing root attr sim_name")
        extra = sorted(set(f) - set(TOP_GROUPS))
        check(not extra, f"Unexpected top-level groups: {', '.join(extra)}")
        for name in TOP_GROUPS:
            check(name in f and isinstance(f[name], h5py.Group), f"Missing group /{name}")
        if errors:
            return {**result, "valid": False, "restart_provenance_complete": False}

        _check_about(run, check, warnings)
        steps = _check_snapshots(run, check)
        _check_readouts(run, check, warnings)
        _check_jobs(run, check, warnings)
        if require_restart:
            _audit_restart(run, restart_gaps)
        result.update(snapshot_count=len(steps), steps=steps)
    result["restart_provenance_complete"] = (not restart_gaps) if require_restart else None
    result["valid"] = not errors and (not require_restart or not restart_gaps)
    return result


def _orcid_ok(value):
    m = ORCID.fullmatch(value)
    if not m:
        return False
    digits = "".join(m.groups())
    total = 0
    for d in digits[:15]:
        total = (total + int(d)) * 2
    check = (12 - total % 11) % 11
    return digits[15] == ("X" if check == 10 else str(check))


def _check_about(run, check, warnings):
    grp = run.file["about"]
    if not _plain(grp.attrs.get("title")):
        warnings.append("about has no title")
    if "contributors" in grp:
        try:
            people = _records(grp["contributors"])
        except (TypeError, ValueError) as exc:
            check(False, f"about/contributors unreadable ({exc})")
            return
        for i, rec in enumerate(people):
            check(bool(rec.get("name")), f"about/contributors[{i}] has no name")
            orcid = rec.get("orcid") or ""
            check(not orcid or _orcid_ok(orcid),
                  f"about/contributors[{i}]: orcid {orcid!r} is not a valid https://orcid.org/ iD")


def _check_snapshots(run, check):
    f = run.file
    snap = f["snapshots"]
    groups = {}
    for name, group in snap.items():
        if name.startswith("step_") and isinstance(group, h5py.Group):
            groups[name] = group
    if not check(bool(groups), "No snapshots"):
        return []
    if not check("index" in snap, "Missing snapshots/index"):
        return []

    # index: sorted, one entry per step group, refs resolve
    index = snap["index"][()]
    idx_steps = [int(s) for s in index["step"]]
    check(idx_steps == sorted(idx_steps) and len(set(idx_steps)) == len(idx_steps),
          "snapshots/index must be sorted by step without duplicates")
    pointed = []
    for s, ref in index:
        try:
            target = f[ref]
        except (ValueError, KeyError):
            check(False, f"snapshots/index entry for step {int(s)} does not resolve")
            continue
        pointed.append(target.name)
        check(target.name in {g.name for g in groups.values()}
              and int(target.attrs.get("step", -1)) == int(s),
              f"snapshots/index entry for step {int(s)} points to {target.name}")
    check(sorted(pointed) == sorted(g.name for g in groups.values()),
          "snapshots/index must list every step group exactly once")
    latest = snap.get("latest", getlink=True)
    if check(isinstance(latest, h5py.SoftLink), "Missing snapshots/latest soft link") and idx_steps:
        check(latest.path == f"/snapshots/step_{max(idx_steps)}",
              f"snapshots/latest -> {latest.path}, not the last step")

    units = run.units("snapshots")
    missing = [k for k in SNAPSHOT_UNIT_KEYS if k not in units]
    check(not missing, f"snapshots/units missing: {', '.join(missing)}")

    steps, times = [], []
    for name, group in groups.items():
        try:
            step = int(group.attrs["step"])
            time = float(group.attrs["tottime"])
            check(name == f"step_{step}", f"{name}: name/step mismatch")
            check(step >= 0 and np.isfinite(time) and time >= 0, f"{name}: invalid step/time")
            steps.append(step)
            times.append((step, time))
            nodes, segments = group["nodes"][...], group["segments"][...]
            check(nodes.ndim == segments.ndim == 1, f"{name}: records must be one-dimensional")
            ids = nodes["node_id"]
            check(ids.dtype.kind in "iu", f"{name}: node IDs must be integers")
            check(len(np.unique(ids)) == len(ids), f"{name}: duplicate node IDs")
            check(nodes["position"].shape == (len(nodes), 3), f"{name}: invalid position shape")
            check(np.isfinite(nodes["position"]).all(), f"{name}: nonfinite positions")
            for field in ("node1_id", "node2_id"):
                check(segments[field].dtype.kind in "iu", f"{name}: {field} must be integers")
                check(np.isin(segments[field], ids).all(), f"{name}: dangling {field}")
            burgers = segments["burgers_vector"]
            check(burgers.shape == (len(segments), 3), f"{name}: invalid Burgers-vector shape")
            check(np.isfinite(burgers).all(), f"{name}: nonfinite Burgers vectors")
            normals = segments["slip_plane_normal"]
            check(normals.shape == (len(segments), 3) and np.isfinite(normals).all(),
                  f"{name}: invalid slip-plane normals")
            for key, shape in (("H", (3, 3)), ("origin", (3,)), ("pbc", (3,))):
                check(np.shape(group.attrs.get(key)) == shape, f"{name}: invalid/missing {key}")
            cell = np.asarray(group.attrs["H"], dtype=float)
            check(np.isfinite(cell).all() and abs(np.linalg.det(cell)) > 0, f"{name}: invalid cell")
            stored = _plain(group.attrs.get("snapshot_id"))
            if check(stored is not None, f"{name}: missing snapshot_id"):
                check(stored == snapshot_id(group),
                      f"{name}: snapshot_id does not match its contents")
        except (KeyError, ValueError, TypeError, IndexError) as exc:
            check(False, f"{name}: unreadable required field ({exc})")
    check(len(set(steps)) == len(steps), "Duplicate snapshot steps")
    times.sort()
    check(all(b[1] >= a[1] for a, b in zip(times, times[1:])), "Snapshot time decreases with step")
    return sorted(steps)


def _check_readouts(run, check, warnings):
    glo = run.file["global_outputs"]
    try:
        table = glo["raw_table"][...]
        check(table.ndim == 1, "raw_table must be one-dimensional")
        steps = table["Step"]
        starts, from_attrs = _job_starts(run, "raw_table", steps)
        if run.jobs() and len(run.jobs()) > 1 and not from_attrs:
            warnings.append("raw_table_row missing on a job; job boundaries inferred from Step")
        for lo, hi in zip([0] + starts, starts + [len(table)]):
            check(np.all(np.diff(steps[lo:hi]) > 0),
                  f"raw_table Step must strictly increase within each job (rows {lo}..{hi - 1})")
        hist = table[_history_rows(steps, starts)]
        check(np.isfinite(hist["Time"]).all() and np.all(np.diff(hist["Time"]) >= 0),
              "Invalid readout times")
        for name, ds in glo.items():
            if isinstance(ds, h5py.Dataset) and name != "timer":
                check(ds.shape and ds.shape[0] == len(table), f"{name}: readout length mismatch")
        units = run.units("global_outputs")
        missing = [k for k in table.dtype.names if k not in units]
        missing += [k for k, ds in glo.items()
                    if isinstance(ds, h5py.Dataset) and k not in ("raw_table", "timer") and k not in units]
        check(not missing, f"global_outputs/units missing: {', '.join(missing)}")
    except (KeyError, ValueError, TypeError) as exc:
        check(False, f"Invalid global readouts ({exc})")


def _check_jobs(run, check, warnings):
    jobs = run.jobs()
    if not jobs:
        warnings.append("No jobs/job_<N> groups")
    check(list(jobs) == list(range(len(jobs))), "Jobs must be numbered job_0, job_1, ... without gaps")
    parent = run.parent
    if parent is not None:
        missing = [k for k in ("sim_id", "sim_name", "step", "snapshot_id") if k not in parent]
        if missing:
            warnings.append(f"jobs/parent lacks {', '.join(missing)}")
        if "snapshot_id" in parent:
            check(bool(HASH64.fullmatch(str(parent["snapshot_id"]))),
                  "jobs/parent snapshot_id must be 64 hex digits")
    for n in jobs:
        grp = run._job(n)
        if "inputs/prms" not in grp:
            continue  # reported by the restart audit
        ic = run.prms(n).get("initial_condition")
        method = ic.get("method") if isinstance(ic, dict) else None
        ic_ds = grp.get("inputs/initial_configuration")
        if method == RESTART_METHOD and ic_ds is not None:
            sid = _plain(ic_ds.attrs.get("snapshot_id"))
            check(sid is not None and bool(HASH64.fullmatch(str(sid))),
                  f"job_{n}: restart initial_configuration needs a snapshot_id attr")
            check("step" in ic_ds.attrs, f"job_{n}: restart initial_configuration needs a step attr")


def _audit_restart(run, gaps):
    """Restart provenance gate: code, build and environment of every job."""
    jobs = run.jobs()
    if not jobs:
        gaps.append("No jobs/job_<N> groups")
    for n in jobs:
        job = f"job_{n}"
        grp = run._job(n)
        if "inputs/prms" not in grp:
            gaps.append(f"{job}: missing inputs/prms")
        if not any(name.endswith("_py") for name in (run.inputs(n) if "inputs" in grp else [])):
            gaps.append(f"{job}: no driver script (*_py) in inputs")
        repos = run.provenance(n)
        if not repos:
            gaps.append(f"{job}: no provenance repositories")
        for repo, rec in repos.items():
            _audit_repo(f"{job} provenance/{repo}", rec, gaps)
        env = run.environment(n)
        for section in ("host", "build"):
            sec = env.get(section)
            if not isinstance(sec, dict) or not set(sec) - {"error"}:
                gaps.append(f"{job}: environment/{section} not recorded")


def _audit_repo(label, rec, gaps):
    if "error" in rec:
        gaps.append(f"{label}: recorded with error {rec['error']!r}")
    if not COMMIT.fullmatch(str(rec.get("commit", ""))):
        gaps.append(f"{label}: needs a full commit identifier")
    if not isinstance(rec.get("dirty"), bool):
        gaps.append(f"{label}: missing dirty flag")
    elif rec["dirty"] and not rec.get("diff"):
        gaps.append(f"{label}: dirty working tree without a diff")
    for path, sub in rec.get("submodules", {}).items():
        _audit_repo(f"{label}/submodules/{path}", sub, gaps)


# --- CLI ------------------------------------------------------------------

def _summary(run):
    jobs = {}
    for n, attrs in run.jobs().items():
        jobs[f"job_{n}"] = {
            **attrs,
            "inputs": run.inputs(n),
            "commits": {repo: rec.get("commit") for repo, rec in run.provenance(n).items()},
        }
    steps = run.steps
    return {
        "sim_name": run.sim_name,
        "sim_id": run.sim_id,
        "format_version": run.format_version,
        "about": run.about(),
        "parent": run.parent,
        "jobs": jobs,
        "snapshot_count": len(steps),
        "steps": steps,
        "units": {"global_outputs": run.units("global_outputs"),
                  "snapshots": run.units("snapshots")},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect", "validate"))
    parser.add_argument("file", type=Path)
    parser.add_argument("--require-restart", action="store_true",
                        help="also require each job's provenance and environment")
    args = parser.parse_args()
    try:
        if args.command == "inspect":
            with Run(args.file) as run:
                print(json.dumps(_summary(run), indent=2))
            return 0
        report = validate(args.file, args.require_restart)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        report = {"valid": False, "errors": [str(exc)]}
    print(json.dumps(report, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
