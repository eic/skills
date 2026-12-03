#!/usr/bin/env python3
"""The file list the ePIC delivery rebuild would write for one dataset.

Given one RECO or FULL dataset of JLab Rucio scope ``epic``, this lists
the dataset and its try siblings (``.../tryN/...``), and gives every
attached file the standing the nightly delivery rebuild gives it:

    counted        in the delivered count
    superseded     another copy of its manifest row stands for it
    after_record   registered on the build day; counted from the next build

``--exclude FILE`` leaves out files the user names (standing ``excluded``),
for what a file list cannot see, such as a try whose events a later try
simulated again under other file names. ``--target N`` compares the
counted events with the sample's expected events.

It needs read access to JLab Rucio only (the ``eicread`` account that
eic-shell's own Rucio configuration carries). It reads; it writes
nothing but its own output files.

The rule is a copy of BNLNPPS/swf-epicprod, and has to follow it:

    pcs/commands.py                          reco_row_try, try_number
    swf_epicprod/analytics/delivery_daily.py count_each_row_once, collect_files
    swf_epicprod/analytics/delivery_basis.py standing
    pcs/services.py                          fetch_jlab_rucio_root_urls

Two inputs of the rebuild are not public, and are replaced here:

- which datasets a production task maps (the PCS task records): every
  dataset found is taken as mapped;
- which files have measured events (a store on the production host): a
  file is measured when its Rucio DID carries ``events``, which the
  production payload has written since 2026-09-06.

``--selftest`` runs the rule over built-in cases without Rucio.
"""

import argparse
import csv
import datetime as dt
import re
import sys
from zoneinfo import ZoneInfo

SCOPE = 'epic'
ROOTS = ('RECO', 'FULL', 'SIMU')
ET = ZoneInfo('America/New_York')
# The rebuild's inventory search starts here (delivery_daily.SEARCH_EPOCH).
SEARCH_EPOCH = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
BULK_CHUNK = 500
REPLICA_BATCH = 1000
ROOT_URL_RSES = ('BNL-XRD', 'EIC-XRD')
COUNTED, SUPERSEDED, AFTER_RECORD = 'counted', 'superseded', 'after_record'
# Not a standing of the rebuild: a file the user's own list leaves out.
EXCLUDED = 'excluded'

# ---- copied from pcs/commands.py ------------------------------------

RECO_LFN_TAIL_RE = re.compile(r'\.(\d{4,})(?:\.p\w+)?\.eicrecon\.edm4eic\.root$')
TRY_SEGMENT_RE = re.compile(r'^try\d+$')


def try_number(segment):
    return int(segment[len('try'):]) if TRY_SEGMENT_RE.match(segment or '') else 1


def reco_row_try(name, prefix=''):
    """(row key, try number) of a RECO file, or (None, None)."""
    m = RECO_LFN_TAIL_RE.search(name)
    if not m:
        return None, None
    parts = [p for p in name[:m.start()].split('/') if p]
    if len(parts) < 4 or parts[0] != 'RECO':
        return None, None
    below = parts[3:]
    lead = [p for p in str(prefix or '').split('/') if p]
    if lead and below[:len(lead)] == lead:
        below = below[len(lead):]
    number = try_number(below[0]) if below else 1
    if below and TRY_SEGMENT_RE.match(below[0]):
        below = below[1:]
    if not below:
        return None, None
    return (parts[1], parts[2], '/'.join(below[:-1]), below[-1], m.group(1)), number


# ---- copied from swf_epicprod/analytics/delivery_daily.py ------------

def count_each_row_once(records, prefixes=None, *, mapped=None, before=None,
                        measured=None):
    """Each manifest row once: ranked by (mapped, measured, try,
    registration, name), the highest standing. ``records`` are (name,
    family, registered, bytes). Returns the kept records and
    {location: copies left out}."""
    prefixes = prefixes or {}

    def row_try(record):
        if before is not None and record[2] >= before:
            return None, None
        location = '/'.join(record[0].split('/')[:-1]).strip('/')
        return reco_row_try(record[0], prefixes.get(location, ''))

    def is_mapped(record):
        return (mapped is None
                or '/'.join(record[0].split('/')[:-1]).strip('/') in mapped)

    def is_measured(record):
        return measured is None or record[0] in measured

    keyed = [row_try(record) for record in records]
    latest = {}
    for record, (key, number) in zip(records, keyed):
        if key is None:
            continue
        rank = (is_mapped(record), is_measured(record), number,
                record[2], record[0])
        held = latest.get(key)
        if held is None or rank > held[0]:
            latest[key] = (rank, record)
    kept, duplicates = [], {}
    for record, (key, _number) in zip(records, keyed):
        if key is None or latest[key][1] is record:
            kept.append(record)
            continue
        location = '/'.join(record[0].split('/')[:-1])
        duplicates[location] = duplicates.get(location, 0) + 1
    return kept, duplicates


