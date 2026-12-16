#!/usr/bin/env python3
# Copyright (C) 2007-2026  CEA, EDF, OPEN CASCADE
#
# This library is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 2.1 of the License, or (at your option) any later version.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public
# License along with this library; if not, write to the Free Software
# Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307 USA
#
# See http://www.salome-platform.org/ or email : webmaster.salome@opencascade.com
#

"""
macOS specific helpers of the SALOME launcher, servers and test drivers.
Imported only when sys.platform == 'darwin'.
"""

import os
import signal
import subprocess
import sys
import time
from contextlib import suppress

# ---------------------------------------------------------------------------
# Ports
# ---------------------------------------------------------------------------

def isPortBound(port):
    """
    Tell whether a TCP port is in use, by trying to bind it.
    :param port : port number
    :return True if the port cannot be bound
    Linux uses psutil.net_connections(), which raises AccessDenied on macOS
    unless run as root. Also true for a port in TIME_WAIT (more conservative).
    """
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(('', port))
        except OSError:
            return True
    return False

def purgeStalePorts(config, grace=120):
    """
    Remove from the PortManager registry the ports of sessions that died without
    calling releasePort() (killed on timeout, omniNames failed to start...).
    A port is stale if nothing listens on it and its omniORB configuration file
    is missing or older than `grace` seconds.
    :param config : PortManager registry {application path: [ports]}, modified in place
    :param grace  : age in seconds under which a session is considered as starting
    :return list of the removed ports
    """
    from salome_utils import generateFileName
    omniorbUserPath = os.getenv("OMNIORB_USER_PATH")
    kwargs = {"with_username": True} if omniorbUserPath is not None else {}
    stale = []
    for ports in config.values():
        for port in list(ports):
            if isPortBound(port):
                continue
            if omniorbUserPath is not None:
                cfg = generateFileName(omniorbUserPath, prefix="omniORB", extension="cfg", hidden=True,
                                       with_hostname=True, with_port=port, **kwargs)
                with suppress(OSError):
                    if time.time() - os.path.getmtime(cfg) < grace:
                        continue
            ports.remove(port)
            stale.append(port)
    return sorted(stale)

def getOmniNamesPid(port):
    """
    Get the PID of the omniNames process listening on a port.
    :param port : port number
    :return PID, or None if not found
    Linux scans psutil.net_connections() (root only on macOS): here only the
    connections of the omniNames processes are read.
    """
    import psutil
    for p in psutil.process_iter(['pid', 'name']):
        if not (p.info['name'] or '').startswith('omniNames'):
            continue
        with suppress(psutil.AccessDenied, psutil.NoSuchProcess):
            connections = getattr(p, 'net_connections', None) or p.connections
            if any(str(c.laddr.port) == str(port) for c in connections(kind='inet')):
                return p.pid
    return None

def waitPortInfo(queue, process):
    """
    Wait for the result of the process searching a free port.
    :param queue   : multiprocessing queue filled by the process
    :param process : multiprocessing process
    :return the object put in the queue
    Raise RuntimeError if the process died without result (Linux waits forever).
    """
    import queue as queue_module
    while process.is_alive():
        with suppress(queue_module.Empty):
            return queue.get(timeout=1)
    try:
        return queue.get(timeout=1) # put just before the end of the process
    except queue_module.Empty:
        process.join()
        raise RuntimeError("No port obtained for the naming service (exit code %s), see the error above" % process.exitcode)

# ---------------------------------------------------------------------------
# Environment (SIP)
# ---------------------------------------------------------------------------
# System programs (/bin/sh, /usr/bin/env...) are protected by SIP: dyld removes
# the DYLD_* variables when they start. LD_LIBRARY_PATH is kept.

def pythonExecutable():
    """
    Get the Python interpreter to start a Python script in a subprocess.
    :return path of the interpreter
    In a Python embedded in a C++ program (container), sys.executable is the
    program itself on macOS, whereas it is python3 on Linux.
    """
    exe = sys.executable
    if os.path.basename(exe).startswith("python"):
        return exe
    version = "python{}.{}".format(*sys.version_info[:2])
    candidates = [os.environ.get("SALOME_PYTHON", ""),
                  os.path.join(sys.base_exec_prefix, "bin", version),
                  os.path.join(sys.base_exec_prefix, "bin", "python3"),
                  os.path.join(os.environ.get("PYTHON_ROOT_DIR", ""), "bin", "python3")]
    for candidate in candidates:
        if os.path.basename(candidate).startswith("python") and \
           os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    import shutil
    return shutil.which("python3") or "python3"

def dyldAssignment():
    """
    Get the assignment to write before a program in a shell command line, so
    that the shell (protected by SIP) sets DYLD_LIBRARY_PATH again for it.
    :return "DYLD_LIBRARY_PATH=<quoted value>", or "" if the variable is not set
    """
    from shlex import quote
    value = os.environ.get("DYLD_LIBRARY_PATH", "")
    return "DYLD_LIBRARY_PATH=%s" % quote(value) if value else ""

