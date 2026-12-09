# Test fixture: a minimal TASKING tool as projects keep it in site_scons/site_tools.
# It uses the features that hide commands in a dry run: *COMSTR and TEMPFILE.
import os
from SCons.Script import Builder


def generate(env):
    env['CTC'] = os.environ.get('CLANGD_GEN_TEST_CTC', 'C:/TASKING/TriCore v6.3r1/ctc/bin/cctc.exe')
    env['INCPREFIX'] = '-I'
    env['INCSUFFIX'] = ''
    env['CPPDEFPREFIX'] = '-D'
    env['CPPDEFSUFFIX'] = ''
    env['CTCFLAGS'] = ['-Ctc37x', '--core=tc1.6.2', '--iso=99']
    env['CTCCOM'] = '"$CTC" $CTCFLAGS $_CPPINCFLAGS $_CPPDEFFLAGS -c -o $TARGET $SOURCE'
    env['CTCCOMSTR'] = 'Compiling $SOURCE'
    env['MAXLINELENGTH'] = 40          # force TEMPFILE for every compile
    env['TEMPFILEPREFIX'] = '-f'       # cctc reads options from a file with -f
    env['BUILDERS']['TaskingObject'] = Builder(action="${TEMPFILE('$CTCCOM', '$CTCCOMSTR')}",
                                               suffix='.o', src_suffix='.c')


def exists(env):
    return True
