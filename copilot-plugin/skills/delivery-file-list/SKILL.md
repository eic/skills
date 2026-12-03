---
name: delivery-file-list
description: Reproduce, from JLab Rucio alone, the list of files the ePIC nightly delivery rebuild counts for a production dataset - which RECO or FULL files stand in the delivered count, which are superseded by a rerun (tryN) copy, and their root:// addresses. Use this whenever someone asks which files of a campaign dataset are "delivered", "counted", "the good ones", "unique" or "latest try", wants a de-duplicated file list or root:// list to run an analysis on, asks why a delivered count on the status grid differs from the number of files in a dataset, or wants to check the delivery page's file list independently. It needs only read access to JLab Rucio (eicread, inside eic-shell); no PCS login and no production host.
---

# The delivered file list of a dataset, from Rucio

The nightly delivery rebuild (BNLNPPS/swf-epicprod, `rebuild_delivery_daily`) decides which files of a dataset count as delivered. A dataset that was rerun has copies of the same output in several tries (`.../tryN/...`), and only one copy of each counts. `scripts/delivery_file_list.py` applies the same rule to what Rucio holds, so anyone with read access can get the list the rebuild would write.

## Setup check

Run inside eic-shell, whose own Rucio configuration reads JLab Rucio as `eicread`. Before the first run:

```
python3 <skill>/scripts/delivery_file_list.py --selftest      # the rule, no network
python3 <skill>/scripts/check_delivery_list.py --selftest     # the check, on lists with planted faults
python3 -c "from rucio.client import Client; print(Client().whoami()['account'])"
```

The second prints `eicread`. If it fails:

| Symptom | Fix |
|---|---|
| `No module named rucio` | Not in eic-shell. Start it and run again. |
| An auth error, or an account other than `eicread` | `unset BEARER_TOKEN BEARER_TOKEN_FILE RUCIO_CONFIG` so the container's own configuration is used. |

When a command has to be passed to eic-shell non-interactively, pipe it to the container on stdin.

## Run

This skill starts from a sample: the EVGEN path that names it, such as `/EVGEN/DIS/NC/10x275/minQ2=1000`. Which sample is the `dataset-finder` skill's task, and its output is this skill's input: a selection file that holds that path. Which edition of the sample, and whether the plain or a background-mixed output, is decided here.

```
python3 <dataset-finder>/scripts/find_datasets.py DIS NC 10x275 minQ2=1000 --select selection.json
python3 <skill>/scripts/delivery_file_list.py --selection selection.json --edition 26.07.1 --plain --csv files.csv --root-list files.txt
```

The EVGEN path can also be given directly, in place of `--selection`. That is the way in from a status grid cell, which shows its sample's EVGEN path on hover and, in small text, the edition its count is on.

### Edition, and plain or mixed

Without `--edition` the script lists what the sample was produced into and stops:

```
that sample was produced into these RECO datasets. Run again with the options of one:
  --edition 26.07.1 --plain   (epic_craterlake)
  --edition 26.07.1 --prefix Bkg_Exact1S_2us/GoldCt/10um   (epic_craterlake)
```

Show the user the lines and ask which they mean, unless they have already said. Do not pick the newest edition or the plain sample on their behalf. A background-mixed sample is a separate dataset with its own files and its own count: it sits under an output prefix (`.../<config>/Bkg_.../.../<sample path>`) and shares the plain sample's EVGEN path. The two are never combined: each run covers one of them and its own tries. `--stage FULL` gives the simulation output in place of RECO; `--config` narrows to one detector configuration.

### A dataset path

A sample with no EVGEN dataset in Rucio (a single-particle sample, or one whose generator input was never registered) is found by the finder all the same, and its selection is taken like any other. A user who already has a RECO or FULL dataset path can also give it directly, such as `/RECO/26.07.3/epic_craterlake/SINGLE/e-/10GeV/3to50deg`. The base path or any of its `tryN` paths gives the same answer; the script finds the rest of the family.

### Options