def libraryPathEnv():
    """
    Get the "env VAR=value" prefix giving the library paths to a program run
    in an xterm (debug mode).
    :return command prefix as a list
    LD_LIBRARY_PATH is filled too: it is not removed by SIP.
    """
    dyld = os.getenv("DYLD_LIBRARY_PATH", "")
    return ['env', 'DYLD_LIBRARY_PATH=' + dyld,
            'DYLD_FALLBACK_LIBRARY_PATH=' + os.getenv("DYLD_FALLBACK_LIBRARY_PATH", ""),
            'LD_LIBRARY_PATH=' + dyld]

# ---------------------------------------------------------------------------
# Test drivers
# ---------------------------------------------------------------------------
# SALOME servers are daemonized (setsid): killing a test does not kill the
# session it started, which keeps its port. The tests are run in their own
# process group, and the sessions they leave are killed.

def startInProcessGroup(command):
    """
    Start a test in its own process group, output captured.
    :param command : command as a list
    :return subprocess.Popen object (its pid is the process group id)
    PYTHONFAULTHANDLER is set: see dumpProcessGroup().
    """
    env = dict(os.environ)
    env.setdefault("PYTHONFAULTHANDLER", "1")
    return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True, env=env)

def killProcessGroup(process, grace=5):
    """
    Kill a test and all the processes of its group: SIGTERM, then SIGKILL.
    :param process : subprocess.Popen object started by startInProcessGroup(), or None
    :param grace   : seconds left to the test to end after SIGTERM
    """
    if process is None:
        return
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGTERM)
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=grace)
    time.sleep(0.5) # other members of the group handle SIGTERM
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)

def dumpProcessGroup(pgid):
    """
    Print the processes of a test (group and descendants) and make the Python
    ones print their stack (SIGABRT + PYTHONFAULTHANDLER). Used on timeout.
    :param pgid : process group id of the test
    """
    ps = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid=,stat=,etime=,command="],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True).stdout
    procs = [line.split(None, 5) for line in ps.splitlines()]
    procs = [(int(f[0]), int(f[1]), int(f[2]), f[3], f[4], f[5]) for f in procs if len(f) == 6]
    tree = {pgid}
    changed = True
    while changed:
        changed = False
        for pid, ppid, grp, _, _, _ in procs:
            if pid not in tree and (grp == pgid or ppid in tree):
                tree.add(pid)
                changed = True
    print("Processes of the test at timeout (pid ppid pgid stat elapsed command):")
    for pid, ppid, grp, stat, etime, cmd in procs:
        if pid in tree:
            print("  %6d %6d %6d %-5s %11s %s" % (pid, ppid, grp, stat, etime, cmd[:300]))
            if "python" in cmd.lower() and not stat.startswith("Z"):
                with suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, signal.SIGABRT)
    time.sleep(3) # faulthandler writes the stacks

def listSessionPorts():
    """
    Get the ports of the SALOME sessions of the current user (one pidict file per port).
    :return set of ports (strings)
    """
    import re
    from killSalomeWithPort import getPiDict
    ports = set()
    for hidden in (True, False):
        pattern = getPiDict(port='#####', hidden=hidden)
        rex = re.compile('^' + re.escape(os.path.basename(pattern)).replace(re.escape('#####'), r'(\d+)'))
        with suppress(OSError):
            for fname in os.listdir(os.path.dirname(pattern)):
                m = rex.match(fname)
                if m:
                    ports.add(m.group(1))
    return ports

def getSessionPids(port):
    """
    Get the PIDs registered in the pidict file(s) of a port.
    :param port : port number
    :return set of PIDs
    runSalome.py (SSL mode) does not reserve a port: all its sessions share the
    pidict file of the default port. The PIDs of one session are the difference
    between two calls, before and after it starts.
    """
    import glob, pickle
    from killSalomeWithPort import getPiDict
    pids = set()
    for filedict in glob.glob(getPiDict(port) + '*'):
        with suppress(Exception), open(filedict, 'rb') as fpid:
            for dico in pickle.load(fpid):
                pids.update(int(pid) for pid in dico)
    return pids

def killNewSessions(portsBefore):
    """
    Kill the SALOME sessions started since listSessionPorts() returned `portsBefore`.
    :param portsBefore : set of ports returned by listSessionPorts() before the test
    Only reliable when the tests are run one at a time (RUN_SERIAL).
    """
    from killSalomeWithPort import killMyPort
    newPorts = sorted(listSessionPorts() - portsBefore)
    if newPorts:
        print("Kill SALOME sessions left by the test on ports:", " ".join(newPorts))
    for port in newPorts: # killMyPort(*ports) returns at the first port already stopped
        with suppress(Exception):
            killMyPort(port)
