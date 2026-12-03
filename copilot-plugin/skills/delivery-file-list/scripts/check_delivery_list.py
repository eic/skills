#!/usr/bin/env python3
"""Check a delivered file list against JLab Rucio.

Takes the hand-over ``delivery_file_list.py --handover FILE`` wrote, reads
the same datasets from Rucio again, works out for itself what every file's
standing should be, and compares. It shares no code with the script that
made the list: the rule is written here a second time, on purpose, so one
mistake is not made twice the same way.

    python3 check_delivery_list.py --handover handover.json [--no-stat]

Checks, each PASS, FAIL or NOT RUN:

    checksums     the CSV and root:// list are the files the hand-over names
    family        the datasets in Rucio that belong to the sample are the
                  ones the list was made from (a missed try fails here)
    names         every attached file is in the CSV, and nothing else
    fields        bytes, events and registration equal Rucio's
    one-per-row   no output is counted twice
    standing      counted / superseded / after_record / excluded are what
                  the rule gives
    totals        the hand-over's table equals what the CSV adds up to
    target        the hand-over's statement about the event target holds
    addresses     one root:// line per counted file with an available
                  replica, the address Rucio gives, and no other line
    stat          a sample of the addresses answers with the right size

Exit status 0 when nothing failed, 1 when a check failed, 2 on bad input.
Read-only on Rucio; writes only ``--report FILE`` when asked.
``--selftest`` runs the checks over built-in lists with planted faults.
"""

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import random
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo('America/New_York')
STORAGES = ('BNL-XRD', 'EIC-XRD')
STAGES = ('RECO', 'FULL', 'SIMU')
EPOCH = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
TRY = re.compile(r'^try(\d+)$')
RECO_FILE = re.compile(r'^(?P<stem>.+)\.(?P<chunk>\d{4,})(?:\.p\w+)?\.eicrecon\.edm4eic\.root$')
PASS, FAIL, NOT_RUN = 'PASS', 'FAIL', 'NOT RUN'


# ---- the rule, written independently of delivery_file_list.py ---------

def row_of(name, prefix):
    """(row, try number) of a RECO file name, or (None, None): the row is
    version, configuration, directory below prefix and try, stem, chunk."""
    parts = name.strip('/').split('/')
    if len(parts) < 5 or parts[0] != 'RECO':
        return None, None
    hit = RECO_FILE.match(parts[-1])
    if not hit:
        return None, None
    below = parts[3:-1]
    lead = [p for p in (prefix or '').split('/') if p]
    if lead and below[:len(lead)] == lead:
        below = below[len(lead):]
    number = 1
    if below and TRY.match(below[0]):
        number = int(TRY.match(below[0]).group(1))
        below = below[1:]
    return (parts[1], parts[2], '/'.join(below), hit.group('stem'), hit.group('chunk')), number


def left_out(name, exclusions):
    return name in exclusions or name.rsplit('/', 1)[-1] in exclusions


def expected_standings(files, prefix, run_day, exclusions):
    """{name: standing} for Rucio's files: ``files`` is {name: {'registered',
    'events', ...}}."""
    day_start = dt.datetime(run_day.year, run_day.month, run_day.day, tzinfo=EASTERN)
    out, rows = {}, {}
    for name, f in files.items():
        if left_out(name, exclusions):
            out[name] = 'excluded'
        elif f['registered'] >= day_start:
            out[name] = 'after_record'
        else:
            row, number = row_of(name, prefix)
            if row is None:
                out[name] = 'counted'
            else:
                rows.setdefault(row, []).append(
                    ((f['events'] is not None, number, f['registered'], name), name))
    for copies in rows.values():
        copies.sort()
        for _rank, name in copies[:-1]:
            out[name] = 'superseded'
        out[copies[-1][1]] = 'counted'
    return out


