import shutil
import tempfile
import unittest
from pathlib import Path

import h5py
import numpy as np

from ddd_h5 import FORMAT_VERSION, OldFormatError, Run, snapshot_id, validate

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/sparse_uniaxial.h5"
PROV = "jobs/job_0/provenance"


class ExampleTests(unittest.TestCase):
    def test_example_is_small_and_readable(self):
        self.assertLess(EXAMPLE.stat().st_size, 10_000_000)
        with Run(EXAMPLE) as run:
            self.assertEqual(run.format_version, FORMAT_VERSION)
            self.assertEqual(run.sim_name, "sparse_uniaxial")
            self.assertEqual(run.steps, list(range(0, 1001, 10)))
            frame = run.snapshot(500)
            self.assertEqual(frame["nodes"]["position"].shape[1], 3)
            self.assertEqual(frame["header"]["step"], 500)
            self.assertEqual(frame["integrator"]["name"], "IntegratorSubcycling")
            self.assertEqual(len(run.readouts()["raw_table"]), 1009)
            self.assertEqual(list(run.jobs()), [0])
            self.assertEqual(run.prms(0)["initial_condition"]["method"], "from_paradis")
            self.assertIn("from_restart", run.input_text(0, "strainhard_py"))
            self.assertEqual(run.parent["step"], 1000)
            self.assertTrue(run.about()["title"])
            self.assertEqual(run.units("snapshots")["position"], "burgmag")
            self.assertIn("OpenDiS", run.provenance(0))
            self.assertIn("build", run.environment(0))
        report = validate(EXAMPLE)
        self.assertTrue(report["valid"], report["errors"])
        self.assertEqual(report["warnings"], [])

    def test_example_has_restart_provenance(self):
        report = validate(EXAMPLE, require_restart=True)
        self.assertTrue(report["valid"], report["restart_gaps"])
        self.assertTrue(report["restart_provenance_complete"])

    def test_snapshot_id_port_matches_ddtools(self):
        try:
            from ddtools.h5.format import snapshot_grp_hash
        except ImportError:
            self.skipTest("DDJB ddtools not installed")
        with Run(EXAMPLE) as run:
            for step in run.steps[::10]:
                group = run._step_group(step)
                self.assertEqual(snapshot_id(group), snapshot_grp_hash(group))


class TamperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "example.h5"
        shutil.copyfile(EXAMPLE, self.path)

    def edit(self):
        return h5py.File(self.path, "r+")

    def assertError(self, text, require_restart=False):
        report = validate(self.path, require_restart)
        self.assertFalse(report["valid"])
        self.assertTrue(any(text in x for x in report["errors"]), report["errors"])
        return report

    def assertGap(self, text):
        report = validate(self.path, require_restart=True)
        self.assertFalse(report["valid"])
        self.assertEqual(report["errors"], [])
        self.assertTrue(any(text in x for x in report["restart_gaps"]), report["restart_gaps"])
        self.assertTrue(validate(self.path)["valid"])

    # network
    def test_dangling_endpoint_is_rejected(self):
        with self.edit() as f:
            ds = f["snapshots/step_20/segments"]
            record = ds[0]
            record["node1_id"] = 2_000_000_000
            ds[0] = record
        self.assertError("dangling node1_id")

    def test_nonfinite_position_is_rejected(self):
        with self.edit() as f:
            ds = f["snapshots/step_0/nodes"]
            record = ds[0]
            record["position"][0] = np.nan
            ds[0] = record
        self.assertError("nonfinite positions")

    def test_missing_required_field_is_reported(self):
        with self.edit() as f:
            del f["snapshots/step_10/nodes"]
        self.assertError("step_10: unreadable")

    def test_moved_node_breaks_snapshot_id(self):
        with self.edit() as f:
            ds = f["snapshots/step_30/nodes"]
            record = ds[0]
            record["position"][0] += 1e-9
            ds[0] = record
        report = self.assertError("step_30: snapshot_id does not match")
        self.assertEqual(len(report["errors"]), 1)

    def test_header_change_breaks_snapshot_id(self):
        with self.edit() as f:
            f["snapshots/step_40/integrator"].attrs["nextdtsub0"] = 2e-10
        self.assertError("step_40: snapshot_id does not match")

    # snapshot index
    def test_index_entry_removed(self):
        with self.edit() as f:
            index = f["snapshots/index"][()]
            del f["snapshots/index"]
            f["snapshots"].create_dataset("index", data=np.delete(index, 5))
        self.assertError("every step group exactly once")

    def test_index_entry_points_at_wrong_step(self):
        with self.edit() as f:
            ds = f["snapshots/index"]
            record = ds[3]
            record["ref"] = f["snapshots/step_70"].ref
            ds[3] = record
        self.assertError("entry for step 30 points to /snapshots/step_70")

    def test_latest_must_be_last_step(self):
        with self.edit() as f:
            del f["snapshots/latest"]
            f["snapshots/latest"] = h5py.SoftLink("/snapshots/step_990")
        self.assertError("snapshots/latest")

    # file identity
    def test_wrong_format_version(self):
        with self.edit() as f:
            f["about"].attrs["format_version"] = "0.3.0"
        self.assertError("format_version")

    def test_old_layout_is_reported(self):
        with self.edit() as f:
            del f["about"]
        with self.assertRaises(OldFormatError):
            Run(self.path)
        self.assertError("upgrade_h5.py")

    def test_extra_top_level_group(self):
        with self.edit() as f:
            f.create_group("other_outputs")
        self.assertError("Unexpected top-level groups: other_outputs")

    def test_bad_orcid(self):
        with self.edit() as f:
            people = f["about/contributors"][()]
            people[0]["orcid"] = "https://orcid.org/0000-0002-9324-9150"
            f["about/contributors"][0] = people[0]
        self.assertError("orcid")

    # global outputs
    def test_readout_alignment_is_checked(self):
        with self.edit() as f:
            del f["global_outputs/S"]
            f.create_dataset("global_outputs/S", data=np.zeros((3, 3, 3)))
        self.assertError("S: readout length mismatch")

    def test_missing_unit(self):
        with self.edit() as f:
            del f["global_outputs/units"].attrs["Stress"]
        self.assertError("global_outputs/units missing: Stress")

    def _add_resumed_job(self, restart_row=500):
        """Append a second job that repeats the rows from restart_row on."""
        with self.edit() as f:
            glo = f["global_outputs"]
            n = glo["raw_table"].shape[0]
            for name in ("raw_table", "edir", "R", "S", "Bp"):
                data = glo[name][()]
                del glo[name]
                glo.create_dataset(name, data=np.concatenate([data, data[restart_row:]]))
            job = f["jobs"].create_group("job_1")
            job.attrs.update(raw_table_row=n, timer_row=-1, start_step=int(
                f["global_outputs/raw_table"]["Step"][restart_row]))
        return n

    def test_resumed_job_history(self):
        n = self._add_resumed_job()
        self.assertTrue(validate(self.path)["valid"])
        with Run(self.path) as run:
            self.assertEqual(len(run.readouts(history=False)["raw_table"]), 2 * n - 500)
            steps = run.readouts()["raw_table"]["Step"]
            self.assertEqual(len(steps), n)
            self.assertTrue(np.all(np.diff(steps) > 0))

    def test_steps_must_increase_within_a_job(self):
        n = self._add_resumed_job()
        with self.edit() as f:
            f["jobs/job_1"].attrs["raw_table_row"] = n - 10
        self.assertError("strictly increase within each job")

    # restart provenance gate
    def test_short_commit_is_a_gap(self):
        with self.edit() as f:
            f[f"{PROV}/OpenDiS"].attrs["commit"] = "bdb9786"
        self.assertGap("provenance/OpenDiS: needs a full commit")

    def test_submodule_is_audited(self):
        with self.edit() as f:
            del f[f"{PROV}/OpenDiS/submodules/core__exadis"].attrs["dirty"]
        self.assertGap("submodules/core__exadis: missing dirty flag")

    def test_dirty_repo_needs_a_diff(self):
        with self.edit() as f:
            f[f"{PROV}/OpenDiS"].attrs["dirty"] = True
        self.assertGap("dirty working tree without a diff")
        with self.edit() as f:
            f[f"{PROV}/OpenDiS"].create_dataset("diff", data="diff --git a/x b/x\n",
                                                dtype=h5py.string_dtype())
        self.assertTrue(validate(self.path, require_restart=True)["valid"])

    def test_missing_build_environment_is_a_gap(self):
        with self.edit() as f:
            del f["jobs/job_0/environment/build"]
        self.assertGap("environment/build not recorded")

    def test_errored_environment_is_a_gap(self):
        with self.edit() as f:
            del f["jobs/job_0/environment/host"]
            f["jobs/job_0/environment"].create_group("host").attrs["error"] = "hostname failed"
        self.assertGap("environment/host not recorded")

    def test_missing_driver_is_a_gap(self):
        with self.edit() as f:
            del f["jobs/job_0/inputs/strainhard_py"]
        self.assertGap("no driver script")


if __name__ == "__main__":
    unittest.main()
