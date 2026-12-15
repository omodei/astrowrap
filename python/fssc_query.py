#!/usr/bin/env python
"""
LAT extended FT1 with the TRANSIENT classes from the FSSC LAT Data Query REST API:
    https://fermi.gsfc.nasa.gov/ssc/data/access/lat/lat_data_query_doc.html

Unlike the FSSC weekly files (fssc.py: SOURCE class and above only), the "Extended" query output has
the events with E >= 30 MeV in TRANSIENT100 or TRANSIENT015S (EVENT_CLASS mask 65544, as its DSS
keywords say). Compared with the SLAC EXTENDEDFT1 files (checked event by event on 6 h all sky):
  - TRANSIENT020E, TRANSIENT010E, TRANSIENT015S, SOURCE and tighter: the same events, with the same
    values in every column;
  - the SLAC files also have events below 30 MeV and looser ones (e.g. TRANSIENT100E only): not here;
  - the query files have 27 more columns (Pt*, WP8*, ...) than the SLAC ones.
Events are sorted by TIME in the output (the query files are not). Spacecraft files are not taken from here (the query gives only 30 s FT2;
fssc.py has both FT2 and 1 s FT2 from the weekly files).

    POST /query                -> query_id
    GET  /query/<id>/status    -> poll until state contains "complet" (every >= 15 s, the FSSC asks)
    GET  /query/<id>/results   -> files [{name, entries, url}], downloaded from the HEASARC FTP area

Server rules that shape the code:
  - energy must be within 30 MeV - 10 TeV;
  - all-sky queries (radius > 60 deg) are limited to 24 h: longer ranges are split into pieces;
  - a range past the end of the server data is refused (HTTP 400, with the end MET): the request is
    cut there, with a warning;
  - polling too fast gets the address blocked (HTTP 403).

Each piece is cached in <cache>/queries/ under a name made of its parameters, so jobs that need the
same piece reuse it (one job queries, the others wait on a lock). Pieces that end less than
RECENT_S before now are not kept: the server may still be receiving data for them. At most SLOTS
queries are sent at once from the same cache directory, whatever the number of jobs.
"""
import fcntl
import os
import re
import sys
import time

API_URL = os.getenv('ASTROWRAP_FSSC_API', 'https://fermi.gsfc.nasa.gov/ssc/data/access/lat/query/api/v1')
SLOTS = int(os.getenv('ASTROWRAP_FSSC_QUERY_SLOTS', '2'))      # queries in flight per cache dir
POLL_S = 20.0
TIMEOUT_S = float(os.getenv('ASTROWRAP_FSSC_QUERY_TIMEOUT', '7200'))
ALLSKY_RADIUS, ALLSKY_MAX_S = 60.0, 86400.0
EMIN, EMAX = 30.0, 1e7
RECENT_S = 2 * 86400.0
MET0_UNIX = 978307200.0 - 5        # MET 0 = 2001-01-01 (5 leap seconds since: good enough here)


class QueryError(RuntimeError):
    pass


def met_now():
    return time.time() - MET0_UNIX


def _session():
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    s = requests.Session()
    # the server drops idle keep-alive connections without notice; retry those and 5xx, slowly
    retry = Retry(total=5, connect=5, read=5, status=3, backoff_factor=10,
                  status_forcelist=(500, 502, 503, 504), allowed_methods=None,
                  raise_on_status=False)
    s.mount('https://', HTTPAdapter(max_retries=retry))
    return s


def _check(r, what):
    if r.status_code == 403:
        raise QueryError('FSSC API: %s refused (HTTP 403: this address is blocked, probably for '
                         'polling too often). Ask the FSSC helpdesk to unblock it.' % what)
    if r.status_code >= 400:
        try:
            msg = r.json().get('error', r.text)
        except ValueError:
            msg = r.text[:300]
        raise QueryError('FSSC API: %s failed (HTTP %d): %s' % (what, r.status_code, msg))
    return r.json()