def family_of(datasets, candidates):
    """The base path and the datasets among ``candidates`` that are the base
    or the base with one try segment put in."""
    def strip_try(path):
        parts = path.strip('/').split('/')
        for i in range(3, len(parts)):
            if TRY.match(parts[i]):
                return '/'.join(parts[:i] + parts[i + 1:])
        return '/'.join(parts)
    bases = {strip_try(d) for d in datasets}
    if len(bases) != 1:
        return None, sorted(bases)
    base = bases.pop()
    return base, sorted({c.strip('/') for c in candidates if strip_try(c) == base} | {base})


def read_exclusions(path):
    names = set()
    with open(path) as handle:
        for line in handle:
            line = line.split('#', 1)[0].strip()
            if not line:
                continue
            at = min((line.find(f'/{s}/') for s in STAGES if f'/{s}/' in line), default=-1)
            names.add(line[at:] if at >= 0 else line.rsplit('/', 1)[-1])
    return names


# ---- the checks ---------------------------------------------------------

class Report:
    def __init__(self):
        self.rows = []

    def add(self, check, verdict, numbers, files=()):
        self.rows.append({'check': check, 'verdict': verdict, 'numbers': numbers,
                          'files': list(files)[:20], 'files_total': len(list(files))})

    @property
    def failed(self):
        return [r['check'] for r in self.rows if r['verdict'] == FAIL]

    def show(self, out=sys.stdout):
        width = max(len(r['check']) for r in self.rows)
        for r in self.rows:
            print(f'{r["check"]:<{width}}  {r["verdict"]:<7}  {r["numbers"]}', file=out)
            for name in r['files']:
                print(f'{"":<{width}}           {name}', file=out)
            if r['files_total'] > len(r['files']):
                print(f'{"":<{width}}           ... and '
                      f'{r["files_total"] - len(r["files"])} more', file=out)
        ran = [r for r in self.rows if r['verdict'] != NOT_RUN]
        skipped = [r['check'] for r in self.rows if r['verdict'] == NOT_RUN]
        verdict = (f'FAIL: {", ".join(self.failed)}' if self.failed
                   else f'PASS: {len(ran)} checks ran and passed')
        print(f'overall {verdict}' + (f'; not run: {", ".join(skipped)}' if skipped else ''),
              file=out)


