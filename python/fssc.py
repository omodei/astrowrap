#!/usr/bin/env python
"""
LAT data from the FSSC weekly files (HEASARC), as an alternative to the SLAC datacat + xrootd.

    type (datacat group)  FSSC weekly product
    EXTENDEDFT1           weekly/extended/lat_extend_weekly_wNNN_p305_v001.fits
    FT1                   weekly/photon/lat_photon_weekly_wNNN_p305_v001.fits
    FT2SECONDS            weekly/1s_spacecraft/lat_1sec_spacecraft_weekly_wNNN_p310_v001.fits
    FT2                   weekly/spacecraft/lat_spacecraft_weekly_wNNN_p310_v001.fits

IMPORTANT: the FSSC photon files (also the "extended" ones) contain only the SOURCE class and
above (EVENT_CLASS bit 7). The SLAC EXTENDEDFT1 files also contain the TRANSIENT classes. Events
selected with evclass=128 (P8R3_SOURCE) or tighter are identical in the two; TRANSIENT020E,
TRANSIENT010E, TRANSIENT015S, ... are not in the weekly files: fssc_query.py takes them from the
FSSC LAT Data Query API instead (astrowrap does so for EXTENDEDFT1 by default).

Weekly files are kept in a cache directory (ASTROWRAP_FSSC_CACHE, default <wdir>/fssc_weekly) and
reused. The file of the current week grows during the week (FSSC updates it a few times a day): a
cached weekly file that does not reach the requested stop time is downloaded again.
Sizes: extended ~0.4 GB/week, photon ~0.1 GB, 1 s spacecraft ~0.08 GB, spacecraft ~3 MB.
"""
import os
import sys

import numpy as np
from astropy.io import fits

FSSC_URL = os.getenv('ASTROWRAP_FSSC_URL', 'https://heasarc.gsfc.nasa.gov/FTP/fermi/data/lat/weekly')
PRODUCTS = {                    # group: (sub dir, file pattern, data extension)
    'EXTENDEDFT1': ('extended', 'lat_extend_weekly_w%03d_p305_v001.fits', 'EVENTS'),
    'FT1': ('photon', 'lat_photon_weekly_w%03d_p305_v001.fits', 'EVENTS'),
    'FT2SECONDS': ('1s_spacecraft', 'lat_1sec_spacecraft_weekly_w%03d_p310_v001.fits', 'SC_DATA'),
    'FT2': ('spacecraft', 'lat_spacecraft_weekly_w%03d_p310_v001.fits', 'SC_DATA'),
}
# FSSC weeks start on Thursdays 00:00 UTC; week 9 starts at MET 239155200 (checked on the headers).
# Leap seconds move the edges by a few s: weeks are matched with a margin and checked on TSTART/TSTOP.
WEEK0_MET, WEEK0, WEEK_S, MARGIN = 239155200.0, 9, 604800.0, 120.0


