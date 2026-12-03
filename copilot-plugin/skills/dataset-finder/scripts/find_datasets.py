#!/usr/bin/env python3
"""Find ePIC production datasets in JLab Rucio by words.

Every dataset of one stage (RECO, FULL, SIMU or EVGEN) of scope ``epic`` is
listed from Rucio, and the ones whose name holds every word given are
kept. A word is matched anywhere in the name, whatever its case; a word
that starts with ``-`` leaves out the datasets that hold it.

    find_datasets.py DIS NC 10x100
    find_datasets.py pythia8 18x275 -Bkg --edition 26.07.3
    find_datasets.py DEMP --stage EVGEN

A produced dataset (RECO, or the simulation output FULL) that was run again has one dataset per
try (``.../tryN/...``). The tries of one sample are shown as one line,
under the name without its try segment: the base dataset, which is what
the delivery-file-list skill takes. Each line says the edition, the
detector configuration, the sample (the path of the generator input
below ``/EVGEN``) and what was mixed in, if anything: the part of the
name between the configuration and the sample (``Bkg_.../...``).

The sample is told from the mixed-in part by the EVGEN datasets
registered in Rucio: it is the longest ending of the name that is one of
them. A name with no such ending is shown whole, and marked.

When more lines match than ``--limit``, the lines are not printed.
Instead the values the matches take are counted (edition, physics area
and family, beam), so the next search can add a word.

It needs read access to JLab Rucio only (the ``eicread`` account that
eic-shell's own Rucio configuration carries). It reads and writes
nothing but ``--json FILE``.

``--selftest`` runs the matching and grouping over built-in names
without Rucio.
"""

import argparse
import json
import re
import sys

SCOPE = 'epic'
STAGES = ('RECO', 'FULL', 'SIMU', 'EVGEN')
PRODUCED = ('RECO', 'FULL', 'SIMU')
DEFAULT_LIMIT = 30

TRY_SEGMENT_RE = re.compile(r'^try\d+$')
BEAM_RE = re.compile(r'^\d+(?:\.\d+)?x\d+(?:\.\d+)?$')


# ---- the words ---------------------------------------------------------

def parse_words(words):
    """(words a name must hold, words it must not), in lower case."""
    tokens = [t for w in words for t in str(w).lower().split()]
    include = [t for t in tokens if not t.startswith('-')]
    exclude = [t[1:] for t in tokens if t.startswith('-') and len(t) > 1]
    return include, exclude


def holds(name, include, exclude):
    text = name.lower()
    return all(t in text for t in include) and not any(t in text for t in exclude)


# ---- a produced dataset's name -----------------------------------------

def base_of(name):
    """(the name without its try segments, those segments)."""
    parts = name.strip('/').split('/')
    tries = [s for s in parts[3:] if TRY_SEGMENT_RE.match(s)]
    kept = parts[:3] + [s for s in parts[3:] if not TRY_SEGMENT_RE.match(s)]
    return '/' + '/'.join(kept), tries


def sample_of(base, evgen_paths):
    """(sample, what lies ahead of it, whether the sample is a registered
    EVGEN dataset) of a base dataset name. The sample is the longest
    ending of the name, below the configuration, that is a registered
    EVGEN path; without one the whole of it is given as the sample."""
    rest = base.strip('/').split('/')[3:]
    for i in range(len(rest)):
        candidate = '/'.join(rest[i:])
        if candidate in evgen_paths:
            return candidate, '/'.join(rest[:i]), True
    return '/'.join(rest), '', False


def group(names, evgen_paths):
    """One entry per base dataset of the produced names given."""
    entries = {}
    for name in names:
        base, tries = base_of(name)
        parts = base.strip('/').split('/')
        if len(parts) < 4:
            continue
        entry = entries.get(base)
        if entry is None:
            sample, mixed, registered = sample_of(base, evgen_paths)
            entry = entries[base] = {
                'base': base, 'stage': parts[0], 'edition': parts[1], 'config': parts[2],
                'sample': sample, 'mixed_in': mixed, 'sample_registered': registered,
                'tries': [], 'datasets': []}
        entry['datasets'].append('/' + name.strip('/'))
        entry['tries'].extend(tries)
    for entry in entries.values():
        entry['datasets'].sort()
        entry['tries'] = sorted(set(entry['tries']), key=lambda t: int(t[3:]))
    return sorted(entries.values(),
                  key=lambda e: (e['sample'], e['edition'], e['config'], e['mixed_in']))


