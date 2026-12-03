#!/usr/bin/env python3
"""Find ePIC production samples in JLab Rucio by words.

A sample is a generator-level input, an EVGEN dataset of scope ``epic``
such as ``/EVGEN/DIS/NC/10x275/minQ2=1000``. Its name is what the status
grid shows for a cell and what ``delivery_file_list.py`` takes, with an
edition. The search is over EVGEN dataset names: the ones that hold
every word given are kept. A word is matched anywhere in the name,
whatever its case; a word that starts with ``-`` leaves out the names
that hold it; a word that is a whole path (``/EVGEN/...``) has to be the
whole name.

    find_datasets.py DIS NC 10x275
    find_datasets.py pythia8 18x275 -noRad
    find_datasets.py DIS NC 10x275 minQ2=1000 --select selection.json

When more samples match than ``--limit``, they are not printed. Instead
the values the matches take are counted (physics area and family, beam),
so the next search can add a word.

``--select FILE`` writes the one sample left as a selection, which
``delivery_file_list.py --selection`` takes. This script says nothing
about what a sample was produced into: the edition, and the plain or a
background-mixed output, are chosen there.

It needs read access to JLab Rucio only (the ``eicread`` account that
eic-shell's own Rucio configuration carries). It reads and writes
nothing but ``--select FILE`` and ``--json FILE``.

``--selftest`` runs the matching over built-in names without Rucio.
"""

import argparse
import datetime as dt
import json
import re
import sys

SCOPE = 'epic'
DEFAULT_LIMIT = 30

BEAM_RE = re.compile(r'^\d+(?:\.\d+)?x\d+(?:\.\d+)?$')


def parse_words(words):
    """(words a name must hold, words it must not), in lower case."""
    tokens = [t.split(':', 1)[1] if t.startswith('epic:/') else t
              for w in words for t in str(w).lower().split()]
    include = [t for t in tokens if not t.startswith('-')]
    exclude = [t[1:] for t in tokens if t.startswith('-') and len(t) > 1]
    return include, exclude


def holds(name, include, exclude):
    """A word that is itself a path (/EVGEN/...) has to be the whole
    name; any other is looked for in it."""
    text = '/' + name.lower().strip('/')
    return (all(text == t.rstrip('/') if t.startswith('/') else t in text for t in include)
            and not any(t in text for t in exclude))


def values_taken(names):
    """The values the sample names take, counted: what a next word can pick."""
    counts = {'area and family': {}, 'beam': {}}
    for name in names:
        segments = name.strip('/').split('/')[1:]
        beam = next((s for s in segments if BEAM_RE.match(s)), '')
        ahead = segments[:segments.index(beam)] if beam else segments[:2]
        for key, value in (('area and family', '/'.join(ahead[:3])),
                           ('beam', beam or '(none)')):
            counts[key][value] = counts[key].get(value, 0) + 1
    return {key: sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))
            for key, found in counts.items()}


def rucio_client():
    try:
        from rucio.client import Client
    except ImportError:
        raise SystemExit(
            'the rucio client is not installed here: run this inside eic-shell, '
            'whose own Rucio configuration reads JLab Rucio as eicread')
    return Client()


def sample_names(client):
    found = client.list_dids(SCOPE, {'name': '/EVGEN/*'}, did_type='dataset')
    return sorted({'/' + (n if isinstance(n, str) else n.get('name')).strip('/')
                   for n in found})