# ---- the dataset and its siblings ------------------------------------

def split_dataset(dataset):
    """(root, version, config, prefix or None, tail) of a dataset path.
    With a try segment in the path the prefix is what lies between the
    configuration and it; without one the prefix is not known (None)."""
    path = dataset.split(':', 1)[-1].strip('/')
    parts = path.split('/')
    if len(parts) < 4 or parts[0] not in ROOTS:
        raise SystemExit(
            f'{dataset!r} is not a dataset path of the form '
            f'/RECO/<version>/<config>/<...> or /FULL/<version>/<config>/<...>')
    rest = parts[3:]
    for i, segment in enumerate(rest):
        if TRY_SEGMENT_RE.match(segment):
            return parts[0], parts[1], parts[2], '/'.join(rest[:i]), '/'.join(rest[i + 1:])
    return parts[0], parts[1], parts[2], None, '/'.join(rest)


def without_try(path):
    """(the path with its first try segment taken out, what lies between
    the configuration and that segment), or (path, None) without one."""
    parts = path.strip('/').split('/')
    for i, segment in enumerate(parts[3:], start=3):
        if TRY_SEGMENT_RE.match(segment):
            return '/'.join(parts[:i] + parts[i + 1:]), '/'.join(parts[3:i])
    return '/'.join(parts), None


def family_of(dataset, names, prefix_given=None):
    """The base dataset, the datasets of its family among ``names``, and
    the output prefix. The family is the base and every dataset that is
    the base with one try segment put in."""
    path = dataset.split(':', 1)[-1].strip('/')
    base, prefix = without_try(path)
    family, prefixes = [], set()
    for name in sorted({n.strip('/') for n in names} | {path, base}):
        other, lead = without_try(name)
        if other != base:
            continue
        family.append(name)
        if lead is not None:
            prefixes.add(lead)
    if prefix is not None:
        prefixes.add(prefix)
    if prefix_given is not None:
        prefixes = {prefix_given.strip('/')}
    if len(prefixes) > 1:
        raise SystemExit(
            f'the try segment sits at different depths in this family '
            f'({sorted(prefixes)}); name the output prefix with --prefix')
    return base, family, (prefixes.pop() if prefixes else '')


# ---- the standing of each file ---------------------------------------

def read_exclusions(path):
    """The files a user's exclusion list names: one a line, as a root://
    address, a DID or a bare file name; ``#`` starts a comment. An
    address or DID names one file, by its path from /RECO or /SIMU on.
    A bare name names that file in every try, since a rerun writes the
    same file name under its own try."""
    names = set()
    with open(path) as handle:
        for line in handle:
            line = line.split('#', 1)[0].strip()
            if not line:
                continue
            for root in ROOTS:
                at = line.find(f'/{root}/')
                if at >= 0:
                    names.add(line[at:])
                    break
            else:
                names.add(line.rsplit('/', 1)[-1])
    return names


def is_excluded(name, excluded):
    return name in excluded or name.rsplit('/', 1)[-1] in excluded


def stand(files, prefix, today, excluded=()):
    """``files`` are dicts with name, registered (aware datetime), bytes,
    events. Returns them with ``location``, ``day`` and ``standing``, in
    the order the delivery page lists them. A file whose name is in
    ``excluded`` takes no part in the rule and stands as ``excluded``."""
    left_out = [f for f in files if is_excluded(f['name'], excluded)]
    files = [f for f in files if not is_excluded(f['name'], excluded)]
    before = dt.datetime(today.year, today.month, today.day, tzinfo=ET)
    through_day = (today - dt.timedelta(days=1)).isoformat()
    records = [(f['name'], '', f['registered'], f['bytes']) for f in files]
    prefixes = {}
    if prefix:
        for f in files:
            location = '/'.join(f['name'].split('/')[:-1]).strip('/')
            prefixes[location] = prefix
    kept, _ = count_each_row_once(
        records, prefixes, mapped=None, before=before,
        measured={f['name'] for f in files if f['events'] is not None})
    standing_rows = {id(record) for record in kept}
    out = []
    for f, record in zip(files, records):
        day = f['registered'].astimezone(ET).date().isoformat()
        if id(record) not in standing_rows:
            standing = SUPERSEDED
        elif day > through_day:
            standing = AFTER_RECORD
        else:
            standing = COUNTED
        out.append(dict(f, location='/'.join(f['name'].split('/')[:-1]),
                        day=day, standing=standing))
    for f in left_out:
        out.append(dict(f, location='/'.join(f['name'].split('/')[:-1]),
                        day=f['registered'].astimezone(ET).date().isoformat(),
                        standing=EXCLUDED))
    out.sort(key=lambda r: (r['standing'] != COUNTED, r['location'], r['name']))
    return out


