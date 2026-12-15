#!/usr/bin/env python

import os, subprocess
import socket
import sys
from astropy.io import fits as pyfits

def runShellCommand(string,echo=False):
    # This is to substitute os.system, which is not working well
    # in the ipython notebook
    if(echo): print("\n%s\n" % string)
    try:
        retcode = subprocess.call(string, shell=True)
        if retcode < 0:
            print >>sys.stderr, "Child was terminated by signal", -retcode
        else:
            pass
        pass
    except OSError as e:
        print >>sys.stderr, "Execution failed:", e
        pass
    pass

SOURCES = ('slac', 'fssc', 'auto', 'archive')
# event classes whose events are all in the FSSC weekly files (SOURCE bit set): SOURCE, CLEAN,
# ULTRACLEAN, ULTRACLEANVETO, SOURCEVETO. Any other class (TRANSIENT*, TRANSIENT015S = 65536, ...)
# needs the LAT Data Query API.
WEEKLY_EVCLASSES = (128, 256, 512, 1024, 2048)


def _evclass(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None             # None, 'INDEF', ...: unknown

class astrowrap():
    ''' Emulate the astroserver using the datacatalog at SLAC.
    source (default: env ASTROWRAP_SOURCE, else 'slac'):
      slac  datacat + xrootd at SLAC (as before)
      fssc  the FSSC: EXTENDEDFT1 from the LAT Data Query API (fssc_query.py: TRANSIENT020E and
            tighter, E >= 30 MeV); FT1, FT2, FT2SECONDS from the weekly files (fssc.py)
      auto  SLAC; if any of the SLAC files cannot be read, the whole range from the FSSC
            (never a mix of the two in one file)
      archive  for evclass SOURCE or tighter (WEEKLY_EVCLASSES): the FSSC weekly files first, every
            type (FT1, EXTENDEDFT1, FT2, FT2SECONDS), from the cache or downloaded into it, so a local
            archive builds up and later jobs read it from disk; SLAC if the weekly files do not cover
            the range (current week not published yet, ...). Other classes or no evclass: as auto.
    evclass = the event class the data are for (e.g. 128 for P8R3_SOURCE). With the FSSC, EXTENDEDFT1
    comes from the weekly extended files (cached, so a local archive builds up) when evclass is
    SOURCE or tighter (WEEKLY_EVCLASSES), else (TRANSIENT classes, or evclass not given) from the
    LAT Data Query API. env ASTROWRAP_FSSC_EXTENDED=query|weekly forces one of the two.
    roi = (ra, dec, radius_deg) limits the FSSC query to a cone (default: all sky, queried in 24 h
    pieces). It is only used for the FSSC query: SLAC and weekly files are always all sky.
    FSSC files are cached in env ASTROWRAP_FSSC_CACHE, else <wdir>/fssc_weekly.'''
    def __init__(self, verbose = True,  wdir    = 'WDIR', source = None, roi = None, evclass = None):
        print('Initializing astrowrap...wdir=',wdir)
        self.wdir  = wdir
        self.verbose = verbose
        self.source = (source or os.getenv('ASTROWRAP_SOURCE') or 'slac').lower()
        if self.source not in SOURCES:
            raise ValueError('astrowrap: source must be one of %s, not %s' % (SOURCES, self.source))
        self.fssc_cache = os.getenv('ASTROWRAP_FSSC_CACHE') or os.path.join(wdir, 'fssc_weekly')
        self.roi = tuple(float(x) for x in roi) if roi else None
        self.evclass = _evclass(evclass)
        self.fssc_extended = (os.getenv('ASTROWRAP_FSSC_EXTENDED') or '').lower()
        if self.fssc_extended not in ('', 'query', 'weekly'):
            raise ValueError('astrowrap: ASTROWRAP_FSSC_EXTENDED must be query or weekly')
        if not self.fssc_extended:
            self.fssc_extended = 'weekly' if self.evclass in WEEKLY_EVCLASSES else 'query'
        self.failed = []            # SLAC files that could not be copied in the last getFiles()
        pass


    def myprint(self,msg):
        if self.verbose: print(msg)
        pass

    def checkFile(self, name, tstart, tend):
        # This simply check that the files have the desired lenght
        self.myprint("Checking file %s" % name)        
        data = pyfits.open(name)[1].data

        if 'TIME' in data.names:   
            TMIN=data.field('TIME').min()
            TMAX=data.field('TIME').max()
        elif 'STOP' in data.names: 
            TMAX=data.field('START').max()
            TMIN=data.field('STOP').min()
        else: raise NameError('Unrecognize field name in checkFile')
        DT0=tstart-TMIN
        if DT0<0:
            self.myprint("====> file probably incomplete. DT (START)= %.1f should be positive" % DT0)
            return False    
        
        DT1=TMAX-tend
        if DT1<0:
            self.myprint("====> file probably incomplete. DT (STOP)= %.1f should be positive" % DT1)
            return False
        
        self.myprint("====> file complete (%.1f - %.1f)" % (DT0,DT1))
        return True
    
    def getDataCatalogList(self,tstart, tend, group='EXTENDEDFT1',logicalPath='/Data/Flight/Level1/LPA'):
        if 'FT2' in group: logicalPath = '/Data/Flight/Reprocess/P310'
        if 'FT2SECONDS' in group: logicalPath = '/Data/Flight/Reprocess/P310'

        if 'P310' in logicalPath and tstart > 640619509: logicalPath = "/Data/Flight/Level1/LPA"  # Level one pipeline
        if 'P305' in logicalPath and tstart > 564939451: logicalPath = "/Data/Flight/Level1/LPA"  # Level one pipeline
        if 'P302' in logicalPath and tstart > 456835199: logicalPath = "/Data/Flight/Level1/LPA"  # Level one pipeline
        if 'P203' in logicalPath and tstart > 423447612: logicalPath = "/Data/Flight/Level1/LPA"  # Level one pipeline
        if 'P202' in logicalPath and tstart > 405333211: logicalPath = "/Data/Flight/Level1/LPA"  # Level one pipeline

        fileListName='%s/fileList%s' % (self.wdir,group)
        
        met_filter='nMetStop>=%s && nMetStart<%s' % (tstart,tend)
        app=os.getenv('DATACATALOG_EXE','/sdf/home/g/glast/a/datacat/prod/datacat')
        cmd='%s find --group %s --filter \'%s\' %s > %s' % (app,group,met_filter,logicalPath,fileListName)    
        runShellCommand(cmd,self.verbose)        
        return fileListName

    def getFiles(self,fileListName):
        
        tmpdir = '%s/tmp' %(self.wdir)
        runShellCommand('rm -rf %s' % tmpdir,self.verbose)
        runShellCommand('mkdir -p %s' % tmpdir,self.verbose)
        
        fileListFile = open(fileListName,'r')
        mylist       = fileListFile.readlines()
        mylist.sort()

        path_list=[]
        self.failed=[]
        
        shortName = fileListName[fileListName.rfind('/')+1:]    
        baseName= '%s_%06i.fits' 
        
        for i,ele in enumerate(mylist):
            base= baseName % (shortName,i)
            newFileName='%s/%s' % (tmpdir,base)
            if ('root:' in ele):
                cmd = 'xrdcp %s %s' % (ele.strip(),newFileName)
            else:
                cmd = 'cp %s %s' % (ele.strip(),newFileName)
                pass
            # check the copy: an unreadable file (xrootd I/O error) leaves no or a partial file
            if subprocess.call(cmd, shell=True) != 0 or not os.path.exists(newFileName):
                print('astrowrap: WARNING: could not copy %s' % ele.strip())
                self.failed.append(ele.strip())
                pass
            path_list.append(newFileName)
            pass
        return path_list
    
    
    def getFilesDataCatalog(self, tstart, tend, group, logicalPath='/Data/Flight/Level1/LPA',overwrite=False,outfile=None):
        import FTmerge as FTM        
        merging_alg={'FT2':FTM.ft2merge,
                     'FT2SECONDS':FTM.ft2merge,
                     'FT1':FTM.ft1merge,
                     'EXTENDEDFT1':FTM.ft1merge
        }
        
        
        runShellCommand('mkdir -p %s' % self.wdir,self.verbose)
        file_out_name='%s_%.0f_%.0f.fits' %(group,tstart,tend)
        if self.roi and self.source != 'slac' and group == 'EXTENDEDFT1' and self.fssc_extended == 'query':
            file_out_name='%s_%.0f_%.0f_roi%.2f_%.2f_%.1f.fits' %((group,tstart,tend)+self.roi)
        file_out_path='%s/%s' %(self.wdir,file_out_name)
        if os.path.exists(file_out_path) and not overwrite:return file_out_path
        # ################################
        if self.source == 'fssc':
            return self.getFilesFSSC(tstart, tend, group, file_out_path, outfile)
        if self.source == 'archive' and self.evclass in WEEKLY_EVCLASSES:
            res = self.getFilesArchive(tstart, tend, group, file_out_path, outfile)
            if res is not None:
                return res
            print('astrowrap: taking %s %.0f-%.0f from SLAC' % (group, tstart, tend))
        path_list = self.getFiles(self.getDataCatalogList(tstart,tend,group,logicalPath))
        if self.failed and self.source in ('auto', 'archive'):
            print('astrowrap: %d of %d SLAC files unreadable: taking %s %.0f-%.0f from the FSSC instead'
                  % (len(self.failed), len(path_list), group, tstart, tend))
            runShellCommand('rm -rf %s/tmp' % self.wdir, self.verbose)
            return self.getFilesFSSC(tstart, tend, group, file_out_path, outfile)
        if len(path_list)==0:
                file_out_path = None
        elif len(path_list)==1:
                cmd='cp %s %s' %(path_list[0],file_out_path)
                runShellCommand(cmd,self.verbose)
        else:
                merging_alg[group](path_list,file_out_path)            
                pass
        if outfile is not None: 
                runShellCommand('mv %s %s' %(file_out_path,outfile))
                file_out_path=outfile
                pass
        tmpdir = '%s/tmp' %(self.wdir)
        runShellCommand('rm -rf %s' % tmpdir,self.verbose)
        return file_out_path

    def getFilesArchive(self, tstart, tend, group, file_out_path, outfile=None):
        """source=archive, SOURCE class or tighter: the range from the FSSC weekly files if they
        cover it all (cached, or downloaded into the cache), else None."""
        import fssc
        print('astrowrap: %s from the FSSC weekly files first (archive, evclass %s)' % (group, self.evclass))
        try:
            res = fssc.get_range(tstart, tend, group, file_out_path, self.fssc_cache,
                                 verbose=self.verbose, complete=True)
        except Exception as e:                       # network, HEASARC down, bad file, ...
            print('astrowrap: WARNING: FSSC weekly files: %s: %s' % (type(e).__name__, e))
            res = None
        if res is not None and outfile is not None:
            runShellCommand('mv %s %s' % (res, outfile))
            res = outfile
        return res

    def getFilesFSSC(self, tstart, tend, group, file_out_path, outfile=None):
        if group == 'EXTENDEDFT1':
            print('astrowrap: EXTENDEDFT1 from the FSSC %s (evclass %s)'
                  % ('LAT Data Query API' if self.fssc_extended == 'query' else 'weekly files', self.evclass))
        if group == 'EXTENDEDFT1' and self.fssc_extended == 'query':
            import fssc_query
            res = fssc_query.get_range(tstart, tend, file_out_path, self.fssc_cache, roi=self.roi,
                                       verbose=self.verbose)
        else:
            import fssc
            res = fssc.get_range(tstart, tend, group, file_out_path, self.fssc_cache, verbose=self.verbose)
        if res is not None and outfile is not None:
            runShellCommand('mv %s %s' % (res, outfile))
            res = outfile
        return res
    
if __name__=='__main__':
    import os,sys
    import argparse
    '''
    ./getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft2.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type FT2 --verbose 1 --overwrite 1
    ./getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft2_1sec.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type FT2SECONDS --verbose 1 --overwrite 1
    ./getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft1.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type FT1 --verbose 1 --overwrite 1
    ./getLATFitsFiles.py --wdir TMP/SRC --outfile TMP/pippo_ft1_ext.fits --minTimestamp 565660805.000 --maxTimestamp 565747205.000 --type EXTENDEDFT1 --verbose 1 --overwrite 1
    '''
    _logicalPath = '/Data/Flight/Reprocess/P305' 
    parser = argparse.ArgumentParser(description='Emulating the astroserver by wrapping the datacatalog')
    parser.add_argument('--wdir', type=str, help='Name of the working dir where all the interidiate files are saved',default=os.getenv('OUTDIR','OUTDIR'),required=False)
    parser.add_argument('--outfile',type=str,help='Name of the output file',required=True)
    parser.add_argument('--minTimestamp',type=float,help='Minimum MET',required=True)
    parser.add_argument('--maxTimestamp',type=float,help='Maximum MET',required=True)
    parser.add_argument('--type',type=str,help='Type of the files',choices=['FT2', 'FT2SECONDS', 'FT1','EXTENDEDFT1'],required=True)
    parser.add_argument('--verbose',type=bool,help='Verbose or silent output',  choices=[0,1],required=False,default=0)
    parser.add_argument('--overwrite',type=bool,help='Overwrite if existsing?', choices=[0,1],required=False,default=0)
    parser.add_argument('--source',type=str,help='slac (datacat+xrootd), fssc (FSSC: EXTENDEDFT1 from the LAT Data Query API, TRANSIENT020E and tighter, E>=30 MeV; the rest from the weekly files) auto (FSSC if a SLAC file is unreadable) or archive (SOURCE class and tighter, see --evclass: FSSC weekly files first, cached; otherwise as auto). Default: $ASTROWRAP_SOURCE or slac',choices=SOURCES,required=False,default=None)
    parser.add_argument('--evclass',type=int,help='event class the data are for (e.g. 128): with the FSSC, SOURCE or tighter takes EXTENDEDFT1 from the cached weekly files, else from the LAT Data Query API',required=False,default=None)
    parser.add_argument('--roi',type=str,help='ra,dec,radius (deg): cone for the FSSC query of EXTENDEDFT1 (default all sky; SLAC data are always all sky)',required=False,default=None)
    args=parser.parse_args()
    if args.minTimestamp<args.maxTimestamp: 
        roi=[float(x) for x in args.roi.split(',')] if args.roi else None
        aw=astrowrap(args.verbose,args.wdir,source=args.source,roi=roi,evclass=args.evclass)
        flag=False
        if os.path.exists(args.outfile): flag=aw.checkFile(args.outfile,args.minTimestamp,args.maxTimestamp)
        if (flag==False or args.overwrite):
            file_out_path=aw.getFilesDataCatalog(args.minTimestamp,args.maxTimestamp, args.type, logicalPath=_logicalPath,overwrite=args.overwrite)
            if file_out_path is None: sys.exit('no data found')
            runShellCommand('mv %s %s' %(file_out_path,args.outfile))
            pass
        pass
    