def run_checks(handover, csv_rows, list_lines, rucio, replicas, found_family, exclusions,
               report, checksums=None):
    """``rucio`` is {dataset path: {file name: {'registered', 'bytes',
    'events'}}} for every dataset of ``found_family``; ``replicas`` is {name:
    (rse, address)} for files with an available replica on STORAGES."""
    run_day = dt.date.fromisoformat(handover['run_day'])
    run_end = dt.datetime.fromisoformat(handover['run_end_utc'])
    day_after = (dt.datetime(run_day.year, run_day.month, run_day.day, tzinfo=EASTERN)
                 + dt.timedelta(days=1))
    prefix = handover.get('prefix') or ''

    if checksums is None:
        report.add('checksums', NOT_RUN, 'the hand-over gives none, or the files were not read')
    else:
        bad = [k for k, (got, want) in checksums.items() if got != want]
        report.add('checksums', FAIL if bad else PASS,
                   f'{len(checksums) - len(bad)} of {len(checksums)} files match the hand-over',
                   bad)

    given = sorted(d.strip('/') for d in handover['datasets'])
    missed = sorted(set(found_family) - set(given))
    extra = sorted(set(given) - set(found_family))
    report.add('family', FAIL if missed or extra else PASS,
               f'{len(found_family)} datasets in Rucio, {len(given)} in the hand-over; '
               f'{len(missed)} missed by the list, {len(extra)} not in Rucio\'s family',
               [f'missed: /{d}' for d in missed] + [f'not in family: /{d}' for d in extra])

    # What Rucio holds, within the reach of the run.
    in_scope, arrived = {}, []
    for dataset in found_family:
        for name, f in (rucio.get(dataset) or {}).items():
            if f['registered'] <= EPOCH:
                continue
            if f['registered'] > run_end or (handover.get('as_of_given')
                                             and f['registered'] >= day_after):
                arrived.append(name)
            else:
                in_scope[name] = f
    listed = {}
    duplicates = []
    for r in csv_rows:
        name = r['file_did'].split(':', 1)[-1]
        if name in listed:
            duplicates.append(name)
        listed[name] = r
    only_rucio = sorted(set(in_scope) - set(listed))
    only_csv = sorted(set(listed) - set(in_scope) - set(arrived))
    report.add('names', FAIL if only_rucio or only_csv or duplicates else PASS,
               f'{len(in_scope)} in Rucio, {len(listed)} in the CSV; {len(only_rucio)} in Rucio '
               f'only, {len(only_csv)} in the CSV only, {len(duplicates)} listed twice',
               [f'Rucio only: {n}' for n in only_rucio] + [f'CSV only: {n}' for n in only_csv]
               + [f'twice: {n}' for n in duplicates])

    both = sorted(set(in_scope) & set(listed))
    wrong = []
    for name in both:
        f, r = in_scope[name], listed[name]
        events = None if r['events'] in ('', None) else int(r['events'])
        if int(r['bytes'] or 0) != f['bytes']:
            wrong.append(f'bytes {r["bytes"]} != {f["bytes"]}: {name}')
        if events != f['events']:
            wrong.append(f'events {r["events"] or "none"} != {f["events"]}: {name}')
        if dt.datetime.fromisoformat(r['registered']) != f['registered']:
            wrong.append(f'registered {r["registered"]} != {f["registered"].isoformat()}: {name}')
        if r['dataset_did'].split(':', 1)[-1].strip('/') != name.rsplit('/', 1)[0].strip('/'):
            wrong.append(f'dataset_did is not the file\'s own dataset: {name}')
    report.add('fields', FAIL if wrong else PASS,
               f'{len(both)} files compared on bytes, events, registration and dataset; '
               f'{len(wrong)} differences', wrong)

    standing_rows = {}
    for name, r in listed.items():
        if r['standing'] in ('counted',):
            row, _ = row_of(name, prefix)
            if row is not None:
                standing_rows.setdefault(row, []).append(name)
    twice = sorted(n for names in standing_rows.values() if len(names) > 1 for n in names)
    report.add('one-per-row', FAIL if twice else PASS,
               f'{len(standing_rows)} rows among the counted RECO files; '
               f'{sum(1 for v in standing_rows.values() if len(v) > 1)} counted more than once',
               twice)

    expected = expected_standings(in_scope, prefix, run_day, exclusions)
    off = [f'{listed[n]["standing"]} in the CSV, {expected[n]} by the rule: {n}'
           for n in both if listed[n]['standing'] != expected[n]]
    tally = {}
    for n in both:
        tally[expected[n]] = tally.get(expected[n], 0) + 1
    report.add('standing', FAIL if off else PASS,
               'by the rule: ' + ', '.join(f'{v} {k}' for k, v in sorted(tally.items()))
               + f'; {len(off)} files stand otherwise in the CSV', off)

    mine = {'counted': 0, 'superseded': 0, 'after_record': 0, 'excluded': 0,
            'events': 0, 'unmeasured': 0}
    for r in csv_rows:
        mine[r['standing']] = mine.get(r['standing'], 0) + 1
        if r['standing'] == 'counted':
            if r['events'] in ('', None):
                mine['unmeasured'] += 1
            else:
                mine['events'] += int(r['events'])
    theirs = handover.get('totals') or {}
    differ = [f'{k}: hand-over {theirs.get(k)}, CSV {mine[k]}' for k in mine
              if theirs.get(k) != mine[k]]
    if (handover.get('csv') or {}).get('rows') not in (None, len(csv_rows)):
        differ.append(f'CSV rows: hand-over {handover["csv"]["rows"]}, file {len(csv_rows)}')
    if list_lines is not None and (handover.get('root_list') or {}).get('lines') not in (
            None, len(list_lines)):
        differ.append(f'list lines: hand-over {handover["root_list"]["lines"]}, '
                      f'file {len(list_lines)}')
    report.add('totals', FAIL if differ else PASS,
               ', '.join(f'{mine[k]} {k}' for k in mine) + f'; {len(differ)} differ from the '
               f'hand-over', differ)

    target = handover.get('target')
    if target is None:
        report.add('target', NOT_RUN, 'the hand-over gives no event target')
    else:
        gap = mine['events'] - int(target)
        said = handover.get('target_excess')
        note = (f'counted events {mine["events"]} against target {target}: '
                + ('equal' if gap == 0 else f'{abs(gap)} {"over" if gap > 0 else "short"}'))
        if mine['unmeasured']:
            note += f'; {mine["unmeasured"]} counted files have no event count (a lower bound)'
        if gap > 0:
            report.add('target', FAIL, note + '; events are counted twice somewhere')
        elif said is not None and said != gap:
            report.add('target', FAIL, note + f'; the hand-over says {said}')
        else:
            report.add('target', PASS, note)

    if list_lines is None:
        report.add('addresses', NOT_RUN, 'no root:// list was made')
        return [], arrived
    counted = [n for n in both if listed[n]['standing'] == 'counted']
    want = {replicas[n][1]: n for n in counted if n in replicas}
    have = {}
    for line in list_lines:
        have[line] = have.get(line, 0) + 1
    missing = sorted(set(want) - set(have))
    stray = sorted(set(have) - set(want))
    repeated = sorted(line for line, n in have.items() if n > 1)
    column = [n for n in counted
              if 'root_url' in listed[n]
              and (listed[n].get('rse') or '', listed[n].get('root_url') or '')
              != replicas.get(n, ('', ''))]
    report.add('addresses',
               FAIL if missing or stray or repeated or column else PASS,
               f'{len(counted)} counted files, {len(want)} with an available replica on '
               f'{" or ".join(STORAGES)}; list has {len(list_lines)} lines; {len(missing)} '
               f'missing, {len(stray)} that match no counted file, {len(repeated)} repeated, '
               f'{len(column)} CSV address cells differ from Rucio',
               [f'missing: {a}' for a in missing] + [f'no counted file: {a}' for a in stray]
               + [f'repeated: {a}' for a in repeated] + [f'CSV cell: {n}' for n in column])
    return stray, arrived