# ---- JLab Rucio -------------------------------------------------------

def as_utc(value):
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    return dt.datetime.strptime(str(value), '%a, %d %b %Y %H:%M:%S %Z').replace(
        tzinfo=dt.timezone.utc)


def rucio_client():
    try:
        from rucio.client import Client
    except ImportError:
        raise SystemExit(
            'the rucio client is not installed here: run this inside eic-shell, '
            'whose own Rucio configuration reads JLab Rucio as eicread')
    return Client()


def sibling_names(client, root, version, config):
    """Every dataset of the configuration with a try segment in its name."""
    found = client.list_dids(
        SCOPE, {'name': f'/{root}/{version}/{config}/*try*'}, did_type='dataset')
    return [n if isinstance(n, str) else n.get('name') for n in found]


def datasets_of_evgen(client, evgen, edition, stage='RECO', config=None):
    """The base datasets of ``stage`` an EVGEN path was produced into on
    one edition: ``/<stage>/<edition>/<config>/[<prefix>/]<path below
    /EVGEN>``, whatever the configuration and output prefix. The status
    grid names a sample by its EVGEN path (the cell's hover text) and the
    edition its count is on (the small text in the cell)."""
    tail = evgen.split(':', 1)[-1].strip('/')
    if tail.split('/', 1)[0] != 'EVGEN' or '/' not in tail:
        raise SystemExit(f'{evgen!r} is not an EVGEN path')
    tail = tail.split('/', 1)[1]
    found = client.list_dids(
        SCOPE, {'name': f'/{stage}/{edition}/{config or "*"}/*{tail}'},
        did_type='dataset')
    names = sorted(n if isinstance(n, str) else n.get('name') for n in found)
    return [n for n in names
            if n.strip('/').endswith('/' + tail)
            and not any(TRY_SEGMENT_RE.match(s) for s in n.strip('/').split('/')[3:])]


def editions_of_evgen(client, evgen, stage='RECO'):
    """What an EVGEN path was produced into, on every edition: one line
    per base dataset, with the options that pick it."""
    tail = evgen.split(':', 1)[-1].strip('/').split('/', 1)[1]
    found = client.list_dids(SCOPE, {'name': f'/{stage}/*{tail}'}, did_type='dataset')
    lines = set()
    for name in (n if isinstance(n, str) else n.get('name') for n in found):
        parts = name.strip('/').split('/')
        rest = [s for s in parts[3:] if not TRY_SEGMENT_RE.match(s)]
        if '/'.join(rest[-len(tail.split('/')):]) != tail:
            continue
        lead = '/'.join(rest[:-len(tail.split('/'))])
        lines.add((parts[1], parts[2], lead))
    return [f'--edition {edition} ' + (f'--prefix {lead}' if lead else '--plain')
            + f'   ({config})' for edition, config, lead in sorted(lines)]


def inventory(client, datasets, log):
    """The files attached to each dataset under the dataset's own path,
    with their registration time, size and events."""
    from rucio.common.exception import DataIdentifierNotFound

    files, present = [], []
    for dataset in datasets:
        name = '/' + dataset.strip('/')
        try:
            attached = sorted({row['name'] for row in client.list_files(SCOPE, name)})
        except DataIdentifierNotFound:
            log(f'WARNING: {name} is no dataset in JLab Rucio; skipped')
            continue
        present.append(name)
        # The rebuild finds a file by its name under the roots and keeps
        # it when its own directory's dataset holds it.
        own = [n for n in attached if '/'.join(n.split('/')[:-1]) == name]
        if len(own) != len(attached):
            log(f'  {name}: {len(attached) - len(own)} attached files named '
                f'outside the dataset path are left out, as the rebuild leaves them')
        for start in range(0, len(own), BULK_CHUNK):
            chunk = own[start:start + BULK_CHUNK]
            for row in client.get_metadata_bulk(
                    [{'scope': SCOPE, 'name': n} for n in chunk]):
                created = row.get('created_at')
                if not (row.get('name') and created):
                    continue
                registered = as_utc(created)
                if registered <= SEARCH_EPOCH:
                    continue
                files.append({'name': row['name'], 'registered': registered,
                              'bytes': int(row.get('bytes') or 0),
                              'events': row.get('events')})
        log(f'  {name}: {len(own)} files attached')
    return files, present


