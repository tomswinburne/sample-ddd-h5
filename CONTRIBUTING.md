# Contributing a run or simulator adapter

Start with one small representative run before converting a large campaign.

1. Identify the simulator and exact code version, and list everything needed to resume
   one saved frame.
2. OpenDiS/ExaDiS runs: pack them with DDJB `tools/scripts/h5/pack_h5.py` (the job
   templates do this), so each job's provenance and environment are recorded at run time.
   Other codes: write a converter into the [format 0.2.0 layout](docs/FORMAT.md). Keep
   source precision and every header value, give each frame a `snapshot_id`, and record
   each job's inputs, code commits and environment under `jobs/job_<N>/`.
3. Describe the run in `/about`: title, summary, license and contributors (DDJB
   `setup_sim.py -a about.json`, or `tools/scripts/h5/maint/annotate_h5.py` afterwards).
4. Load the result with the common reader. Check geometry and tensor conventions
   against the original simulator, including periodic segments and Burgers-vector signs
   (see the open questions in [FUTURE.md](docs/FUTURE.md)).
5. Run `python ddd_h5.py validate --require-restart your-run.h5`, and DDJB
   `verify_h5.py your-run.h5 -p parent.h5` if it has a parent. Review the physical
   meaning yourself; the validator can't check it.
6. Review authorship, attribution and code/data licenses with the contributors.
7. Upload production files to the shared dataset repository, with a run index,
   checksums, pinned reader/converter versions and a versioned dataset card.

This repository holds a single small fixture for development. Large production
uploads belong on the dataset host, not in Git history. No Hugging Face upload
automation is implemented in this starter.

The first cross-code collaboration should settle the conventions that are still
ambiguous, and add an independent fixture/adapter before declaring version 1.0.