def stat_check(report, list_lines, stray, sizes, stat, seed=20261202):
    """``sizes`` is {address: bytes expected}; ``stat(address)`` returns the
    size the door reports or raises."""
    good = [a for a in dict.fromkeys(list_lines) if a in sizes]
    count = min(len(good), max(10, math.ceil(len(good) / 100)))
    sample = random.Random(seed).sample(good, count) + list(stray)
    if not sample:
        report.add('stat', NOT_RUN, 'no address to open')
        return

    def one(address):
        try:
            got = stat(address)
        except Exception as exc:    # the door's answer is the finding
            return f'{type(exc).__name__}: {str(exc)[:80]}: {address}'
        if address in sizes and got != sizes[address]:
            return f'size {got} != {sizes[address]}: {address}'
        return None if address in sizes else f'answers, but is no counted file: {address}'
    with ThreadPoolExecutor(max_workers=6) as pool:
        bad = [b for b in pool.map(one, sample) if b]
    report.add('stat', FAIL if bad else PASS,
               f'{len(sample)} addresses opened ({count} sampled with seed {seed}, '
               f'{len(stray)} that match no counted file); {len(bad)} failed', bad)


# ---- JLab Rucio and the door ------------------------------------------

def utc(value):
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    return dt.datetime.strptime(str(value), '%a, %d %b %Y %H:%M:%S %Z').replace(
        tzinfo=dt.timezone.utc)


