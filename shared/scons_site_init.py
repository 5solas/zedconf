# clangd-gen hook for SCons (Python 2.7 and 3.x, SCons 2.x - 4.x).
#
# clangd-gen runs:   scons -n -Q --site-dir=<clangd-gen data>/scons-site
# and copies this file there as site_init.py. Nothing is written into the project:
# with -n (dry run) SCons runs no command and does not write .sconsign.
#
# The hook makes the dry run print the real command of EVERY compile step:
#  1. every target counts as out of date (like AlwaysBuild), so an already
#     built project still prints all commands;
#  2. *COMSTR (e.g. CCCOMSTR = "Compiling $SOURCE") is ignored when printing,
#     so the real command line is shown;
#  3. ${TEMPFILE(...)} returns the full command instead of "@tmpfile", so no
#     temporary file is needed and every flag is visible;
#  4. the signature database (.sconsign.dblite) goes to $CLANGD_GEN_SCONSIGN, a
#     temporary folder outside the project, even if SConstruct calls SConsignFile():
#     SCons opens it in "create" mode even in a dry run, and with (1) the
#     signatures are not needed;
#  5. no .pyc / __pycache__ next to the project's site_scons modules.
# --site-dir replaces SCons' normal site_scons search, so the hook then loads the
# project's own site_scons (custom tools such as a TASKING tool) as usual.
#
# Keep this file valid Python 2.7: no f-strings, no print function needed.
import os
import sys

import SCons.Action
import SCons.Platform
import SCons.SConsign
import SCons.Script.Main


def _clangd_gen_patch():
    main = SCons.Script.Main

    # 1. always out of date
    build_task = main.BuildTask
    original_make_ready = build_task.make_ready

    def make_ready(self):
        for t in self.targets:
            try:
                t.always_build = 1
            except Exception:
                pass
        return original_make_ready(self)

    build_task.make_ready = make_ready

    # 2. print the command, not *COMSTR. In SCons, cmdstr None means "print
    #    nothing"; the "no COMSTR given" value is the private SCons.Action._null.
    no_comstr = getattr(SCons.Action, "_null", None)
    if no_comstr is not None:
        command_action = SCons.Action.CommandAction
        original_strfunction = command_action.strfunction

        def strfunction(self, *args, **kw):
            saved = getattr(self, "cmdstr", no_comstr)
            if saved is None:  # the project asked for silence: keep it
                return original_strfunction(self, *args, **kw)
            self.cmdstr = no_comstr
            try:
                return original_strfunction(self, *args, **kw)
            finally:
                self.cmdstr = saved

        command_action.strfunction = strfunction

    # 3. no temp files: TEMPFILE gives back the plain command
    munge = getattr(SCons.Platform, "TempFileMunge", None)
    if munge is not None:
        def call(self, target, source, env, for_signature):
            return self.cmd

        munge.__call__ = call

    # 4. signature database outside the project
    sconsign = os.environ.get("CLANGD_GEN_SCONSIGN")
    if sconsign:
        original_file = SCons.SConsign.File

        def sconsign_file(name=None, dbm_module=None):
            original_file(sconsign)

        SCons.SConsign.File = sconsign_file
        original_file(sconsign)

    # 5. no bytecode files in the project
    sys.dont_write_bytecode = True

    # 6. the project's own site_scons, as SCons would load it without --site-dir
    topdir = os.getcwd()
    load_all = getattr(main, "_load_all_site_scons_dirs", None)
    if load_all is not None:
        load_all(topdir)
    else:
        main._load_site_scons_dir(topdir)


_clangd_gen_patch()
