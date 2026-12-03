---
name: dataset-finder
description: Find an ePIC production sample in JLab Rucio from a description in plain words - "the neutral-current DIS sample at 10 on 275 with high Q2", "DEMP pions", "what exists for pythia8 at 18x275" - and pick the one produced dataset the user means. Use this whenever someone asks what simulation data exists, where a sample is, which campaign versions (editions) a sample was produced on, whether a background-mixed version exists, or names a sample loosely or by the EVGEN path a status grid cell shows. Its output, a selection file, is the input of the delivery-file-list skill, which makes the file list. It needs only read access to JLab Rucio (eicread, inside eic-shell); no PCS login and no production host.
---

# Finding a sample in Rucio, and picking its dataset

Three skills and scripts work in a row, each taking what the one before wrote:

| Step | Script | Takes | Writes |
|---|---|---|---|
| Find | `dataset-finder`: `find_datasets.py` | words, or an EVGEN path; then edition and plain or mixed | `selection.json`: one dataset family |
| List | `delivery-file-list`: `delivery_file_list.py` | `selection.json` | the file list and `handover.json` |
| Check | `delivery-file-list`: `check_delivery_list.py` | `handover.json` | a verdict per check |

This skill is the first step and only that: it decides which sample, which edition, and plain or mixed. It never lists files.

A sample is a generator-level input, an EVGEN dataset such as `/EVGEN/DIS/NC/10x275/minQ2=1000`. Its name spells out what it holds, and the status grids name a cell by it. So a sample is found by looking for words in EVGEN dataset names.

## Setup check

Run inside eic-shell, whose own Rucio configuration reads JLab Rucio as `eicread`. Before the first run:

```
python3 <skill>/scripts/find_datasets.py --selftest      # the matching and grouping, no network
python3 -c "from rucio.client import Client; print(Client().whoami()['account'])"
```

The second prints `eicread`. If it fails:

| Symptom | Fix |
|---|---|
| `No module named rucio` | Not in eic-shell. Start it and run again. |
| An auth error, or an account other than `eicread` | `unset BEARER_TOKEN BEARER_TOKEN_FILE RUCIO_CONFIG` so the container's own configuration is used. |

When a command has to be passed to eic-shell non-interactively, pipe it to the container on stdin.

## From a description to words

The script matches words, not meaning. Turning what the user said into words that appear in sample names is your part.

| The user says | Words to try |
|---|---|
| a beam, "10 on 275", "10 GeV electrons on 275 GeV protons" | `10x275` (electron energy, `x`, hadron energy) |
| neutral current, charged current DIS | `DIS NC`, `DIS CC` |
| a Q² range | `minQ2=1000`, or `q2_1to10`, `q2_1000toINF`: the form differs by generator, so search without it first and read what the names use |
| a generator | its name as it appears in a path, such as `pythia8`, `DEMPgen`, `EpIC`, `BeAGLE`; a version only once you have seen it in a name |
| an exclusive or semi-inclusive process | `EXCLUSIVE`, `SIDIS`, with the process or particle as named in the path (`DEMP`, `DVCS`, `D0`) |
| a campaign version | `--edition 26.07.3`, not a word |
| with background, without background | `--prefix <what is mixed in>` or `--plain`, not a word: the sample is the same, the produced dataset differs |

Words are matched anywhere in the name, in any case. A word that starts with one `-` leaves out the names that hold it. A word that is a whole path (`/EVGEN/DIS/NC/10x275/minQ2=1`, as a grid cell shows it) has to be the whole name, so it does not also match `minQ2=10`.

## Find

```
python3 <skill>/scripts/find_datasets.py DIS NC 10x275
```

Start with few words: the physics area or process and the beam. The script answers in one of two ways.

**Too many to list** (more than `--limit`, 30 by default). It prints what the matches hold, counted, to narrow by:

