import sys
from script_parameters import ScriptLocalParameters

def command(args):
    options = ScriptLocalParameters(args)
    if options.debug: print(options)

    cmd = []
    if options.workdir:
        if options.isTmpDir:
            if options.Windows:
                cmd.append("cd /d %s\n" % options.workdir)
            else:
                cmd.append("cd %s;" % options.workdir)
        else:
            if options.Windows:
                cmd.append("mkdir %s" % options.workdir);
                cmd.append("cd /d %s\n" % options.workdir)
            else:
                cmd.append("mkdir -p %s && cd %s;" % (options.workdir, options.workdir))

    if sys.platform == 'darwin':
        # macOS: the command is run by system() through /bin/sh, which is protected
        # by SIP: dyld removes DYLD_* when it starts, and SALOME_Container would not
        # find the component libraries. An assignment written in the command line
        # is set again by the shell for the container.
        import os
        from shlex import quote
        dyld_path = os.environ.get("DYLD_LIBRARY_PATH", "")
        if dyld_path:
            cmd.append("DYLD_LIBRARY_PATH=%s" % quote(dyld_path))
    cmd.append(options.container)
    cmd.append(options.container_name)

    return " ".join(cmd)