def values_taken(entries):
    """The values the entries take, counted: what a next word can pick."""
    counts = {'edition': {}, 'area and family': {}, 'beam': {}}
    for entry in entries:
        segments = entry['sample'].split('/')
        beam = next((s for s in segments if BEAM_RE.match(s)), '')
        ahead = segments[:segments.index(beam)] if beam else segments[:2]
        for key, value in (('edition', entry['edition']),
                           ('area and family', '/'.join(ahead[:3])),
                           ('beam', beam or '(none)')):
            counts[key][value] = counts[key].get(value, 0) + 1
    return {key: sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))
            for key, found in counts.items()}


# ---- Rucio ---------------------------------------------------------------

def rucio_client():
    try:
        from rucio.client import Client
    except ImportError:
        raise SystemExit(
            'the rucio client is not installed here: run this inside eic-shell, '
            'whose own Rucio configuration reads JLab Rucio as eicread')
    return Client()


def dataset_names(client, stage, edition=None):
    pattern = f'/{stage}/{edition}/*' if edition and stage in PRODUCED else f'/{stage}/*'
    found = client.list_dids(SCOPE, {'name': pattern}, did_type='dataset')
    return sorted({n if isinstance(n, str) else n.get('name') for n in found})


# ---- output ---------------------------------------------------------------

def print_entries(entries, out):
    for entry in entries:
        tries = (f"{len(entry['datasets'])} datasets ({', '.join(entry['tries'])})"
                 if entry['tries'] else '1 dataset')
        print(entry['base'], file=out)
        print(f"    edition {entry['edition']}, {entry['config']}; sample "
              f"{entry['sample']}"
              + ('' if entry['sample_registered']
                 else ' (no EVGEN dataset of that name in Rucio)')
              + f"; mixed in: {entry['mixed_in'] or 'nothing'}; {tries}", file=out)


def print_values(taken, out, most=12):
    for key, found in taken.items():
        shown = ', '.join(f'{value} ({n})' for value, n in found[:most])
        more = f', and {len(found) - most} more' if len(found) > most else ''
        print(f'  {key}: {shown}{more}', file=out)