def _slot(cache):
    """lock one of SLOTS slot files (blocking until one is free); returns the open file."""
    while True:
        for i in range(SLOTS):
            f = open(os.path.join(cache, 'slot%d.lock' % i), 'a')
            try:
                fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return f
            except OSError:
                f.close()
        time.sleep(10)


def run_query(t0, t1, roi, emin, emax, destdir, cache, verbose=True):
    """one query; downloads the event file(s) to destdir and returns their paths ([] if no events).
    Raises QueryError; a QueryError for a range past the data end carries .data_end (MET)."""
    ra, dec, radius = roi
    params = {'coordfield': '%.6f,%.6f' % (ra, dec), 'coordsystem': 'J2000', 'shapefield': radius,
              'timefield': '%.6f,%.6f' % (t0, t1), 'timetype': 'MET',
              'energyfield': '%.1f,%.1f' % (emin, emax), 'photonOrExtendedOrNone': 'Extended'}
    s = _session()
    slot = _slot(cache)
    try:
        r = s.post(API_URL + '/query', json=params, timeout=120)
        if r.status_code == 400:
            m = re.search(r'available data end \(MET ([0-9.]+)\)', r.text)
            if m:
                e = QueryError('FSSC API: data end at MET %s' % m.group(1))
                e.data_end = float(m.group(1))
                raise e
        qid = _check(r, 'query %s' % params)['query_id']
        if verbose:
            print('astrowrap/fssc_query: query %s: %s' % (qid, params), flush=True)
        start = time.time()
        while True:
            time.sleep(POLL_S)
            st = _check(s.get('%s/query/%s/status' % (API_URL, qid), timeout=120), 'status of %s' % qid)
            state = str(st.get('state', ''))
            if 'complet' in state.lower():
                break
            if 'error' in state.lower() or 'fail' in state.lower():
                raise QueryError('FSSC API: query %s failed: %s' % (qid, st))
            if time.time() - start > TIMEOUT_S:
                raise QueryError('FSSC API: query %s not complete after %.0f s' % (qid, TIMEOUT_S))
        res = _check(s.get('%s/query/%s/results' % (API_URL, qid), timeout=120), 'results of %s' % qid)
    finally:
        slot.close()

    from astropy.io import fits
    paths = []
    for f in sorted(res.get('files', []), key=lambda f: f['name']):
        if '_SC' in f['name']:
            continue
        dest = os.path.join(destdir, f['name'])
        part = '%s.part%d' % (dest, os.getpid())
        try:
            with s.get(f['url'], stream=True, timeout=300) as r:
                if r.status_code >= 400:
                    _check(r, 'download of %s' % f['url'])
                with open(part, 'wb') as out:
                    for block in r.iter_content(1 << 22):
                        out.write(block)
            n = fits.getheader(part, 'EVENTS')['NAXIS2']
            if 'entries' in f and int(f['entries']) != n:
                raise QueryError('FSSC API: %s has %d events, the server says %s'
                                 % (f['name'], n, f['entries']))
            os.chmod(part, 0o644)
            os.replace(part, dest)
        finally:
            if os.path.exists(part):
                os.remove(part)
        paths.append(dest)
    return paths


def _pieces(tstart, tend, radius):
    step = ALLSKY_MAX_S if radius > ALLSKY_RADIUS else float(os.getenv('ASTROWRAP_FSSC_QUERY_PIECE', 7 * 86400))
    t, out = tstart, []
    while t < tend:
        out.append((t, min(t + step, tend)))
        t += step
    return out