```
45 samples (EVGEN datasets) match pythia8
More than 30, so they are not listed. They hold:
  area and family: DIS/pythia8.316-1.0/NC (35), BACKGROUNDS/BEAMGAS (4), ...
  beam: 10x100 (6), 18x275 (6), 9x275 (6), ...
```

**Few enough to list.** Each sample, and under it every produced output Rucio holds for it: the edition, the detector configuration, plain or what is mixed in, and whether it was run again. A line ends with the options that leave that output alone.

```
/EVGEN/DIS/NC/10x275/minQ2=1000
    RECO 26.07.1, epic_craterlake, plain, 2 datasets (try2):  --edition 26.07.1 --plain
    RECO 26.07.1, epic_craterlake, mixed in Bkg_Exact1S_2us/GoldCt/10um:  --edition 26.07.1 --prefix Bkg_Exact1S_2us/GoldCt/10um
```

"2 datasets (try2)" means the sample was run again and Rucio holds a base and a `try2` dataset; they are one dataset family. A sample with no line under it is registered and not produced.

## Pick one, and hand it over

If the user's description settles the sample, the edition and plain or mixed, add the options. If it does not (two generator families match and they named neither; several editions; a plain and a mixed output), show the choices and ask. Do not pick the newest edition, one family, or the plain sample on the user's behalf.

When exactly one output is left, write the selection:

```
python3 <skill>/scripts/find_datasets.py DIS NC 10x275 minQ2=1000 --edition 26.07.1 --plain --select selection.json
```

`--select` refuses while more than one is left, and says how many. The selection names the sample, the edition, the configuration, what is mixed in, and the base dataset with its tries as found. Hand it to the `delivery-file-list` skill, which takes it as `--selection selection.json`. Do not build a file list here by listing a dataset's files: a rerun sample has the same output in more than one try, and keeping one copy of each is that skill's rule.

Tell the user what was found in their terms: the sample, the editions it exists on, whether a mixed version exists, whether it was rerun, and which one was selected.

### Options

| Option | What it does |
|---|---|
| `--edition VERSION` | Only produced output of that edition, such as `26.07.3`. |
| `--plain` | Only output with nothing mixed in. |
| `--prefix P` | Only output with this mixed in: the part of its name between the configuration and the sample, as a listed line shows it. |
| `--config C` | Only output on this detector configuration. |
| `--outputs RECO\|FULL` | The produced output listed under each sample; RECO by default. `FULL` is the simulation output, as Rucio names it. |
| `--select FILE` | Write the one dataset family left as the selection. |
| `--stage RECO\|FULL` | Search the produced dataset names in place of the EVGEN names. See below. |
| `--limit N` | List the matches when there are N or fewer; otherwise print what they hold. |
| `--json FILE` | Write every match, with its outputs, whatever `--limit` says. |

### Samples with no EVGEN dataset

Some produced data has no EVGEN dataset in Rucio: single-particle samples, which have no generator file, and output whose generator input was never registered. An EVGEN search does not find them. When it finds nothing, search the produced names before saying a sample does not exist:

```
python3 <skill>/scripts/find_datasets.py SINGLE e- 10GeV --stage RECO --edition 26.07.3
```

Each entry is a base dataset, with the sample marked as having no EVGEN dataset. `--plain`, `--prefix`, `--config` and `--select` work the same way.

## What this search does not know

Say these when they bear on the answer:

- **Names only.** The search reads dataset names. It does not read event counts, targets or whether a sample is complete. A dataset can exist and hold a fraction of what was asked for. The production status grids (epic-devcloud.org/prod/pcs/status-grids, sign-in needed) show delivered events against the target.
- **Registered in Rucio only.** A sample that was requested and whose generator files are not yet registered is not found. Not found here is not the same as not planned.
- **Test output is listed with the rest.** Editions such as `main` and prefixes that begin `Test/` are development runs; say so when one is among the choices.
- **The moment of the run.** Production keeps registering datasets; the selection carries the time it was made.