def read_rucio(client, handover, log):
    from rucio.common.exception import DataIdentifierNotFound

    first = handover['datasets'][0].strip('/').split('/')
    stage, version, config = first[0], first[1], first[2]
    tries = [n if isinstance(n, str) else n['name'] for n in client.list_dids(
        'epic', {'name': f'/{stage}/{version}/{config}/*try*'}, did_type='dataset')]
    base, family = family_of(handover['datasets'], tries + list(handover['datasets']))
    if base is None:
        raise SystemExit(f'the hand-over\'s datasets are not one family: {family}')
    held = {}
    for dataset in family:
        path = '/' + dataset
        try:
            names = sorted({r['name'] for r in client.list_files('epic', path)
                            if r['name'].rsplit('/', 1)[0] == path})
        except DataIdentifierNotFound:
            log(f'  {path}: no such dataset in Rucio')
            continue
        files = {}
        for i in range(0, len(names), 500):
            for row in client.get_metadata_bulk(
                    [{'scope': 'epic', 'name': n} for n in names[i:i + 500]]):
                if row.get('name') and row.get('created_at'):
                    files[row['name']] = {'registered': utc(row['created_at']),
                                          'bytes': int(row.get('bytes') or 0),
                                          'events': row.get('events')}
        held[dataset] = files
        log(f'  {path}: {len(files)} files')
    family = [d for d in family if d in held]
    tail = base.split('/', 3)[3]
    others = sorted({n if isinstance(n, str) else n['name'] for n in client.list_dids(
        'epic', {'name': f'/{stage}/{version}/*{tail}'}, did_type='dataset')}
        - {'/' + d for d in family})
    return family, held, others


def read_replicas(client, names):
    rank = {rse: i for i, rse in enumerate(STORAGES)}
    found = {}
    for i in range(0, len(names), 1000):
        for r in client.list_replicas(
                [{'scope': 'epic', 'name': n} for n in names[i:i + 1000]],
                schemes=['root'], rse_expression='|'.join(STORAGES)):
            states = r.get('states') or {}
            choices = sorted((rank[rse], rse, pfns[0])
                             for rse, pfns in (r.get('rses') or {}).items()
                             if rse in rank and pfns
                             and states.get(rse, 'AVAILABLE') == 'AVAILABLE')
            if choices:
                found[r['name']] = (choices[0][1], choices[0][2])
    return found


def xrdfs_size(address, timeout=45):
    hit = re.match(r'^(root://[^/]+)/(/.*)$', address)
    if not hit:
        raise ValueError('not a root:// address')
    done = subprocess.run(['xrdfs', hit.group(1), 'stat', hit.group(2)],
                          capture_output=True, text=True, timeout=timeout)
    size = re.search(r'^Size:\s+(\d+)', done.stdout, re.M)
    if done.returncode or not size:
        raise RuntimeError((done.stderr or done.stdout).strip().splitlines()[-1]
                           if (done.stderr or done.stdout).strip() else 'no answer')
    return int(size.group(1))


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


# ---- self test ------------------------------------------------------------