def root_urls(client, names):
    """{name: (rse, root:// address)}: the first of ROOT_URL_RSES with an
    available replica."""
    rank = {rse: i for i, rse in enumerate(ROOT_URL_RSES)}
    found = {}
    for start in range(0, len(names), REPLICA_BATCH):
        batch = names[start:start + REPLICA_BATCH]
        for r in client.list_replicas(
                [{'scope': SCOPE, 'name': n} for n in batch],
                schemes=['root'], rse_expression='|'.join(ROOT_URL_RSES)):
            states = r.get('states') or {}
            choices = [(rank[rse], rse, pfns[0])
                       for rse, pfns in (r.get('rses') or {}).items()
                       if rse in rank and pfns
                       and states.get(rse, 'AVAILABLE') == 'AVAILABLE']
            if choices:
                _, rse, url = min(choices)
                found[r['name']] = (rse, url)
    return found


# An Event Service close: <stem>.<PanDA job id>.<close>[d].eicrecon.edm4eic.root.
# One file per job, not per manifest row.
ES_CLOSE_RE = re.compile(r'\.\d{6,}\.\d{4}d?\.eicrecon\.edm4eic\.root$')


def event_service_files(rows):
    return sum(1 for r in rows if ES_CLOSE_RE.search(r['name']))


# ---- output ------------------------------------------------------------

def summarize(rows, log):
    by_location = {}
    for r in rows:
        slot = by_location.setdefault(r['location'], {
            COUNTED: 0, SUPERSEDED: 0, AFTER_RECORD: 0, EXCLUDED: 0,
            'events': 0, 'unmeasured': 0})
        slot[r['standing']] += 1
        if r['standing'] == COUNTED:
            if r['events'] is None:
                slot['unmeasured'] += 1
            else:
                slot['events'] += int(r['events'])
    total = {COUNTED: 0, SUPERSEDED: 0, AFTER_RECORD: 0, EXCLUDED: 0,
             'events': 0, 'unmeasured': 0}
    shown = any(r['standing'] == EXCLUDED for r in rows)

    def left(slot):
        return f' {slot[EXCLUDED]:>8}' if shown else ''
    log(f'{"counted":>9} {"superseded":>10} {"after":>6}'
        + (f' {"excluded":>8}' if shown else '')
        + f' {"events":>12} {"no events":>9}  dataset')
    for location in sorted(by_location):
        slot = by_location[location]
        for key in total:
            total[key] += slot[key]
        log(f'{slot[COUNTED]:>9} {slot[SUPERSEDED]:>10} {slot[AFTER_RECORD]:>6}'
            f'{left(slot)} {slot["events"]:>12} {slot["unmeasured"]:>9}  {location}')
    log(f'{total[COUNTED]:>9} {total[SUPERSEDED]:>10} {total[AFTER_RECORD]:>6}'
        f'{left(total)} {total["events"]:>12} {total["unmeasured"]:>9}  total')
    return total


def against_target(total, target):
    """One line comparing the counted events with the sample's target."""
    events, floor = total['events'], total['unmeasured']
    note = (f'; {floor} counted files have no event count, so the counted events are '
            f'a lower bound' if floor else '')
    if events > target:
        return (f'WARNING: counted events {events} are {events - target} over the target '
                f'{target}. Some events are counted twice: look for a try whose events a '
                f'later try simulated again, and leave its files out with --exclude{note}')
    if events < target:
        return f'counted events {events} are {target - events} short of the target {target}{note}'
    return f'counted events {events} equal the target {target}{note}'


def datasets_matching_excess(rows, target, limit=20):
    """Every set of whole datasets whose counted events equal the excess
    of the counted events over ``target``: leaving such a set out brings
    the count to the target exactly. Arithmetic only: it shows which
    datasets could be the repeats, not that they are. Returns (excess,
    [tuple of dataset paths, ...]); None for the sets when there are
    more than ``limit`` datasets to combine."""
    import itertools

    events = {}
    for r in rows:
        if r['standing'] == COUNTED and r['events'] is not None:
            events[r['location']] = events.get(r['location'], 0) + int(r['events'])
    excess = sum(events.values()) - target
    if excess <= 0:
        return excess, []
    names = sorted(n for n, e in events.items() if 0 < e <= excess)
    if len(names) > limit:
        return excess, None
    found = [combo for size in range(1, len(names) + 1)
             for combo in itertools.combinations(names, size)
             if sum(events[n] for n in combo) == excess]
    return excess, found


