#!/usr/bin/env python3
"""Find ePIC production samples in JLab Rucio by words.

A sample is named by the path of its generator-level input, such as
``/EVGEN/DIS/NC/10x275/minQ2=1000``. That name is what the status grid
shows for a cell and what ``delivery_file_list.py`` takes, with an
edition. The search is over sample names: the ones that hold every word
given are kept.

Most samples are EVGEN datasets of scope ``epic`` in Rucio. Some are
not: a single-particle sample has no generator file, and some generator
inputs were never registered. Those are known only by what was produced
from them, ``/RECO/<edition>/<configuration>/[<prefix>/]<sample path>``,
so the RECO dataset names are read too and the sample path taken from
each, from its physics area (``SINGLE``, ``DIS``, ...) on. Such a sample
is listed under the same kind of name, ``/EVGEN/<sample path>``, and
marked. A word is matched anywhere in the name,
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
UNREGISTERED = 'no EVGEN dataset; named from its produced output'

TRY_SEGMENT_RE = re.compile(r'^try\d+$')
# Areas that also lead an output prefix (Test/<date>/...), so never the
# start of a sample path read from a produced name.
PREFIX_AREAS = ('Test',)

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


def samples_from_produced(produced, registered):
    """The sample names that only produced datasets show: for each
    produced name, the path from its first physics area on, try segments
    left out, as ``/EVGEN/<path>``; without the ones that are registered
    EVGEN datasets, or whose name ends in one (a prefixed output of a
    registered sample). The areas are those the registered samples use,
    and SINGLE."""
    paths = {n.strip('/').split('/', 1)[1] for n in registered if '/' in n.strip('/')}
    areas = ({p.split('/', 1)[0] for p in paths} | {'SINGLE'}) - set(PREFIX_AREAS)
    found = set()
    for name in produced:
        rest = [s for s in name.strip('/').split('/')[3:] if not TRY_SEGMENT_RE.match(s)]
        if any('/'.join(rest[i:]) in paths for i in range(len(rest))):
            continue
        at = next((i for i, s in enumerate(rest) if s in areas), None)
        if at is not None:
            found.add('/EVGEN/' + '/'.join(rest[at:]))
    return sorted(found)


def rucio_client():
    try:
        from rucio.client import Client
    except ImportError:
        raise SystemExit(
            'the rucio client is not installed here: run this inside eic-shell, '
            'whose own Rucio configuration reads JLab Rucio as eicread')
    return Client()


def dataset_names(client, root):
    found = client.list_dids(SCOPE, {'name': f'/{root}/*'}, did_type='dataset')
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
    produced = ['/RECO/26.07.3/epic_craterlake/DIS/NC/10x100/minQ2=1',
                '/RECO/26.07.3/epic_craterlake/try2/DIS/NC/10x100/minQ2=1',
                '/RECO/26.07.3/epic_craterlake/Bkg_1S/GoldCt/10um/DIS/NC/10x100/minQ2=1',
                '/RECO/main/epic_craterlake/Test/2025-11-24/Bkg_1S/DIS/NC/10x100/minQ2=1',
                '/RECO/26.07.3/epic_craterlake/SINGLE/e-/10GeV/3to50deg',
                '/RECO/26.07.1/epic_craterlake/try3/SINGLE/e-/10GeV/3to50deg',
                '/RECO/26.07.3/epic_craterlake/Bkg_1S/DIS/BeAGLE1.03/eAu/10x100/q2_1to10',
                '/RECO/main/epic_craterlake/Test/2025-11-24/DIS/CC/18x275/minQ2=100',
                '/RECO/26.07.3/epic_craterlake/Unknown/thing']
    check('samples only produced names show', samples_from_produced(produced, names),
          ['/EVGEN/DIS/BeAGLE1.03/eAu/10x100/q2_1to10', '/EVGEN/DIS/CC/18x275/minQ2=100',
           '/EVGEN/SINGLE/e-/10GeV/3to50deg'])
    for line in failures:
        print('FAIL', line)
    print(f'selftest: {"FAILED" if failures else "ok"} (10 checks)')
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

    client = rucio_client()
    registered = dataset_names(client, 'EVGEN')
    unregistered = set(samples_from_produced(dataset_names(client, 'RECO'), registered))
    names = [n for n in sorted(set(registered) | unregistered) if holds(n, include, exclude)]
    marked = [n for n in names if n in unregistered]
    out = sys.stdout
    print(f"{len(names)} samples match {' '.join(args.words)}"
          + (f': {len(names) - len(marked)} EVGEN datasets, {len(marked)} with '
             f'{UNREGISTERED}' if marked else ' (EVGEN datasets)'), file=out)
    if len(names) > args.limit:
        print(f'More than {args.limit}, so they are not listed. They hold:', file=out)
        for key, found in values_taken(names).items():
            shown = ', '.join(f'{value} ({n})' for value, n in found[:12])
            more = f', and {len(found) - 12} more' if len(found) > 12 else ''
            print(f'  {key}: {shown}{more}', file=out)
        print('Add a word from these, or raise --limit.', file=out)
    else:
        for name in names:
            print(name + (f'   ({UNREGISTERED})' if name in unregistered else ''), file=out)
    if args.json:
        with open(args.json, 'w') as handle:
            json.dump({'words': args.words,
                       'samples': [{'evgen': n, 'registered': n not in unregistered}
                                   for n in names]}, handle, indent=1)
            handle.write('\n')
    if args.select:
        if len(names) != 1:
            raise SystemExit(f'--select needs exactly one sample and {len(names)} match'
                             + ('; add a word, or give the whole path of one' if names else ''))
        with open(args.select, 'w') as handle:
            json.dump({'made_by': 'find_datasets.py', 'words': args.words,
                       'found_utc': dt.datetime.now(tz=dt.timezone.utc).isoformat(),
                       'evgen': names[0], 'registered': names[0] not in unregistered},
                      handle, indent=1)
            handle.write('\n')
        print(f'{args.select}: the selection, {names[0]}; pass it to '
              f'delivery_file_list.py --selection with --edition', file=out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
