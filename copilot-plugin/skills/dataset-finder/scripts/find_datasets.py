#!/usr/bin/env python3
"""Find ePIC production samples in JLab Rucio by words.

A sample is a generator-level input, an EVGEN dataset of scope ``epic``
such as ``/EVGEN/DIS/NC/10x275/minQ2=1000``. Its name is what the status
grid shows for a cell and what the delivery-file-list skill takes, with
an edition. So the search is over EVGEN dataset names: the ones that
hold every word given are kept. A word is matched anywhere in the name,
whatever its case; a word that starts with ``-`` leaves out the names
that hold it.

    find_datasets.py DIS NC 10x275
    find_datasets.py pythia8 18x275 --edition 26.07.3
    find_datasets.py DIS NC 10x100 --stage RECO

For each sample found, the reconstructed output it was produced into is
listed from Rucio too: every edition and detector configuration, and for
each whether it is the plain sample or one with something mixed in (the
part of the output's name between the configuration and the sample,
``Bkg_.../...``), and whether it was run again (``.../tryN/...``
datasets, which are one sample). Each such line ends with the options
that pick it in ``delivery_file_list.py``. ``--outputs FULL`` lists the
simulation output in place of RECO.

When more samples match than ``--limit``, they are not printed. Instead
the values the matches take are counted (physics area and family, beam),
so the next search can add a word.

``--stage RECO`` (or FULL) searches the produced dataset names
themselves. That finds what an EVGEN search cannot: output whose
generator input was never registered in Rucio. There the sample is told
from a mixed-in part by the registered EVGEN datasets, as the longest
ending of the name that is one of them; a name with no such ending is
shown whole, and marked.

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
STAGES = ('EVGEN', 'RECO', 'FULL', 'SIMU')
PRODUCED = ('RECO', 'FULL', 'SIMU')
DEFAULT_LIMIT = 30

TRY_SEGMENT_RE = re.compile(r'^try\d+$')
BEAM_RE = re.compile(r'^\d+(?:\.\d+)?x\d+(?:\.\d+)?$')


# ---- the words ---------------------------------------------------------

def parse_words(words):
    """(words a name must hold, words it must not), in lower case."""
    tokens = [t.split(':', 1)[1] if t.startswith('epic:/') else t
              for w in words for t in str(w).lower().split()]
    include = [t for t in tokens if not t.startswith('-')]
    exclude = [t[1:] for t in tokens if t.startswith('-') and len(t) > 1]
    return include, exclude


def holds(name, include, exclude):
    """A word that is itself a path from the scope's root (/EVGEN/...,
    /RECO/...) has to be the whole name; any other is looked for in it."""
    text = '/' + name.lower().strip('/')
    return (all(text == t.rstrip('/') if t.startswith('/') else t in text for t in include)
            and not any(t in text for t in exclude))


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


def samples_with_outputs(evgen_names, produced):
    """One entry per EVGEN dataset given, with the produced entries
    (``group``) whose sample it is."""
    by_sample = {}
    for entry in produced:
        if entry['sample_registered']:
            by_sample.setdefault(entry['sample'], []).append(entry)
    out = []
    for name in sorted(evgen_names):
        sample = name.strip('/').split('/', 1)[-1]
        out.append({'evgen': '/' + name.strip('/'), 'sample': sample,
                    'outputs': sorted(by_sample.get(sample, []),
                                      key=lambda e: (e['edition'], e['config'],
                                                     e['mixed_in']))})
    return out


def pick(entry):
    """The options of this script that leave a produced entry alone."""
    return (f"--edition {entry['edition']} "
            + (f"--prefix {entry['mixed_in']}" if entry['mixed_in'] else '--plain'))


def narrowed(entries, plain=False, prefix=None, config=None):
    """The produced entries the selection options leave."""
    return [e for e in entries
            if (not plain or not e['mixed_in'])
            and (prefix is None or e['mixed_in'] == prefix.strip('/'))
            and (config is None or e['config'] == config)]


def values_taken(entries):
    """The values the entries take, counted: what a next word can pick."""
    counts = {'edition': {}, 'area and family': {}, 'beam': {}}
    for entry in entries:
        segments = entry['sample'].split('/')
        beam = next((s for s in segments if BEAM_RE.match(s)), '')
        ahead = segments[:segments.index(beam)] if beam else segments[:2]
        for key, value in (('edition', entry.get('edition')),
                           ('area and family', '/'.join(ahead[:3])),
                           ('beam', beam or '(none)')):
            if value is None:
                continue
            counts[key][value] = counts[key].get(value, 0) + 1
    return {key: sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))
            for key, found in counts.items() if found}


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


def print_samples(samples, stage, out):
    for sample in samples:
        print(sample['evgen'], file=out)
        if not sample['outputs']:
            print(f'    no {stage} dataset in Rucio ends in this path', file=out)
        for entry in sample['outputs']:
            tries = (f", {len(entry['datasets'])} datasets ({', '.join(entry['tries'])})"
                     if entry['tries'] else '')
            print(f"    {entry['stage']} {entry['edition']}, {entry['config']}, "
                  + (f"mixed in {entry['mixed_in']}" if entry['mixed_in'] else 'plain')
                  + f"{tries}:  {pick(entry)}", file=out)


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
    found = samples_with_outputs(['/EVGEN/DIS/NC/10x100/minQ2=1', '/EVGEN/DIS/NC/18x275/minQ2=1',
                                  ], group(names, evgen))
    check('outputs of a sample', [(e['edition'], e['mixed_in'], pick(e))
                                  for e in found[0]['outputs']],
          [('26.07.1', '', '--edition 26.07.1 --plain'),
           ('26.07.3', '', '--edition 26.07.3 --plain'),
           ('26.07.3', 'Bkg_1SignalFreq/GoldCt/10um',
            '--edition 26.07.3 --prefix Bkg_1SignalFreq/GoldCt/10um')])
    check('a sample not produced', found[1]['outputs'], [])
    check('values of samples', dict(values_taken(found)['beam']), {'10x100': 1, '18x275': 1})
    check('no edition among samples', 'edition' in values_taken(found), False)
    check('an exact path is the whole name',
          [n for n in ['/EVGEN/DIS/NC/10x100/minQ2=1', '/EVGEN/DIS/NC/10x100/minQ2=10']
           if holds(n, *parse_words(['epic:/EVGEN/DIS/NC/10x100/minQ2=1']))],
          ['/EVGEN/DIS/NC/10x100/minQ2=1'])
    outputs = found[0]['outputs']
    check('narrowed to plain', [e['edition'] for e in narrowed(outputs, plain=True)],
          ['26.07.1', '26.07.3'])
    check('narrowed to a prefix',
          [e['base'] for e in narrowed(outputs, prefix='Bkg_1SignalFreq/GoldCt/10um')],
          ['/RECO/26.07.3/epic_craterlake/Bkg_1SignalFreq/GoldCt/10um/DIS/NC/10x100/minQ2=1'])
    for line in failures:
        print('FAIL', line)
    print(f'selftest: {"FAILED" if failures else "ok"} (17 checks)')
    return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(
        description='Find ePIC production samples in JLab Rucio by words.')
    parser.add_argument('words', nargs='*',
                        help='words a dataset name must hold, in any case; -word leaves '
                             'out the names that hold it')
    parser.add_argument('--stage', choices=STAGES, default='EVGEN',
                        help='the dataset names searched: EVGEN, the samples (default); or '
                             'RECO or FULL, the produced output itself')
    parser.add_argument('--outputs', choices=PRODUCED, default='RECO',
                        help='with an EVGEN search: the produced output listed for each '
                             'sample (default RECO; FULL is the simulation output)')
    parser.add_argument('--edition', metavar='VERSION',
                        help='only this edition of the produced output, such as 26.07.3')
    parser.add_argument('--plain', action='store_true',
                        help='only output with nothing mixed in')
    parser.add_argument('--prefix', help='only output with this mixed in: the part of its '
                                         'name between the configuration and the sample, '
                                         'such as Bkg_.../...')
    parser.add_argument('--config', help='only output on this detector configuration')
    parser.add_argument('--select', metavar='FILE',
                        help='when exactly one dataset family is left, write it as the '
                             'selection delivery_file_list.py takes (--selection)')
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
    if not include and not (args.edition and args.stage in PRODUCED):
        parser.error('give at least one word')

    client = rucio_client()
    out = sys.stdout
    asked = ' '.join(args.words) or '(no words)'
    evgen_names = dataset_names(client, 'EVGEN')
    evgen = {n.strip('/').split('/', 1)[1] for n in evgen_names if '/' in n.strip('/')}
    if args.stage in PRODUCED:
        names = [n for n in dataset_names(client, args.stage, args.edition)
                 if holds(n, include, exclude)]
        entries = narrowed(group(names, evgen), args.plain, args.prefix, args.config)
        left = entries
        print(f'{len(entries)} samples of {args.stage} match {asked}'
              + (f' on edition {args.edition}' if args.edition else '')
              + f', in {len(names)} datasets', file=out)
        if len(entries) > args.limit:
            print(f'More than {args.limit}, so they are not listed. They hold:', file=out)
            print_values(values_taken(entries), out)
            print('Add a word from these, or raise --limit.', file=out)
        else:
            print_entries(entries, out)
    else:
        names = [n for n in evgen_names if holds(n, include, exclude)]
        if len(names) > args.limit and not args.json:
            entries = samples_with_outputs(names, [])
        else:
            entries = samples_with_outputs(
                names, narrowed(group(dataset_names(client, args.outputs, args.edition),
                                      evgen), args.plain, args.prefix, args.config))
        left = [dict(e, evgen=sample['evgen']) for sample in entries
                for e in sample['outputs']]
        print(f'{len(entries)} samples (EVGEN datasets) match {asked}', file=out)
        if len(entries) > args.limit:
            print(f'More than {args.limit}, so they are not listed. They hold:', file=out)
            print_values(values_taken(entries), out)
            print('Add a word from these, or raise --limit.', file=out)
        else:
            print_samples(entries, args.outputs
                          + (f' of edition {args.edition}' if args.edition else ''), out)
            if len(left) > 1:
                print("To pick one: the same words with the options at the end of its "
                      "line, and --select FILE.", file=out)
    if args.select:
        if len(left) != 1:
            raise SystemExit(
                f'--select needs exactly one dataset family and {len(left)} are left'
                + ('; narrow with --edition, --plain or --prefix, or more words'
                   if left else ''))
        import datetime as dt
        chosen = left[0]
        with open(args.select, 'w') as handle:
            json.dump({'made_by': 'find_datasets.py', 'words': args.words,
                       'found_utc': dt.datetime.now(tz=dt.timezone.utc).isoformat(),
                       'evgen': chosen.get('evgen') or (
                           '/EVGEN/' + chosen['sample'] if chosen['sample_registered']
                           else None),
                       'sample': chosen['sample'], 'stage': chosen['stage'],
                       'edition': chosen['edition'], 'config': chosen['config'],
                       'mixed_in': chosen['mixed_in'], 'base': chosen['base'],
                       'datasets': chosen['datasets']}, handle, indent=1)
            handle.write('\n')
        print(f"{args.select}: the selection, {chosen['base']}; pass it to "
              f"delivery_file_list.py --selection", file=out)
    if args.json:
        with open(args.json, 'w') as handle:
            json.dump({'words': args.words, 'stage': args.stage, 'edition': args.edition,
                       'outputs': args.outputs if args.stage == 'EVGEN' else None,
                       'datasets_matched': len(names), 'matches': entries}, handle, indent=1)
            handle.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
