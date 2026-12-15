# astrowrap
Wrapper of the astroserver using the data catalog

### Author: Nicola Omodei (nicola.omodei@gmail.com)
```
usage: getLATFitsFiles.py [-h] [--wdir WDIR] --outfile OUTFILE --minTimestamp
                          MINTIMESTAMP --maxTimestamp MAXTIMESTAMP --type
                          {FT2,FT2SECONDS,FT1,EXTENDEDFT1} [--verbose {0,1}]
                          [--overwrite {0,1}]

Emulating the astroserver by wrapping the datacatalog

optional arguments:
  -h, --help            show this help message and exit
  --wdir WDIR           Name of the working dir where all the interidiate
                        files are saved
  --outfile OUTFILE     Name of the output file
  --minTimestamp MINTIMESTAMP
                        Minimum MET
  --maxTimestamp MAXTIMESTAMP
                        Maximum MET
  --type {FT2,FT2SECONDS,FT1,EXTENDEDFT1}
                        Type of the files
  --verbose {0,1}       Verbose or silent output
  --overwrite {0,1}     Overwrite if existsing?
```
Make sute the python directory is addded to your $PATH

The environment variable **DATACATALOG_EXE** needs to point to the datacatalog application. If you don't define it, it points to the datacatalog app at SLAC in S3DF : `/sdf/home/g/glast/a/datacat/prod/datacat`. 
If you want to change it, add this to your setup:
```
export DATACATALOG_EXE=_new_datacatalog_app_path_
```
##Examples:
The following examples downloads an FT2 file:

```
getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft2.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type FT2 --verbose 1 --overwrite 1
```
An FT2 file with 1 second cadence:
```
getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft2_1sec.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type FT2SECONDS --verbose 1 --overwrite 1
```
A FT1 file and an extended FT1 file:
```getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft1.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type FT1 --verbose 1 --overwrite 1
```
An extended FT1 file:
```
./getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft1_ext.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type EXTENDEDFT1 --verbose 1 --overwrite 1
 ```
Note that no extra selection are made, so the FT1 files will always contain the full sky, and the full energy range. Subsequent selection cut needs to be independently done with gtselect, gtmktime, etc...

To decide which FT1 you need to retrieve, please ahve a look here:
https://fermi.gsfc.nasa.gov/ssc/data/analysis/documentation/Cicerone/Cicerone_Data/LAT_DP.html

## Data source: SLAC or FSSC
`--source` (or the environment variable **ASTROWRAP_SOURCE**, or `astrowrap(source=...)` in python) chooses where the data come from:

* `slac` (default): datacat + xrootd at SLAC, as before. A file that cannot be read is now reported (`astrowrap: WARNING: could not copy ...`).
* `fssc`: the FSSC. **FT1, FT2, FT2SECONDS** come from the FSSC weekly files at HEASARC (`python/fssc.py`), cut to the requested time range. **EXTENDEDFT1** depends on the event class the data are for (`--evclass`, or `astrowrap(evclass=...)`; GtGRB passes the class of its IRF):
  * SOURCE or tighter (128, 256, 512, 1024, 2048): the **weekly extended files**, cached, so a local archive builds up and later jobs read it from disk;
  * a TRANSIENT class, or no evclass given: the [LAT Data Query REST API](https://fermi.gsfc.nasa.gov/ssc/data/access/lat/lat_data_query_doc.html) (`python/fssc_query.py`), which keeps the TRANSIENT classes.

  `ASTROWRAP_FSSC_EXTENDED=query` or `weekly` forces one of the two.
* `auto`: SLAC, but if any SLAC file in the range cannot be read, the **whole** range is taken from the FSSC (never a mix of the two in one file).
* `archive`: for the SOURCE class and tighter (`--evclass` 128, 256, 512, 1024, 2048; GtGRB passes the class of its IRF), **the FSSC weekly files first** for every type (FT1, EXTENDEDFT1, FT2, FT2SECONDS): read from the cache, or downloaded into it, so a local archive builds up and later jobs read it from disk without touching SLAC. If the weekly files do not cover the whole range (the current week is a few hours behind real time, a week not published, HEASARC unreachable), the range is taken from SLAC, as `auto`. Other classes (TRANSIENT) or no evclass: exactly as `auto`.

### EXTENDEDFT1 from the LAT Data Query API
The "Extended" query output has the events with **E >= 30 MeV in TRANSIENT100 or TRANSIENT015S** (EVENT_CLASS mask 65544). Compared event by event with the SLAC EXTENDEDFT1 files (6 h, all sky):

* TRANSIENT020E, TRANSIENT010E, TRANSIENT015S, SOURCE and tighter: the **same events**, with the same values in every column;
* not in the FSSC: events below 30 MeV and looser ones (e.g. TRANSIENT100E only), which are only in the SLAC files;
* the FSSC files have 27 more columns (`Pt*`, `WP8*`, ...).

Server rules: all-sky queries are limited to 24 h (longer ranges are queried in 24 h pieces); a range past the end of the server data is cut there, with a warning. `--roi ra,dec,radius` (or `astrowrap(roi=(ra, dec, radius))`) limits the query to a cone: much smaller and faster than all sky (a 15 deg cone for 6 h: 1 MB instead of 49 MB). The cone only applies to the FSSC query: SLAC and weekly files are always all sky.

Each query piece is cached in `<ASTROWRAP_FSSC_CACHE>/queries/` and reused by later jobs (pieces ending in the last 2 days are not cached: the server may still be receiving data). At most `ASTROWRAP_FSSC_QUERY_SLOTS` (default 2) queries are in flight per cache directory, whatever the number of jobs, and the status is polled every 20 s: the FSSC blocks addresses that poll too often (HTTP 403). Other settings: `ASTROWRAP_FSSC_QUERY_PIECE` (cone queries, default 7 days per piece), `ASTROWRAP_FSSC_QUERY_TIMEOUT` (default 7200 s).

### Weekly files
**The FSSC weekly photon files (also the "extended" ones) contain only the SOURCE class and above** (`evclass=128` and tighter); for those classes the events are identical to the SLAC ones (checked column by column). FT2 and 1 s FT2 are identical in both.

The weekly files are cached in **ASTROWRAP_FSSC_CACHE** (default `<wdir>/fssc_weekly`); point several jobs to the same directory to download each week once. Sizes per week: extended FT1 ~0.4 GB, FT1 ~0.1 GB, 1 s FT2 ~0.08 GB, FT2 ~3 MB. The file of the current week is updated by the FSSC a few times a day (a few hours behind real time); a cached copy that stops before the requested end is downloaded again.

```
getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft1_ext.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type EXTENDEDFT1 --source auto
getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/crab_ft1_ext.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type EXTENDEDFT1 --source fssc --roi 83.63,22.01,10
```
