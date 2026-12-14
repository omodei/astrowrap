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
* `fssc`: the FSSC weekly files at HEASARC (`python/fssc.py`), cut to the requested time range.
* `auto`: SLAC, but if any SLAC file in the range cannot be read, the **whole** range is taken from the FSSC.

**The FSSC photon files (also the "extended" ones) contain only the SOURCE class and above** (`evclass=128` and tighter); for those classes the events are identical to the SLAC ones (checked column by column). TRANSIENT classes (TRANSIENT020E, TRANSIENT010E, TRANSIENT015S, ...) are only in the SLAC files. For this reason `auto` never mixes SLAC and FSSC events in one file. FT2 and 1 s FT2 are identical in both.

The weekly files are cached in **ASTROWRAP_FSSC_CACHE** (default `<wdir>/fssc_weekly`); point several jobs to the same directory to download each week once. Sizes per week: extended FT1 ~0.4 GB, FT1 ~0.1 GB, 1 s FT2 ~0.08 GB, FT2 ~3 MB. The file of the current week is updated by the FSSC a few times a day (a few hours behind real time); a cached copy that stops before the requested end is downloaded again.

```
getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft1_ext.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type EXTENDEDFT1 --source auto
```
