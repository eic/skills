---
name: dataset-finder
description: Find an ePIC production sample in JLab Rucio from a description in plain words - "the neutral-current DIS sample at 10 on 275 with high Q2", "DEMP pions", "what is there for pythia8 at 18x275". Use this whenever someone asks what simulation samples exist, names a sample loosely, or wants the path of a sample to give to another tool. It turns the description into search words, searches the sample names in Rucio (single-particle samples included), and writes the one sample found as a selection file, which is the input of the delivery-file-list skill. It needs only read access to JLab Rucio (eicread, inside eic-shell); no PCS login and no production host.
---

# Finding a sample in Rucio from a description

Three scripts work in a row, each taking what the one before wrote:

| Step | Script | Takes | Decides | Writes |
|---|---|---|---|---|
| Find | `dataset-finder`: `find_datasets.py` | words | which sample | `selection.json`: the sample's EVGEN path |
| List | `delivery-file-list`: `delivery_file_list.py` | `selection.json` | which edition, plain or background-mixed, and each file's standing | the file list and `handover.json` |
| Check | `delivery-file-list`: `check_delivery_list.py` | `handover.json` | whether the list is right | a verdict per check |

This skill is the first step and only that. A sample is a generator-level input, an EVGEN dataset such as `/EVGEN/DIS/NC/10x275/minQ2=1000`. Its name spells out what it holds, and the status grids name a cell by it. So a sample is found by looking for words in sample names.

Most samples are EVGEN datasets in Rucio. Some are not: a single-particle sample (`SINGLE/e-/10GeV/3to50deg`) has no generator file, and some generator inputs were never registered. Those are known only by what was produced from them, so the script reads the RECO dataset names too and takes the sample path out of each. Such a sample is listed under the same kind of name, `/EVGEN/<sample path>`, with a mark, and is selected and handed over the same way.

What a sample was produced into, on which editions and with what mixed in, is not this skill's business: the next step lists and settles that.

## Setup check

Run inside eic-shell, whose own Rucio configuration reads JLab Rucio as `eicread`. Before the first run:

```
python3 <skill>/scripts/find_datasets.py --selftest      # the matching, no network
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
| a single particle, "10 GeV electrons", "neutrons at 20 GeV" | `SINGLE` with the particle and energy as the path spells them: `e-`, `pi+`, `neutron`, `10GeV`, `500MeV`; then an angular range such as `3to50deg`, read from what the names use |
| an exclusive or semi-inclusive process | `EXCLUSIVE`, `SIDIS`, with the process or particle as named in the path (`DEMP`, `DVCS`, `D0`) |
| a campaign version, with or without background | nothing here: keep it for the next step, and pass it on |

Words are matched anywhere in the name, in any case. A word that starts with one `-` leaves out the names that hold it. A word that is a whole path (`/EVGEN/DIS/NC/10x275/minQ2=1`) has to be the whole name, so it does not also match `minQ2=10`.

## Run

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

**Few enough to list.** One sample a line, a sample with no EVGEN dataset marked `(no EVGEN dataset; named from its produced output)`:

```
8 samples (EVGEN datasets) match DIS NC 10x275
/EVGEN/DIS/NC/10x275/minQ2=1
/EVGEN/DIS/NC/10x275/minQ2=10
...
/EVGEN/DIS/pythia8.316-1.0/NC/noRad/ep/10x275/q2_1to10
```

If the user's description settles one, add the word that leaves it alone. If it does not (two generator families match and they named neither; four Q² ranges and they said only "high"), show the choices and ask. Do not pick for the user.

## Hand over

When exactly one sample is left, write the selection:

```
python3 <skill>/scripts/find_datasets.py DIS NC 10x275 minQ2=1000 --select selection.json
```

`--select` refuses while more than one matches, and says how many. When a substring keeps matching several (`minQ2=1` is in `minQ2=10`), give the whole path of the one meant. The selection holds the sample's path, whether it is a registered EVGEN dataset, the words searched and the time. Hand it to the `delivery-file-list` skill (`delivery_file_list.py --selection selection.json`), with the edition and the with-or-without-background the user named, if any.

| Option | What it does |
|---|---|
| `--select FILE` | Write the one sample left as the selection. |
| `--limit N` | List the matches when there are N or fewer; otherwise print what they hold. |
| `--json FILE` | Write every matching sample, whatever `--limit` says. |

## What this search does not know

Say these when they bear on the answer:

- **Samples, not production.** Whether a sample was produced, on which editions, with what mixed in, and how many events, this search does not say. The next step lists what it was produced into; the production status grids (epic-devcloud.org/prod/pcs/status-grids, sign-in needed) show delivered events against the target.
- **In Rucio only.** A sample is found when it is an EVGEN dataset or has RECO output in Rucio. One that was requested and has neither yet is not found: not found here is not the same as not planned.
- **Marked samples are named by rule.** The path of a sample with no EVGEN dataset is read out of its produced datasets' names, from the physics area on. Say so when handing one over.
- **The moment of the run.** New samples keep being registered; the selection carries the time it was made.