def selftest():
    evgen = {'DIS/NC/10x100/minQ2=1', 'DIS/NC/18x275/minQ2=1000',
             'EXCLUSIVE/DEMP/DEMPgen-1.2.4/10x100/pi+'}
    names = [
        '/RECO/26.07.1/epic_craterlake/DIS/NC/10x100/minQ2=1',
        '/RECO/26.07.3/epic_craterlake/DIS/NC/10x100/minQ2=1',
        '/RECO/26.07.3/epic_craterlake/try2/DIS/NC/10x100/minQ2=1',
        '/RECO/26.07.3/epic_craterlake/try10/DIS/NC/10x100/minQ2=1',
        '/RECO/26.07.3/epic_craterlake/Bkg_1SignalFreq/GoldCt/10um/DIS/NC/10x100/minQ2=1',
        '/RECO/26.07.3/epic_craterlake/Bkg_1SignalFreq/GoldCt/10um/try2/DIS/NC/10x100/minQ2=1',
        '/RECO/26.07.3/epic_craterlake/DIS/NC/18x275/minQ2=1000',
        '/RECO/26.07.3/epic_craterlake/EXCLUSIVE/DEMP/DEMPgen-1.2.4/10x100/pi+',
        '/RECO/26.07.3/epic_craterlake/SINGLE/e-/10GeV/3to50deg',
    ]
    failures = []

    def check(label, got, want):
        if got != want:
            failures.append(f'{label}: got {got!r}, want {want!r}')

    include, exclude = parse_words(['dis nc', '10X100', '-bkg'])
    check('words', (include, exclude), (['dis', 'nc', '10x100'], ['bkg']))
    kept = [n for n in names if holds(n, include, exclude)]
    check('matched names', len(kept), 4)
    entries = group(kept, evgen)
    check('tries fold into the base', [(e['edition'], len(e['datasets']), e['tries'])
                                       for e in entries],
          [('26.07.1', 1, []), ('26.07.3', 3, ['try2', 'try10'])])
    mixed = group([n for n in names if holds(n, ['bkg'], [])], evgen)
    check('mixed-in part', [(e['sample'], e['mixed_in'], e['tries']) for e in mixed],
          [('DIS/NC/10x100/minQ2=1', 'Bkg_1SignalFreq/GoldCt/10um', ['try2'])])
    check('base of a mixed try', mixed[0]['base'],
          '/RECO/26.07.3/epic_craterlake/Bkg_1SignalFreq/GoldCt/10um/DIS/NC/10x100/minQ2=1')
    single = group([names[-1]], evgen)[0]
    check('unregistered sample', (single['sample'], single['sample_registered']),
          ('SINGLE/e-/10GeV/3to50deg', False))
    taken = values_taken(group(names, evgen))
    check('editions', taken['edition'], [('26.07.3', 5), ('26.07.1', 1)])
    check('beams', dict(taken['beam']), {'10x100': 4, '18x275': 1, '(none)': 1})
    check('families', dict(taken['area and family']),
          {'DIS/NC': 4, 'EXCLUSIVE/DEMP/DEMPgen-1.2.4': 1, 'SINGLE/e-': 1})
    check('excluding everything', [n for n in names if holds(n, [], ['reco'])], [])
    for line in failures:
        print('FAIL', line)
    print(f'selftest: {"FAILED" if failures else "ok"} (10 checks)')
    return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(
        description='Find ePIC production datasets in JLab Rucio by words.')
    parser.add_argument('words', nargs='*',
                        help='words a dataset name must hold, in any case; -word leaves '
                             'out the names that hold it')
    parser.add_argument('--stage', choices=STAGES, default='RECO',
                        help='the datasets searched (default RECO); FULL is the simulation output')
    parser.add_argument('--edition', metavar='VERSION',
                        help='only this edition of RECO or FULL, such as 26.07.3')
    parser.add_argument('--limit', type=int, default=DEFAULT_LIMIT,
                        help=f'print the matches only when there are this many or fewer '
                             f'(default {DEFAULT_LIMIT}); otherwise print what they hold')
    parser.add_argument('--json', metavar='FILE',
                        help='write every match as JSON, whatever --limit says')
    parser.add_argument('--selftest', action='store_true')
    # A word to leave out starts with one dash (-Bkg), which the parser
    # would take for an option of its own.
    args, rest = parser.parse_known_args()
    unknown = [w for w in rest if w.startswith('--') or not w.startswith('-')]
    if unknown:
        parser.error('unrecognized arguments: ' + ' '.join(unknown))
    args.words = args.words + rest

    if args.selftest:
        return selftest()
    include, exclude = parse_words(args.words)
    if not include and not args.edition:
        parser.error('give at least one word, or --edition')

    client = rucio_client()
    names = [n for n in dataset_names(client, args.stage, args.edition)
             if holds(n, include, exclude)]
    if args.stage in PRODUCED:
        evgen = {n.strip('/').split('/', 1)[1] for n in dataset_names(client, 'EVGEN')
                 if '/' in n.strip('/')}
        entries = group(names, evgen)
    else:
        entries = [{'base': '/' + n.strip('/'), 'stage': 'EVGEN',
                    'sample': n.strip('/').split('/', 1)[-1]} for n in names]

    out = sys.stdout
    what = 'samples' if args.stage in PRODUCED else 'datasets'
    print(f"{len(entries)} {what} of {args.stage} match "
          f"{' '.join(args.words) or '(no words)'}"
          + (f' on edition {args.edition}' if args.edition else '')
          + (f', in {len(names)} datasets' if args.stage in PRODUCED else ''), file=out)
    if args.stage not in PRODUCED:
        for entry in entries[:args.limit]:
            print(entry['base'], file=out)
        if len(entries) > args.limit:
            print(f'... and {len(entries) - args.limit} more; add a word, or raise --limit',
                  file=out)
    elif len(entries) > args.limit:
        print(f'More than {args.limit}, so they are not listed. They hold:', file=out)
        print_values(values_taken(entries), out)
        print('Add a word from these, or raise --limit.', file=out)
    else:
        print_entries(entries, out)
    if args.json:
        with open(args.json, 'w') as handle:
            json.dump({'words': args.words, 'stage': args.stage, 'edition': args.edition,
                       'datasets_matched': len(names), 'matches': entries}, handle, indent=1)
            handle.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
