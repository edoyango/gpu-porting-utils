#!/usr/bin/env python3
"""Test harness for bin/rewrite_offload_refs.py.  Python 3.6 or later, standard library only.

For each directory under cases/: run the tool, compile and run the original and the rewritten
program and compare their output, run the tool again on its own output (nothing may change), and
check the expectations in expect.json.
"""

from __future__ import print_function

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'bin', 'rewrite_offload_refs.py')
CASES = os.path.join(HERE, 'cases')
FC = os.environ.get('FC', 'gfortran')
BASE_FLAGS = ['-cpp', '-std=f2018', '-fcheck=all', '-g']
TIMEOUT = 120


def run(cmd, cwd=None):
    """Run a command; return (status, stdout, stderr)."""
    try:
        p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return -999, '', 'timed out'
    return p.returncode, p.stdout, p.stderr


def read_bytes(path):
    with open(path, 'rb') as f:
        return f.read()


def first_error(text):
    """The most telling line of a compiler or run-time message."""
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    for x in lines:
        if re.search(r'Error:|error:|Error$|runtime error|SIGSEGV|STOP|absent', x):
            return x[:200]
    return lines[-1][:200] if lines else '(no message)'


def build_and_run(srcdir, builddir, fflags):
    """Compile every .F90 file of srcdir in name order and run the program.
    Returns (what failed or None, stdout)."""
    os.makedirs(builddir)
    files = [os.path.join(srcdir, f) for f in sorted(os.listdir(srcdir))
             if f.endswith(('.F90', '.f90'))]
    flags = list(BASE_FLAGS)
    if any(b'!$omp' in read_bytes(f).lower() for f in files):
        flags.append('-fopenmp')
    flags += fflags
    exe = os.path.join(builddir, 'a.out')
    status, _, err = run([FC] + flags + files + ['-o', exe], cwd=builddir)
    if status != 0:
        return 'does not compile: ' + first_error(err), ''
    status, out, err = run([exe], cwd=builddir)
    if status != 0:
        return 'run fails (status %d): %s' % (status, first_error(err)), out
    return None, out


def run_tool(src, out, report, options):
    cmd = [sys.executable, TOOL, '--src-root', src, '--out-root', out, '--report', report,
           '--strict', '--quiet'] + options
    return run(cmd)


def changed_files(a, b):
    """Relative paths that differ between two trees."""
    names = set()
    for top in (a, b):
        for dp, _, fns in os.walk(top):
            for fn in fns:
                names.add(os.path.relpath(os.path.join(dp, fn), top))
    out = []
    for n in sorted(names):
        p, q = os.path.join(a, n), os.path.join(b, n)
        if not (os.path.exists(p) and os.path.exists(q)) or read_bytes(p) != read_bytes(q):
            out.append(n)
    return out


def check_expectations(expect, report, status, outdir):
    problems = []
    regions = [r for f in report['files'].values() for r in f['regions']]

    def compare(key, got):
        if key in expect and expect[key] != got:
            problems.append('%s: expected %s, got %s' % (key, expect[key], got))

    compare('strict_exit', status)
    compare('rewritten', sum(1 for r in regions if r['action'] == 'rewritten'))
    compare('two_versions', sum(1 for r in regions if r['action'] == 'two versions'))
    compare('left_reasons', sorted(set(w for r in regions for w in r['left'])))
    compare('whole', sorted(x['text'] for r in regions for x in r.get('whole', [])))
    if 'tests' in expect:
        got = sorted(set(t for r in regions for t in r['tests']))
        if sorted(expect['tests']) != got:
            problems.append('tests: expected %s, got %s' % (sorted(expect['tests']), got))
    selectors = set(a['selector'] for r in regions for a in r['aliases'])
    for s in expect.get('aliases', []):
        if s not in selectors:
            problems.append('no alias for %s' % s)
    for s in expect.get('not_aliases', []):
        if s in selectors:
            problems.append('%s should not be aliased' % s)
    text = ''
    for dp, _, fns in os.walk(outdir):
        for fn in sorted(fns):
            if fn.endswith(('.F90', '.f90')):
                text += read_bytes(os.path.join(dp, fn)).decode('utf-8', 'replace')
    for pat in expect.get('must_contain', []):
        if not re.search(pat, text):
            problems.append('output lacks /%s/' % pat)
    for pat in expect.get('not_contain', []):
        if re.search(pat, text):
            problems.append('output must not match /%s/' % pat)
    return problems


def run_case(name, work):
    case = os.path.join(CASES, name)
    with open(os.path.join(case, 'expect.json')) as f:
        expect = json.load(f)
    options = expect.get('options', [])
    fflags = expect.get('fflags', [])
    src, out, out2 = [os.path.join(work, d) for d in ('src', 'out', 'out2')]
    os.makedirs(src)
    for fn in os.listdir(case):
        if fn != 'expect.json':
            shutil.copy(os.path.join(case, fn), src)

    broken, want = build_and_run(src, os.path.join(work, 'build_orig'), fflags)
    if broken:
        return ['the original program ' + broken]

    report_path = os.path.join(work, 'report.json')
    status, _, err = run_tool(src, out, report_path, options)
    if status not in (0, 2):
        lines = err.strip().splitlines()
        return ['tool exits %d: %s' % (status, lines[-1][:200] if lines else '')]

    problems = []
    broken, got = build_and_run(out, os.path.join(work, 'build_new'), fflags)
    if broken:
        problems.append('rewritten program ' + broken)
    elif got != want:
        problems.append('output differs: %r != %r' % (got.strip()[:100], want.strip()[:100]))

    status2, _, err = run_tool(out, out2, os.path.join(work, 'report2.json'), options)
    if status2 not in (0, 2):
        problems.append('second run of the tool exits %d' % status2)
    else:
        diff = changed_files(out, out2)
        if diff:
            problems.append('not idempotent: %s changed' % ', '.join(diff))

    with open(report_path) as f:
        report = json.load(f)
    problems += check_expectations(expect, report, status, out)
    return problems


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('-k', metavar='NAME', action='append', help='run only this case; repeatable')
    ap.add_argument('--keep', action='store_true', help='keep the output directories')
    opts = ap.parse_args()

    names = sorted(d for d in os.listdir(CASES) if os.path.isdir(os.path.join(CASES, d)))
    if opts.k:
        unknown = [n for n in opts.k if n not in names]
        if unknown:
            ap.error('no such case: %s' % ', '.join(unknown))
        names = opts.k

    known = set()
    listing = os.path.join(HERE, 'known_failures.txt')
    if os.path.exists(listing):
        with open(listing) as f:
            known = set(x.split(':')[0].strip() for x in f if x.strip() and not x.startswith('#'))

    top = tempfile.mkdtemp(prefix='rewrite_offload_refs_')
    failed = []
    try:
        for name in names:
            work = os.path.join(top, name)
            os.makedirs(work)
            problems = run_case(name, work)
            if problems:
                failed.append(name)
                tag = ' (known)' if name in known else ''
                print('FAIL %s%s: %s' % (name, tag, '; '.join(problems)))
            else:
                tag = ' (listed in known_failures.txt)' if name in known else ''
                print('PASS %s%s' % (name, tag))
            sys.stdout.flush()
    finally:
        if opts.keep:
            print('output kept in ' + top)
        else:
            shutil.rmtree(top, ignore_errors=True)
    print('%d cases, %d passed, %d failed (%d of them not in known_failures.txt)'
          % (len(names), len(names) - len(failed), len(failed),
             len([n for n in failed if n not in known])))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