| Option | What it does |
|---|---|
| `--selection FILE` | The finder's selection, which names the sample by its EVGEN path. In place of the dataset argument. The hand-over records it. |
| `--edition VERSION` | With an EVGEN path: the edition wanted. Without it the run lists the editions and stops. |
| `--plain` | With an EVGEN path: the output with nothing mixed in. |
| `--csv FILE` | Every file with its standing. Columns as the delivery page's CSV: `file_did, dataset_did, registered, bytes, events, standing`, and `rse, root_url` when `--root-list` is also given. Without `--csv` or `--root-list` the CSV goes to standard output. |
| `--root-list FILE` | The counted files as root:// addresses, one a line: the available replica on BNL-XRD, else EIC-XRD. A counted file with no available replica on either is left out, and the run says how many. |
| `--as-of YYYY-MM-DD` | The Eastern-time day the rebuild runs on; default today. Use the date of a past night to get that night's list. Files registered after that day are left out. |
| `--exclude FILE` | Leave out the files a list names, one a line: a root:// address or a DID names one file; a bare file name names that file in every try. `#` starts a comment. They take no part in the rule and appear in the CSV with standing `excluded`. The run says how many entries matched a file of this family. |
| `--target N` | The sample's expected events. The run says whether the counted events equal it, fall short, or exceed it; over the target means some events are counted twice. |
| `--suggest FILE` | With `--target`, when the count is over it: the run always says which sets of whole datasets hold exactly the excess events; with this option and exactly one such set, it writes that set's files to FILE as an exclusion list for the user to confirm. |
| `--handover FILE` | Write what a check needs, as JSON: the command, the run's day and time, the datasets, the totals, the target and exclusion list if any, and the checksums of the CSV and the root:// list. |
| `--prefix P` | The task's output prefix (the path between the configuration and the try segment, for a background-mixed or sample-prefixed task). Only needed when the run asks for it. |

A summary per dataset is printed on standard error: files counted, superseded and after the record, counted events, and counted files with no event count. Give the user that table and the paths of the files written; don't paste the lists.

## What the standings mean

| Standing | Meaning |
|---|---|
| `counted` | In the delivered count. |
| `superseded` | Another copy of the same output stands for it: a later try's, the later-registered of two copies in one try, or a copy with an event count where this one has none. |
| `excluded` | Named in the user's `--exclude` list. Not a standing of the rebuild, which has no such list. |
| `after_record` | Registered on the day of the run (Eastern time). The record covers complete days only, so it counts from the next rebuild and supersedes nothing until then. |

Two outputs are the same row when they share the version, configuration, input directory, file stem and chunk number. This rests on a production rule that a rerun keeps the chunk size of the tries before it. Files that are not RECO outputs (the simulation output, FULL) are never compared and all count.

## Checking a list

`scripts/check_delivery_list.py` checks a list against Rucio. It shares no code with the script that made the list: it reads the datasets again, works out every file's standing for itself, and compares. Make the list with `--handover`, then:

```
python3 <skill>/scripts/check_delivery_list.py --handover handover.json
```

It prints one line per check with PASS, FAIL or NOT RUN, the numbers behind it and the files involved, then an overall verdict, and exits 1 when a check failed.

| Check | What fails it |
|---|---|
| `checksums` | The CSV or the root:// list is not the file the hand-over names. |
| `family` | A dataset of the sample in Rucio, such as a try, that the list was not made from. |
| `names` | A file attached in Rucio and missing from the CSV, or the reverse. |
| `fields` | Bytes, events or registration time that differ from Rucio's. |
| `one-per-row` | Two counted files for the same output. |
| `standing` | A file whose standing is not what the rule gives, an exclusion nobody named included. |
| `totals` | The hand-over's table differing from what the CSV adds up to. |
| `target` | Counted events over the target, or not what the hand-over says. Not run without a target. |
| `addresses` | A counted file with a replica and no line, a line for no counted file, or an address that is not Rucio's. |
| `stat` | An address that does not answer with the file's size. It opens 1 percent of the lines (10 at least) and every line that matches no counted file; `--no-stat` skips it. |

