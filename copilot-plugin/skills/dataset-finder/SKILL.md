---
name: dataset-finder
description: Find ePIC production datasets in JLab Rucio from a description in plain words - "the neutral-current DIS sample at 10 on 275 with high Q2", "DEMP pions", "what exists for pythia8 at 18x275 on 26.07.3". Use this whenever someone asks what simulation data exists, where a sample is, which campaign versions (editions) a sample was produced on, whether a background-mixed version exists, or names a sample loosely and wants its dataset path. It turns the description into search words, searches Rucio, and hands the dataset it finds to the delivery-file-list skill for the file list. It needs only read access to JLab Rucio (eicread, inside eic-shell); no PCS login and no production host.
---

# Finding a dataset in Rucio from a description

A production dataset's name is a path that spells out what it holds: `/RECO/26.07.3/epic_craterlake/DIS/NC/10x100/minQ2=1` is the reconstructed output, on edition 26.07.3 and detector configuration `epic_craterlake`, of the sample `DIS/NC/10x100/minQ2=1`. So a sample is found by looking for words in names. `scripts/find_datasets.py` lists every dataset of one stage from Rucio and keeps the names that hold every word given.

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

The script matches words, not meaning. Turning what the user said into words that appear in dataset names is your part.

| The user says | Words to try |
|---|---|
| a beam, "10 on 275", "10 GeV electrons on 275 GeV protons" | `10x275` (electron energy, `x`, hadron energy) |
| neutral current, charged current DIS | `DIS NC`, `DIS CC` |
| a Q² range | `minQ2=1000`, or `q2_1to10`, `q2_1000toINF`: the form differs by generator, so search without it first and read what the names use |
| a generator | its name as it appears in a path, such as `pythia8`, `DEMPgen`, `EpIC`, `BeAGLE`; a version only once you have seen it in a name |
| an exclusive or semi-inclusive process | `EXCLUSIVE`, `SIDIS`, with the process or particle as named in the path (`DEMP`, `DVCS`, `D0`) |
| with background, without background | `Bkg` to keep only background-mixed datasets, `-Bkg` to leave them out |
| a campaign version | `--edition 26.07.3`, not a word |

Words are matched anywhere in the name, in any case. A word that starts with one `-` leaves out the names that hold it, wherever it stands on the command line.

## Run

```
python3 <skill>/scripts/find_datasets.py DIS NC 10x275
```

Start with few words: the physics area or process and the beam. The script answers in one of two ways.

**Too many to list** (more than `--limit`, 30 by default). It prints what the matches hold instead, counted: editions, physics area and family, beams.

```
60 samples of RECO match DIS NC 10x275, in 64 datasets
More than 30, so they are not listed. They hold:
  edition: 26.07.1 (12), 26.04.1 (8), ...
  area and family: DIS/NC (50), DIS/pythia8.316-1.0/NC (10)
  beam: 10x275 (60)
```

Use this to narrow. If the user's description already settles a value, add it and run again. If it does not (two families match and they named neither; several editions and they did not say which), show the user the choices and ask. Do not pick the newest edition, or one family, on the user's behalf.

**Few enough to list.** One entry per sample, edition and what was mixed in:

```
/RECO/26.07.1/epic_craterlake/DIS/NC/10x275/minQ2=1000
    edition 26.07.1, epic_craterlake; sample DIS/NC/10x275/minQ2=1000; mixed in: nothing; 2 datasets (try2)
/RECO/26.07.1/epic_craterlake/Bkg_Exact1S_2us/GoldCt/10um/DIS/NC/10x275/minQ2=1000
    edition 26.07.1, epic_craterlake; sample DIS/NC/10x275/minQ2=1000; mixed in: Bkg_Exact1S_2us/GoldCt/10um; 1 dataset
```

The first line of an entry is the base dataset: the name without a try segment. "2 datasets (try2)" means the sample was run again and Rucio holds the base and a `try2` dataset; they are one sample. A background-mixed sample is a separate entry with its own files, never part of the plain one.

### Options

| Option | What it does |
|---|---|
| `--stage RECO\|FULL\|EVGEN` | The datasets searched; RECO by default. `FULL` is the simulation output, as Rucio names it (`SIMU` is accepted and searches that name). `EVGEN` lists generator-level input datasets, which have no edition. |
| `--edition VERSION` | Only that edition of RECO or FULL, such as `26.07.3`. |
| `--limit N` | List the matches when there are N or fewer; otherwise print what they hold. |
| `--json FILE` | Write every match, with its datasets and tries, whatever `--limit` says. |

## Report, then hand over

Tell the user what was found in their terms: the sample, the editions it exists on, whether a background-mixed version exists, and whether it was rerun. Give the base dataset path of each. When nothing matches, say which words you searched and try fewer or other words before saying the sample does not exist; a sample can also exist at generator level only (`--stage EVGEN`) and not be produced yet.

When the user wants the files, not only the dataset, the base dataset path is what the `delivery-file-list` skill takes:

```
python3 <delivery-file-list>/scripts/delivery_file_list.py /RECO/26.07.1/epic_craterlake/DIS/NC/10x275/minQ2=1000 --csv files.csv --root-list files.txt
```

That skill finds the tries itself and keeps one copy of each output. Do not build a file list here by listing a dataset's files: a rerun sample has the same output in more than one try.

## What this search does not know

Say these when they bear on the answer:

- **Names only.** The search reads dataset names. It does not read event counts, targets or whether a sample is complete. A dataset can exist and hold a fraction of what was asked for. The production status grids (epic-devcloud.org/prod/pcs/status-grids, sign-in needed) show delivered events against the target.
- **Registered in Rucio only.** A sample that was requested and not yet produced has no RECO dataset, and a generator input that was never registered has no EVGEN dataset. Not found here is not the same as not planned.
- **The sample of an unregistered input.** The sample is told from a mixed-in prefix by the EVGEN datasets in Rucio. Where a produced dataset's input was never registered, the entry shows the whole path as the sample and says so; read a leading `Bkg_...` in it as a mixed-in part.
- **The moment of the run.** Production keeps registering datasets; give the date with the answer.