def selftest():
    base = 'RECO/26.07.1/cfg/DIS/NC/10x100'
    try2 = 'RECO/26.07.1/cfg/try2/DIS/NC/10x100'

    def stamp(day, hour=15):
        return dt.datetime(2026, 11, day, hour, tzinfo=dt.timezone.utc)

    def name(dataset, chunk, mark=''):
        return f'/{dataset}/s_run1.{chunk:04d}{mark}.eicrecon.edm4eic.root'
    rucio = {base: {name(base, 1): {'registered': stamp(20), 'bytes': 10, 'events': 100},
                    name(base, 2): {'registered': stamp(20), 'bytes': 10, 'events': 100},
                    name(base, 3): {'registered': stamp(20), 'bytes': 10, 'events': 100}},
             try2: {name(try2, 1): {'registered': stamp(21), 'bytes': 11, 'events': 100},
                    name(try2, 2): {'registered': stamp(21), 'bytes': 11, 'events': None},
                    name(try2, 4): {'registered': stamp(23), 'bytes': 11, 'events': 100}}}
    truth = {name(base, 1): 'superseded', name(base, 2): 'counted', name(base, 3): 'counted',
             name(try2, 1): 'counted', name(try2, 2): 'superseded',
             name(try2, 4): 'after_record'}
    replicas = {n: ('BNL-XRD', f'root://door:1095//eic/EPIC/{n}')
                for files in rucio.values() for n in files}

    def good():
        rows = [{'file_did': f'epic:{n}', 'dataset_did': 'epic:' + n.rsplit('/', 1)[0],
                 'registered': f['registered'].isoformat(), 'bytes': str(f['bytes']),
                 'events': '' if f['events'] is None else str(f['events']),
                 'standing': truth[n], 'rse': 'BNL-XRD', 'root_url': replicas[n][1]}
                for files in rucio.values() for n, f in files.items()]
        lines = [replicas[n][1] for n in sorted(truth) if truth[n] == 'counted']
        handover = {'run_day': '2026-11-23', 'run_end_utc': stamp(23, 20).isoformat(),
                    'datasets': ['/' + base, '/' + try2], 'prefix': '',
                    'totals': {'counted': 3, 'superseded': 2, 'after_record': 1, 'excluded': 0,
                               'events': 300, 'unmeasured': 0},
                    'csv': {'rows': 6}, 'root_list': {'lines': 3}, 'target': None}
        return handover, rows, lines

    def verdicts(handover, rows, lines, family=(base, try2), exclusions=()):
        report = Report()
        run_checks(handover, rows, lines, rucio, replicas, list(family), set(exclusions), report)
        return {r['check']: r['verdict'] for r in report.rows}

    def expect(label, got, failing):
        bad = sorted(k for k, v in got.items() if v == FAIL)
        if bad != sorted(failing):
            raise SystemExit(f'selftest FAILED: {label}: failing checks {bad}, '
                             f'expected {sorted(failing)}')

    expect('a right list passes', verdicts(*good()), [])
    h, rows, lines = good()
    next(r for r in rows if r['standing'] == 'superseded' and '/try2/' not in r['file_did'])[
        'standing'] = 'counted'
    expect('a superseded copy marked counted', verdicts(h, rows, lines),
           ['one-per-row', 'standing', 'totals', 'addresses'])
    h, rows, lines = good()
    expect('a row dropped', verdicts(h, rows[1:], lines), ['names', 'totals'])
    h, rows, lines = good()
    rows[1]['events'] = '999'
    expect('an event count changed', verdicts(h, rows, lines), ['fields', 'totals'])
    h, rows, lines = good()
    expect('an address altered', verdicts(h, rows, [lines[0] + 'x'] + lines[1:]), ['addresses'])
    h, rows, lines = good()
    h['datasets'] = ['/' + base]
    only = [r for r in rows if '/try2/' not in r['file_did']]
    for r in only:
        r['standing'] = 'counted'
    h['totals'] = {'counted': 3, 'superseded': 0, 'after_record': 0, 'excluded': 0,
                   'events': 300, 'unmeasured': 0}
    h['csv'], h['root_list'] = {'rows': 3}, {'lines': 3}
    expect('a try the list missed',
           verdicts(h, only, [replicas[r['file_did'][5:]][1] for r in only]),
           ['family', 'names', 'standing'])
    h, rows, lines = good()
    next(r for r in rows if r['file_did'].endswith(name(try2, 4)))['standing'] = 'counted'
    expect('a build-day file counted', verdicts(h, rows, lines),
           ['standing', 'totals', 'addresses'])
    h, rows, lines = good()
    h['target'] = 250
    expect('over the target', verdicts(h, rows, lines), ['target'])
    h, rows, lines = good()
    gone = name(base, 3)
    next(r for r in rows if r['file_did'] == f'epic:{gone}')['standing'] = 'excluded'
    h['totals'].update(counted=2, excluded=1, events=200)
    h['root_list'] = {'lines': 2}
    h['target'] = 200
    expect('an exclusion the list names',
           verdicts(h, rows, [a for a in lines if a != replicas[gone][1]], exclusions=[gone]), [])
    expect('an exclusion nobody named',
           verdicts(h, rows, [a for a in lines if a != replicas[gone][1]]),
           ['standing'])
    if row_of(name('RECO/v/c/Bkg/x/try3/DIS', 7, '.p99'), 'Bkg/x') != (
            ('v', 'c', 'DIS', 's_run1', '0007'), 3):
        raise SystemExit('selftest FAILED: row of a prefixed, diverted file')
    report = Report()
    sizes = {a: 5 for a in lines}
    stat_check(report, lines, ['root://door:1095//nope'], sizes,
               lambda a: 5 if a in sizes else (_ for _ in ()).throw(RuntimeError('no such file')))
    if report.rows[0]['verdict'] != FAIL or report.rows[0]['files_total'] != 1:
        raise SystemExit('selftest FAILED: a stray address must be opened and fail')
    print('selftest OK: 12 checks')