def suggest_exclusions(rows, target, log, path=None):
    """Say which whole datasets, left out, would bring the count to the
    target; with ``path`` and exactly one such set, write its counted
    files as an exclusion list for the user to confirm."""
    excess, found = datasets_matching_excess(rows, target)
    if excess <= 0:
        return
    if found is None:
        log('suggestion: too many datasets to search for a set that holds the excess')
        return
    if not found:
        log(f'suggestion: none. No set of whole datasets holds exactly {excess} counted '
            f'events, so the repeats are not whole tries; finding them needs the event IDs '
            f'in the files or the production task records')
        return
    one = len(found) == 1
    log(f'suggestion: {"one set" if one else str(len(found)) + " different sets"} of whole '
        f'datasets hold{"s" if one else ""} exactly the {excess} events over the target:')
    for combo in found[:10]:
        log('  ' + '  +  '.join(combo))
    if len(found) > 10:
        log(f'  ... and {len(found) - 10} more')
    log('  This is arithmetic, not proof that these files are the repeats. Confirm with '
        'whoever knows the production tasks before excluding them.'
        + ('' if one else ' With more than one set, the numbers alone do not say which.'))
    if path and one:
        with open(path, 'w') as handle:
            handle.write(f'# SUGGESTION, to be confirmed: the counted files of the datasets '
                         f'that hold exactly the {excess} events over the target {target}\n')
            for r in rows:
                if r['standing'] == COUNTED and r['location'] in found[0]:
                    handle.write(f'{SCOPE}:{r["name"]}\n')
        log(f'  {path}: these files as an exclusion list; after confirmation, run again '
            f'with --exclude {path}')
    elif path:
        log(f'  {path} not written: there is not exactly one set')


def write_csv(rows, handle, urls=None):
    out = csv.writer(handle)
    out.writerow(['file_did', 'dataset_did', 'registered', 'bytes', 'events', 'standing']
                 + (['rse', 'root_url'] if urls is not None else []))
    for r in rows:
        out.writerow([f'{SCOPE}:{r["name"]}', f'{SCOPE}:{r["location"]}',
                      r['registered'].isoformat(), r['bytes'],
                      '' if r['events'] is None else r['events'], r['standing']]
                     + (list(urls.get(r['name'], ('', ''))) if urls is not None else []))


# ---- self test ---------------------------------------------------------