def week_of(met):
    return WEEK0 + int((met - WEEK0_MET) // WEEK_S)


def _tstop(path):
    try:
        return fits.getheader(path, 0)['TSTOP']
    except Exception:
        return None                                     # unreadable/truncated: download again


def download(group, week, cache, need_until=None, verbose=True):
    """path of the weekly file (downloaded if not cached, or if the cached one stops before
    need_until), or None if the FSSC does not have it (yet)."""
    import fcntl
    import requests
    sub, pattern, _ = PRODUCTS[group]
    name = pattern % week
    dest = os.path.join(cache, name)

    def cached():
        t = _tstop(dest) if os.path.exists(dest) else None
        return t is not None and (need_until is None or t >= need_until - MARGIN)

    if cached():
        return dest
    os.makedirs(cache, exist_ok=True)
    # Several jobs may want the same week at once: one downloads, the others wait on the lock
    # and then find the file in the cache.
    with open(dest + '.lock', 'a') as lock:
        fcntl.lockf(lock, fcntl.LOCK_EX)
        if cached():
            return dest
        url = '%s/%s/%s' % (FSSC_URL, sub, name)
        if verbose:
            print('astrowrap/fssc: downloading %s' % url, flush=True)
        part = '%s.part%d' % (dest, os.getpid())
        try:
            with requests.get(url, stream=True, timeout=120) as r:
                if r.status_code == 404:
                    return dest if os.path.exists(dest) else None
                r.raise_for_status()
                with open(part, 'wb') as f:
                    for block in r.iter_content(1 << 22):
                        f.write(block)
            os.chmod(part, 0o644)                       # readable by all, whatever the job's umask
            os.replace(part, dest)
        finally:
            if os.path.exists(part):
                os.remove(part)
    return dest


def cut(group, weekly_files, t0, t1, dest):
    """write the rows of the weekly file(s) in [t0, t1) to dest (FT1: TIME in range; FT2: the
    intervals overlapping it), sorted by time; returns the number of rows.
    Memory: the output table is allocated once and filled one column at a time, so the peak is
    about one copy of the selected rows plus one column (a 5-day extended FT1 cut from two weekly
    files used to need several copies, more than the 4 GB of a monitor job)."""
    ext = PRODUCTS[group][2]
    hdus = [fits.open(w, memmap=True) for w in weekly_files]
    try:
        sel, keys, gtis = [], [], []
        key = 'TIME' if ext == 'EVENTS' else 'START'
        for h in hdus:
            d = h[ext].data
            if ext == 'EVENTS':
                m = (d['TIME'] >= t0) & (d['TIME'] < t1)
            else:
                m = (d['STOP'] > t0) & (d['START'] < t1)
            idx = np.nonzero(m)[0]
            sel.append(idx)
            keys.append(np.array(d[key][idx]))
            if 'GTI' in h:
                g = h['GTI'].data
                gtis += [(max(a, t0), min(b, t1)) for a, b in zip(g['START'], g['STOP']) if b > t0 and a < t1]
        first = hdus[0]
        nrows = int(sum(len(i) for i in sel))
        # sorted by time, as in the SLAC files (the FSSC query files are not); usually already sorted
        allkeys = np.concatenate(keys)
        order = None if np.all(allkeys[1:] >= allkeys[:-1]) else np.argsort(allkeys, kind='stable')
        del keys, allkeys
        # empty output table with the same column definitions (no data attached: a ColDefs taken
        # from the input file would copy its rows), then one column at a time, through the decoded
        # arrays (logical columns are 'T'/'F' bytes in the raw storage)
        defs = fits.ColDefs([fits.Column(name=c.name, format=c.format, unit=c.unit, dim=c.dim,
                                         null=c.null, bscale=c.bscale, bzero=c.bzero, disp=c.disp)
                             for c in first[ext].columns])
        table = fits.BinTableHDU.from_columns(defs, nrows=nrows, header=first[ext].header.copy(), name=ext)
        rows = table.data
        for c in first[ext].columns:
            col = np.concatenate([h[ext].data[c.name][i] for h, i in zip(hdus, sel)])
            rows[c.name][:] = col if order is None else col[order]
            del col
            for h in hdus:      # astropy keeps the decoded column (bits, logicals) of the whole weekly file
                getattr(h[ext].data, '_converted', {}).pop(c.name, None)
        out = [fits.PrimaryHDU(header=first[0].header.copy()), table]
        if 'GTI' in first:
            out.append(fits.BinTableHDU.from_columns(
                [fits.Column(name='START', format='D', unit='s', array=[a for a, _ in gtis]),
                 fits.Column(name='STOP', format='D', unit='s', array=[b for _, b in gtis])],
                header=first['GTI'].header.copy(), name='GTI'))
        if ext == 'SC_DATA' and nrows:                  # FT2: keep the true span of the rows
            t0, t1 = float(rows['START'].min()), float(rows['STOP'].max())
        for hdu in out:
            hdu.header['TSTART'], hdu.header['TSTOP'] = t0, t1
        out[0].header['FILENAME'] = os.path.basename(dest)
        out[0].header['HISTORY'] = 'astrowrap: cut from FSSC %s' % \
                                   ','.join(os.path.basename(w) for w in weekly_files)
        fits.HDUList(out).writeto(dest + '.part', overwrite=True, output_verify='silentfix')
        os.replace(dest + '.part', dest)
        return nrows
    finally:
        for h in hdus:
            h.close()


def get_range(tstart, tend, group, outfile, cache, verbose=True, complete=False):
    """FSSC data of type `group` for [tstart, tend) written to outfile. Returns outfile, or None if
    the FSSC has no data in the range. Warns if the FSSC data stop before tend (recent data that
    the FSSC has not received yet). complete=True: None (nothing written) unless the weekly files
    cover the whole range, i.e. every week it overlaps is there and the last one reaches tend."""
    if group not in PRODUCTS:
        raise ValueError('FSSC: unknown type %s (one of %s)' % (group, ', '.join(PRODUCTS)))
    weeks = range(week_of(tstart - MARGIN), week_of(tend + MARGIN) + 1)
    files = [f for f in (download(group, w, cache, need_until=min(tend, (w + 1 - WEEK0) * WEEK_S + WEEK0_MET),
                                  verbose=verbose) for w in weeks) if f]
    if not files:
        print('astrowrap/fssc: no FSSC weekly file for weeks %s' % list(weeks))
        return None
    if complete:
        have = set(os.path.basename(f) for f in files)
        needed = range(week_of(tstart), week_of(tend - 1e-3) + 1)        # weeks overlapping the range
        missing = [w for w in needed if PRODUCTS[group][1] % w not in have]
        last = _tstop(files[-1])
        if missing or last is None or last < tend - MARGIN:
            print('astrowrap/fssc: %s %.0f-%.0f not complete in the FSSC weekly files (%s)'
                  % (group, tstart, tend, 'missing weeks %s' % missing if missing else
                     'data stop at MET %.0f' % (last or 0)), flush=True)
            return None
    n = cut(group, files, tstart, tend, outfile)
    if verbose:
        print('astrowrap/fssc: %s %.0f-%.0f: %d rows from %s' % (group, tstart, tend, n,
              ', '.join(os.path.basename(f) for f in files)), flush=True)
    if n == 0:
        os.remove(outfile)
        return None
    last = _tstop(files[-1])
    if last is not None and last < tend - MARGIN:
        print('astrowrap/fssc: WARNING: FSSC data stop at MET %.0f, %.0f s before the requested end'
              % (last, tend - last))
    return outfile


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('tstart', type=float)
    p.add_argument('tend', type=float)
    p.add_argument('type', choices=sorted(PRODUCTS))
    p.add_argument('outfile')
    p.add_argument('--cache', default=os.getenv('ASTROWRAP_FSSC_CACHE', 'fssc_weekly'))
    a = p.parse_args()
    sys.exit(0 if get_range(a.tstart, a.tend, a.type, a.outfile, a.cache) else 1)