def main():
    parser = argparse.ArgumentParser(description='Check a delivered file list against Rucio.')
    parser.add_argument('--handover', help='the file delivery_file_list.py --handover wrote')
    parser.add_argument('--no-stat', action='store_true', help='do not open any address')
    parser.add_argument('--report', metavar='FILE', help='write the checks as JSON')
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if not args.handover:
        parser.error('--handover is required')

    def log(message):
        print(message, file=sys.stderr)

    with open(args.handover) as handle:
        handover = json.load(handle)
    for key in ('run_day', 'run_end_utc', 'datasets', 'command'):
        if not handover.get(key):
            print(f'the hand-over has no {key}: a list with no command or run time is not '
                  f'checked', file=sys.stderr)
            return 2
    if not (handover.get('csv') or {}).get('path'):
        print('the hand-over names no CSV', file=sys.stderr)
        return 2
    with open(handover['csv']['path'], newline='') as handle:
        csv_rows = list(csv.DictReader(handle))
    list_lines = None
    if (handover.get('root_list') or {}).get('path'):
        with open(handover['root_list']['path']) as handle:
            list_lines = [line.strip() for line in handle if line.strip()]
    checksums = {}
    for key in ('csv', 'root_list'):
        entry = handover.get(key) or {}
        if entry.get('path') and entry.get('sha256'):
            checksums[entry['path']] = (sha256(entry['path']), entry['sha256'])
    exclusions = set()
    if (handover.get('exclude') or {}).get('path'):
        exclusions = read_exclusions(handover['exclude']['path'])

    try:
        from rucio.client import Client
    except ImportError:
        print('the rucio client is not installed here: run inside eic-shell', file=sys.stderr)
        return 2
    client = Client()
    log('reading Rucio:')
    family, held, others = read_rucio(client, handover, log)
    names = [r['file_did'].split(':', 1)[-1] for r in csv_rows if r['standing'] == 'counted']
    replicas = read_replicas(client, names) if list_lines is not None else {}

    report = Report()
    stray, arrived = run_checks(handover, csv_rows, list_lines, held, replicas, family,
                                exclusions, report, checksums or None)
    if list_lines is None or args.no_stat:
        report.add('stat', NOT_RUN, 'not asked for' if args.no_stat else 'no root:// list')
    else:
        sizes = {replicas[n][1]: held[n.rsplit('/', 1)[0].strip('/')][n]['bytes']
                 for n in names if n in replicas and n.rsplit('/', 1)[0].strip('/') in held
                 and n in held[n.rsplit('/', 1)[0].strip('/')]}
        stat_check(report, list_lines, stray, sizes, xrdfs_size)
    report.show()
    print(f'arrived since the run (not failures): {len(arrived)} files')
    for name in sorted(arrived)[:20]:
        print(f'  {name}')
    print(f'other datasets of this version ending in the sample path (not in the family): '
          f'{len(others)}')
    for name in others:
        print(f'  {name}')
    if args.report:
        with open(args.report, 'w') as handle:
            json.dump({'checks': report.rows, 'arrived_since': sorted(arrived),
                       'other_datasets': others, 'failed': report.failed}, handle, indent=1)
    return 1 if report.failed else 0


if __name__ == '__main__':
    sys.exit(main())