def selftest():
    base = '/RECO/26.07.1/epic_craterlake/EXCLUSIVE/UPSILON/1S/9x275/hiDiv'
    try2 = '/RECO/26.07.1/epic_craterlake/try2/EXCLUSIVE/UPSILON/1S/9x275/hiDiv'
    try10 = '/RECO/26.07.1/epic_craterlake/try10/EXCLUSIVE/UPSILON/1S/9x275/hiDiv'
    pre = '/RECO/26.07.1/epic_craterlake/Bkg_x/GoldCt/DIS/NC/10x100'
    pre2 = '/RECO/26.07.1/epic_craterlake/Bkg_x/GoldCt/try2/DIS/NC/10x100'
    today = dt.date(2026, 11, 23)

    def f(location, chunk, day, hour=15, events=100, mark=''):
        return {'name': f'{location}/u_run000.{chunk:04d}{mark}.eicrecon.edm4eic.root',
                'registered': dt.datetime(2026, 11, day, hour, tzinfo=dt.timezone.utc),
                'bytes': 10, 'events': events}

    def standings_of(rows):
        return {(r['location'], r['name'].split('.')[-4] if not r['name'].count('.p')
                 else 'p'): r['standing'] for r in rows}

    def standings(files, prefix=''):
        return standings_of(stand(files, prefix, today))

    def check(label, got, want):
        if got != want:
            raise SystemExit(f'selftest FAILED: {label}\n  got  {got}\n  want {want}')

    check('latest try stands, by number',
          standings([f(base, 1, 20), f(try2, 1, 21), f(try10, 1, 21), f(base, 2, 20)]),
          {(base, '0001'): SUPERSEDED, (try2, '0001'): SUPERSEDED,
           (try10, '0001'): COUNTED, (base, '0002'): COUNTED})
    check('a copy of the build day supersedes nothing and is after the record',
          standings([f(base, 1, 20), f(try2, 1, 23)]),
          {(base, '0001'): COUNTED, (try2, '0001'): AFTER_RECORD})
    check('the build day starts at Eastern midnight',
          standings([f(base, 1, 20), f(try2, 1, 23, hour=2)]),
          {(base, '0001'): SUPERSEDED, (try2, '0001'): COUNTED})
    check('an unmeasured copy never stands over a measured one',
          standings([f(base, 1, 20), f(try2, 1, 21, events=None)]),
          {(base, '0001'): COUNTED, (try2, '0001'): SUPERSEDED})
    check('the try decides among unmeasured copies',
          standings([f(base, 1, 20, events=None), f(try2, 1, 21, events=None)]),
          {(base, '0001'): SUPERSEDED, (try2, '0001'): COUNTED})
    check('two copies in one try: the later registration stands',
          standings([f(try2, 1, 20), f(try2, 1, 21, mark='.p4614093')]),
          {(try2, '0001'): SUPERSEDED, (try2, 'p'): COUNTED})
    check('a prefixed task keys its tries together',
          standings([f(pre, 1, 20), f(pre2, 1, 21)], 'Bkg_x/GoldCt'),
          {(pre, '0001'): SUPERSEDED, (pre2, '0001'): COUNTED})
    simu = '/SIMU/26.07.1/epic_craterlake/DIS/NC/10x100'
    simu2 = '/SIMU/26.07.1/epic_craterlake/try2/DIS/NC/10x100'
    rows = stand([{'name': f'{loc}/d.0001.edm4hep.root', 'bytes': 1, 'events': None,
                   'registered': dt.datetime(2026, 11, 20, tzinfo=dt.timezone.utc)}
                  for loc in (simu, simu2)], '', today)
    check('files that are not RECO outputs all count',
          [r['standing'] for r in rows], [COUNTED, COUNTED])
    check('family of a base path, prefix read from the siblings',
          family_of(pre, [pre2, try2, base]),
          (pre.strip('/'), [pre2.strip('/'), pre.strip('/')][::-1], 'Bkg_x/GoldCt'))
    check('family of a try path',
          family_of(try2, [try2, try10, pre2]),
          (base.strip('/'), sorted([base.strip('/'), try10.strip('/'), try2.strip('/')]), ''))
    es = [{'name': f'{base}/s_run001.ab.6314064.0001.eicrecon.edm4eic.root'},
          {'name': f'{base}/s_run001.ab.6314064.0002d.eicrecon.edm4eic.root'},
          {'name': f'{base}/u_run000.0001.eicrecon.edm4eic.root'},
          {'name': f'{base}/u_run000.0001.p4614093.eicrecon.edm4eic.root'}]
    check('Event Service closes are recognised by name', event_service_files(es), 2)
    files = [f(base, 1, 20), f(try2, 1, 21), f(base, 2, 20)]
    check('an excluded file takes no part: the copy it would supersede counts',
          standings_of(stand(files, '', today, {files[1]['name']})),
          {(base, '0001'): COUNTED, (try2, '0001'): EXCLUDED, (base, '0002'): COUNTED})
    check('a bare name leaves the file out in every try',
          standings_of(stand(files, '', today, {files[1]['name'].rsplit('/', 1)[-1]})),
          {(base, '0001'): EXCLUDED, (try2, '0001'): EXCLUDED, (base, '0002'): COUNTED})
    import os
    import tempfile
    with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as handle:
        handle.write('# note\nroot://host:1095//eic/EPIC//RECO/x/a.0001.eicrecon.edm4eic.root\n'
                     'epic:/RECO/x/b.0002.eicrecon.edm4eic.root  # why\n\nc.root\n')
    check('exclusion list: addresses, DIDs, names and comments',
          read_exclusions(handle.name),
          {'/RECO/x/a.0001.eicrecon.edm4eic.root', '/RECO/x/b.0002.eicrecon.edm4eic.root',
           'c.root'})
    os.remove(handle.name)
    check('over the target warns', against_target({'events': 110, 'unmeasured': 0}, 100)[:7],
          'WARNING')
    check('at the target', against_target({'events': 100, 'unmeasured': 0}, 100),
          'counted events 100 equal the target 100')
    def e(location, chunk, events):
        return {'name': f'{location}/s.ab.{6000000 + chunk}.0001.eicrecon.edm4eic.root',
                'location': location, 'standing': COUNTED, 'events': events}
    rows = [e(base, 1, 70), e(base, 2, 30), e(try2, 3, 900), e(try10, 4, 60), e(try10, 5, 50)]
    check('one dataset holds the excess', datasets_matching_excess(rows, 1010), (100, [(base,)]))
    check('no whole dataset holds it', datasets_matching_excess(rows, 1100), (10, []))
    check('two sets hold it', datasets_matching_excess(rows + [e(pre, 6, 100)], 1110),
          (100, [(pre,), (base,)]))
    check('not over the target', datasets_matching_excess(rows, 2000), (-890, []))
    print('selftest OK: 20 checks')