def selftest():
    names = ['/EVGEN/DIS/NC/10x100/minQ2=1', '/EVGEN/DIS/NC/10x100/minQ2=10',
             '/EVGEN/DIS/NC/18x275/minQ2=1000',
             '/EVGEN/DIS/pythia8.316-1.0/NC/noRad/ep/10x100/q2_1to10',
             '/EVGEN/EXCLUSIVE/DEMP/DEMPgen-1.2.4/10x100/pi+',
             '/EVGEN/BACKGROUNDS/BEAMGAS/proton/pythia8.306-1.0/275GeV']
    failures = []

    def check(label, got, want):
        if got != want:
            failures.append(f'{label}: got {got!r}, want {want!r}')

    def found(*words):
        return [n for n in names if holds(n, *parse_words(words))]

    check('words', parse_words(['dis nc', '10X100', '-norad']),
          (['dis', 'nc', '10x100'], ['norad']))
    check('every word, any case', found('dis NC', '10X100'), names[0:2] + names[3:4])
    check('a word left out', found('DIS', 'NC', '10x100', '-pythia8'), names[0:2])
    check('a substring matches more than one', found('minQ2=1'), names[0:3])
    check('an exact path is the whole name', found('/EVGEN/DIS/NC/10x100/minQ2=1'), names[0:1])
    check('an exact path with its scope', found('epic:/EVGEN/DIS/NC/10x100/minQ2=1'),
          names[0:1])
    check('nothing', found('nosuchword'), [])
    taken = values_taken(names)
    check('beams', dict(taken['beam']), {'10x100': 4, '18x275': 1, '(none)': 1})
    check('families', dict(taken['area and family']),
          {'DIS/NC': 3, 'DIS/pythia8.316-1.0/NC': 1, 'EXCLUSIVE/DEMP/DEMPgen-1.2.4': 1,
           'BACKGROUNDS/BEAMGAS': 1})
    for line in failures:
        print('FAIL', line)
    print(f'selftest: {"FAILED" if failures else "ok"} (9 checks)')
    return 1 if failures else 0


def main():
    parser = argparse.ArgumentParser(
        description='Find ePIC production samples in JLab Rucio by words.')
    parser.add_argument('words', nargs='*',
                        help='words a sample name must hold, in any case; -word leaves '
                             'out the names that hold it; a whole /EVGEN/ path is the '
                             'whole name')
    parser.add_argument('--select', metavar='FILE',
                        help='when exactly one sample is left, write it as the selection '
                             'delivery_file_list.py takes (--selection)')
    parser.add_argument('--limit', type=int, default=DEFAULT_LIMIT,
                        help=f'print the matches only when there are this many or fewer '
                             f'(default {DEFAULT_LIMIT}); otherwise print what they hold')
    parser.add_argument('--json', metavar='FILE',
                        help='write every match as JSON, whatever --limit says')
    parser.add_argument('--selftest', action='store_true')
    # A word to leave out starts with one dash (-noRad), which the parser
    # would take for an option of its own.
    args, rest = parser.parse_known_args()
    unknown = [w for w in rest if w.startswith('--') or not w.startswith('-')]
    if unknown:
        parser.error('unrecognized arguments: ' + ' '.join(unknown))
    args.words = args.words + rest

    if args.selftest:
        return selftest()
    include, exclude = parse_words(args.words)
    if not include:
        parser.error('give at least one word')

    names = [n for n in sample_names(rucio_client()) if holds(n, include, exclude)]
    out = sys.stdout
    print(f"{len(names)} samples (EVGEN datasets) match {' '.join(args.words)}", file=out)
    if len(names) > args.limit:
        print(f'More than {args.limit}, so they are not listed. They hold:', file=out)
        for key, found in values_taken(names).items():
            shown = ', '.join(f'{value} ({n})' for value, n in found[:12])
            more = f', and {len(found) - 12} more' if len(found) > 12 else ''
            print(f'  {key}: {shown}{more}', file=out)
        print('Add a word from these, or raise --limit.', file=out)
    else:
        for name in names:
            print(name, file=out)
    if args.json:
        with open(args.json, 'w') as handle:
            json.dump({'words': args.words, 'samples': names}, handle, indent=1)
            handle.write('\n')
    if args.select:
        if len(names) != 1:
            raise SystemExit(f'--select needs exactly one sample and {len(names)} match'
                             + ('; add a word, or give the whole path of one' if names else ''))
        with open(args.select, 'w') as handle:
            json.dump({'made_by': 'find_datasets.py', 'words': args.words,
                       'found_utc': dt.datetime.now(tz=dt.timezone.utc).isoformat(),
                       'evgen': names[0]}, handle, indent=1)
            handle.write('\n')
        print(f'{args.select}: the selection, {names[0]}; pass it to '
              f'delivery_file_list.py --selection with --edition', file=out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