It also lists files registered since the run, which are not failures, and other datasets of the same version that end in the sample path, such as a background-mixed one. A PASS means the list is what the rule gives for what Rucio holds now. It does not cover what Rucio cannot show: the points under the next heading still apply.

## Where the list can differ from the rebuild's

Say these when reporting, because they are the reasons a number here may not match the status grid:

- **Event counts.** The rebuild knows a file's events from a store on the production host. Here a file has events when its Rucio DID carries them, which production has written since 2026-09-06. Older files show no events, so the events total is a lower bound, and where an older copy and a rerun copy of one row are both without events here but one is measured in the store, the rebuild may keep the other copy.
- **Unmapped datasets.** The rebuild leaves out a dataset that no production task claims, and never lets its copy stand over a claimed one. That comes from the production catalog, which this skill does not read; every dataset of the family is taken as claimed.
- **Event Service samples.** A sample run through the Event Service has files named by PanDA job (`<stem>.<job id>.<close>.eicrecon.edm4eic.root`), one per job and not one per input chunk. No two share a row, so nothing is superseded and every file of every try counts, in the rebuild and here. When a job's event ranges were simulated again, the same events are in two files, and neither the rebuild nor this skill sees it: that takes the event IDs inside the files. The script prints a warning when it meets such files; pass it on, and do not present the list as unique events. See "Repeated events a file list cannot see" below.
- **One dataset family at a time.** The status grid's count is per configuration and edition and can span several datasets. Run each dataset and add the counted rows.
- **Time.** The list is of the moment it is run. The page shows the list of the last nightly rebuild; `--as-of` with that night's date is the closest comparison.

If the user has the delivery page's own CSV for the same configuration (status grid, a delivered cell, "CSV"), compare `file_did` and `standing` for the datasets in common and report the files that differ with the reason above that fits.

## Repeated events a file list cannot see

When a later try simulates an earlier try's events again under other file names, both sets of files count and the events are counted twice. This happens with Event Service samples, whose files are named by job. Rucio does not record which input events a file holds, so the script cannot find these files; someone who knows the production tasks has to name them.

- Give `--target` whenever the user knows the sample's expected events. A count over the target is the sign of repeats; a count equal to it, after exclusions, is good evidence the exclusions are right.
- When the count is over the target, the run prints a suggestion: every set of whole datasets (tries) whose counted events equal the excess, so that leaving the set out brings the count to the target exactly. Run with `--suggest FILE` to have a single such set written as an exclusion list.
- Present it as a suggestion and say what it rests on: the event totals add up, nothing more. One set is strong but not proof; several sets mean the numbers cannot say which (small tries often hold the same number of events); no set means the repeats are not whole tries, and finding them needs the event IDs inside the files or the production task records.
- Show the per-dataset table with the suggestion and ask the user to confirm, or to name other files, before any exclusion. Do not run with `--exclude` on a suggestion the user has not confirmed.
- Run again with the confirmed list in `--exclude`. Keep that list with the outputs; it is part of how the file list was made.
- With exclusions the list is no longer what the rebuild counts. Say so, and give both numbers.

Example: an ep sample with a target of 15,425,734 events counted 15,432,454 across its base dataset and 14 tries, 6,720 over. The base dataset's 33 files held exactly 6,720 events that `try2` had simulated again. The suggestion named the base dataset as the one set holding the excess, which matched what the production tasks showed; with those 33 files excluded the count equalled the target.

## Keeping it in step

The rule is copied from swf-epicprod (`pcs/commands.py` `reco_row_try`; `swf_epicprod/analytics/delivery_daily.py` `count_each_row_once` and `collect_files`; `delivery_basis.py` `standing`; `pcs/services.py` `fetch_jlab_rucio_root_urls`). When any of those changes, change the copy in `delivery_file_list.py` and, separately, the rule as `check_delivery_list.py` writes it, and run `--selftest` on both. Do not make one script import the other: the check is worth having because it is a second writing of the rule.