def main():
    parser = argparse.ArgumentParser(
        description='The file list the ePIC delivery rebuild would write for one dataset.')
    parser.add_argument('dataset', nargs='?',
                        help='the EVGEN path of a sample, as a status grid cell shows it, '
                             'with --edition; or a RECO or FULL dataset path, with or '
                             'without "epic:" and with or without a tryN segment')
    parser.add_argument('--selection', metavar='FILE',
                        help="the dataset-finder's selection (find_datasets.py --select), "
                             'which names the sample by its EVGEN path; in place of the '
                             'dataset argument')
    parser.add_argument('--edition', metavar='VERSION',
                        help='with an EVGEN path: the edition wanted, as a grid cell names '
                             'it, such as 26.07.3; without it the editions the sample '
                             'was produced on are listed')
    parser.add_argument('--stage', choices=ROOTS, default='RECO',
                        help='with an EVGEN path: the outputs wanted (default RECO; FULL is the '
                             'simulation output)')
    parser.add_argument('--plain', action='store_true',
                        help='with an EVGEN path: the sample without an output prefix '
                             '(no background mixed in)')
    parser.add_argument('--config', help='with an EVGEN path: the detector configuration, '
                                         'when the sample was produced on more than one')
    parser.add_argument('--as-of', metavar='YYYY-MM-DD',
                        help='the Eastern-time day the rebuild runs on (default: today). '
                             'The record covers complete days before it.')
    parser.add_argument('--prefix', help='the task output prefix between the configuration '
                                         'and the sample path, such as a background-mixed '
                                         "sample's Bkg_.../... ; with an EVGEN path it picks "
                                         'that sample')
    parser.add_argument('--exclude', metavar='FILE',
                        help='a list of files to leave out, one a line (address, DID or '
                             'name); they take no part in the rule and stand as "excluded"')
    parser.add_argument('--target', metavar='EVENTS', type=int,
                        help="the sample's expected events; the counted events are "
                             'compared with it')
    parser.add_argument('--suggest', metavar='FILE',
                        help='with --target, when the count is over it and exactly one set '
                             'of whole datasets holds the excess: write that set as an '
                             'exclusion list to confirm')
    parser.add_argument('--handover', metavar='FILE',
                        help='write what a checker needs (check_delivery_list.py): the '
                             'command, run time, datasets, totals and checksums, as JSON')
    parser.add_argument('--csv', metavar='FILE', help='write every file with its standing')
    parser.add_argument('--root-list', metavar='FILE',
                        help='write the counted files as root:// addresses, one a line')
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()

    if args.selftest:
        return selftest()
    selection = None
    if args.selection:
        import hashlib
        import json
        import os
        with open(args.selection, 'rb') as handle:
            raw = handle.read()
        chosen = json.loads(raw)
        if not chosen.get('evgen'):
            parser.error(f'{args.selection} names no EVGEN path; make it with '
                         'find_datasets.py --select')
        if args.dataset and (args.dataset.split(':', 1)[-1].strip('/')
                             != chosen['evgen'].strip('/')):
            parser.error('the dataset given is not the sample the selection names')
        args.dataset = chosen['evgen']
        selection = {'path': os.path.abspath(args.selection),
                     'sha256': hashlib.sha256(raw).hexdigest(),
                     'evgen': chosen['evgen'], 'words': chosen.get('words')}
    if not args.dataset:
        parser.error('a dataset path or --selection is required')

    def log(message):
        print(message, file=sys.stderr)

    started = dt.datetime.now(tz=dt.timezone.utc)
    today = (dt.date.fromisoformat(args.as_of) if args.as_of
             else dt.datetime.now(tz=ET).date())
    client = rucio_client()
    if args.dataset.split(':', 1)[-1].strip('/').split('/', 1)[0] == 'EVGEN':
        if '/' not in args.dataset.split(':', 1)[-1].strip('/'):
            raise SystemExit(f'{args.dataset!r} is not an EVGEN path')
        if not args.edition:
            lines = editions_of_evgen(client, args.dataset, args.stage)
            raise SystemExit(
                (f'that sample was produced into these {args.stage} datasets. Run again '
                 f'with the options of one:\n  ' + '\n  '.join(lines)) if lines else
                f'no {args.stage} dataset in JLab Rucio ends in that EVGEN path')
        choices = datasets_of_evgen(client, args.dataset, args.edition, args.stage,
                                    args.config)
        tail = args.dataset.split(':', 1)[-1].strip('/').split('/', 1)[1]

        def lead(name):   # what lies between the configuration and the EVGEN path
            return '/'.join(name.strip('/')[:-len(tail)].strip('/').split('/')[3:])
        if args.plain:
            choices = [n for n in choices if not lead(n)]
        elif args.prefix is not None:
            choices = [n for n in choices if lead(n) == args.prefix.strip('/')]
        if not choices:
            raise SystemExit(f'no {args.stage} dataset of edition {args.edition} in JLab '
                             f'Rucio ends in that EVGEN path')
        if len(choices) > 1:
            raise SystemExit(
                'that EVGEN path was produced into more than one dataset on this edition. '
                'Run again with --plain for the sample without background, with '
                '--prefix <prefix> for a background-mixed one, or with one of these as '
                'the dataset:\n  '
                + '\n  '.join(f'{n}   (prefix: {lead(n) or "none"})' for n in choices))
        args.dataset = choices[0]
    root, version, config, _prefix, _tail = split_dataset(args.dataset)
    base, family, prefix = family_of(
        args.dataset, sibling_names(client, root, version, config), args.prefix)
    log(f'base dataset: /{base}')
    log(f'datasets in the family: {len(family)}'
        + (f'; output prefix: {prefix}' if prefix else ''))
    files, present = inventory(client, family, log)
    if args.as_of:
        cut = dt.datetime(today.year, today.month, today.day, tzinfo=ET) + dt.timedelta(days=1)
        later = sum(1 for f in files if f['registered'] >= cut)
        if later:
            log(f'NOTE: {later} files were registered after {args.as_of}; a rebuild on '
                f'that day could not have seen them, and they are left out')
            files = [f for f in files if f['registered'] < cut]
    excluded = read_exclusions(args.exclude) if args.exclude else set()
    rows = stand(files, prefix, today, excluded)
    if excluded:
        gone = [r['name'] for r in rows if r['standing'] == EXCLUDED]
        unmet = [e for e in excluded
                 if not any(n == e or n.rsplit('/', 1)[-1] == e for n in gone)]
        log(f'{args.exclude}: {len(excluded)} entries; {len(gone)} files of this family '
            f'left out' + (f'; {len(unmet)} entries name no file here' if unmet else ''))
    log(f'as a rebuild run on {today.isoformat()} (Eastern), record complete through '
        f'{(today - dt.timedelta(days=1)).isoformat()}:')
    total = summarize(rows, log)
    if args.target is not None:
        log(against_target(total, args.target))
        suggest_exclusions(rows, args.target, log, args.suggest)
    es = event_service_files(rows)
    if es:
        log(f'WARNING: {es} of {len(rows)} files are Event Service outputs (named by PanDA '
            f'job, <stem>.<job id>.<close>). Each is its own row, so no try supersedes '
            f'another and every file counts, here and in the rebuild. The same events can '
            f'be in two files when a job\'s ranges were simulated again; this list does not '
            f'look inside files and cannot tell. Unique events need the event IDs.')

    urls = None
    if args.root_list:
        counted = [r['name'] for r in rows if r['standing'] == COUNTED]
        urls = root_urls(client, counted)
        with open(args.root_list, 'w') as handle:
            handle.writelines(urls[name][1] + '\n' for name in counted if name in urls)
        log(f'{args.root_list}: {len(urls)} addresses; '
            f'{len(counted) - len(urls)} counted files have no available replica on '
            f'{" or ".join(ROOT_URL_RSES)} and are left out')
    if args.csv:
        with open(args.csv, 'w', newline='') as handle:
            write_csv(rows, handle, urls)
        log(f'{args.csv}: {len(rows)} files')
    elif not args.root_list:
        write_csv(rows, sys.stdout)
    if args.handover:
        import hashlib
        import json
        import os

        def about(path, count, key):
            with open(path, 'rb') as handle:
                digest = hashlib.sha256(handle.read()).hexdigest()
            return {'path': os.path.abspath(path), 'sha256': digest, key: count}
        handover = {
            'command': sys.argv, 'run_day': today.isoformat(), 'as_of_given': bool(args.as_of),
            'run_start_utc': started.isoformat(),
            'run_end_utc': dt.datetime.now(tz=dt.timezone.utc).isoformat(),
            'base': '/' + base, 'datasets': present, 'prefix': prefix,
            'selection': selection,
            'totals': {'counted': total[COUNTED], 'superseded': total[SUPERSEDED],
                       'after_record': total[AFTER_RECORD], 'excluded': total[EXCLUDED],
                       'events': total['events'], 'unmeasured': total['unmeasured']},
            'target': args.target,
            'target_excess': (total['events'] - args.target
                              if args.target is not None else None),
            'exclude': ({'path': os.path.abspath(args.exclude), 'entries': len(excluded)}
                        if args.exclude else None),
            'event_service_files': es,
            'csv': about(args.csv, len(rows), 'rows') if args.csv else None,
            'root_list': (about(args.root_list, len(urls), 'lines')
                          if args.root_list else None)}
        with open(args.handover, 'w') as handle:
            json.dump(handover, handle, indent=1)
        log(f'{args.handover}: the hand-over for check_delivery_list.py')


if __name__ == '__main__':
    main()