def get_piece(t0, t1, roi, emin, emax, cache, verbose=True):
    """event files of one piece (from the cache, or queried). Returns (files, end, tmpdir): end < t1
    if the server data stop before t1 (files is [] if there is nothing); tmpdir is the directory
    to remove after use for a recent piece that is not cached (else None)."""
    qdir = os.path.join(cache, 'queries')
    os.makedirs(qdir, exist_ok=True)
    key = 'ext_%.6f_%.6f_r%.3f_%.3f_%.3f_e%.0f_%.0f' % (t0, t1, roi[0], roi[1], roi[2], emin, emax)
    keep = t1 < met_now() - RECENT_S
    pdir = os.path.join(qdir, key if keep else '%s.tmp%d' % (key, os.getpid()))
    done = os.path.join(pdir, 'DONE')
    with open(os.path.join(qdir, key + '.lock'), 'a') as lock:
        fcntl.lockf(lock, fcntl.LOCK_EX)
        if not os.path.exists(done):
            import shutil
            shutil.rmtree(pdir, ignore_errors=True)
            os.makedirs(pdir)
            end = t1
            try:
                files = run_query(t0, t1, roi, emin, emax, pdir, cache, verbose)
            except QueryError as e:
                if getattr(e, 'data_end', None) is None:
                    raise
                end = e.data_end
                print('astrowrap/fssc_query: WARNING: FSSC data stop at MET %.0f, %.0f s before the '
                      'requested end' % (end, t1 - end))
                files = run_query(t0, end, roi, emin, emax, pdir, cache, verbose) if end > t0 else []
            with open(done, 'w') as f:
                f.write('%r\n' % end)
        end = float(open(done).read())
        files = sorted(os.path.join(pdir, f) for f in os.listdir(pdir) if f.endswith('.fits'))
    return files, end, (None if keep else pdir)


def get_range(tstart, tend, outfile, cache, roi=None, emin=EMIN, emax=EMAX, verbose=True):
    """extended FT1 (TRANSIENT020E and tighter, E >= 30 MeV) for [tstart, tend) within roi=(ra, dec, radius_deg)
    (None: all sky), written to outfile. Returns outfile, or None if there are no events."""
    import shutil
    import fssc
    roi = tuple(float(x) for x in roi) if roi else (0.0, 0.0, 180.0)
    emin, emax = max(float(emin), EMIN), min(float(emax), EMAX)
    files, temps, end = [], [], tend
    try:
        for t0, t1 in _pieces(tstart, tend, roi[2]):
            f, end, tmp = get_piece(t0, t1, roi, emin, emax, cache, verbose)
            files += f
            if tmp:
                temps.append(tmp)
            if end < t1:
                break                                   # no data after this on the server
        if not files:
            print('astrowrap/fssc_query: no events %.0f-%.0f' % (tstart, tend))
            return None
        n = fssc.cut('EXTENDEDFT1', files, tstart, end, outfile)
    finally:
        for t in temps:
            shutil.rmtree(t, ignore_errors=True)
    from astropy.io import fits
    with fits.open(outfile, mode='update') as h:      # the DSS time cut now spans the whole range
        for hdr in (h['EVENTS'].header,):
            for i in range(1, hdr.get('NDSKEYS', 0) + 1):
                if hdr.get('DSTYP%d' % i) == 'TIME' and hdr.get('DSVAL%d' % i) != 'TABLE':
                    hdr['DSVAL%d' % i] = '%.6f:%.6f' % (tstart, end)
        h[0].header['HISTORY'] = 'astrowrap: FSSC LAT Data Query API (Extended)'
    if verbose:
        print('astrowrap/fssc_query: EXTENDEDFT1 %.0f-%.0f roi %s: %d events from %d file(s)'
              % (tstart, end, roi, n, len(files)), flush=True)
    if n == 0:
        os.remove(outfile)
        return None
    return outfile


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('tstart', type=float)
    p.add_argument('tend', type=float)
    p.add_argument('outfile')
    p.add_argument('--roi', help='ra,dec,radius in degrees (default: all sky, in 24 h pieces)')
    p.add_argument('--emin', type=float, default=EMIN)
    p.add_argument('--emax', type=float, default=EMAX)
    p.add_argument('--cache', default=os.getenv('ASTROWRAP_FSSC_CACHE', 'fssc_weekly'))
    a = p.parse_args()
    roi = [float(x) for x in a.roi.split(',')] if a.roi else None
    sys.exit(0 if get_range(a.tstart, a.tend, a.outfile, a.cache, roi, a.emin, a.emax) else 1)
