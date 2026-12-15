#!/usr/bin/env python3
# Copyright (C) 2015-2026  CEA, EDF, OPEN CASCADE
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
Usage: python_test_driver.py <timeout_delay> <test command> [test command arguments]
"""

import sys
import os
import subprocess
import signal
from contextlib import suppress

# Run test
def runTestBegin(command):
  print("Running:", " ".join(command))
  p = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
  return p

if sys.platform == 'darwin':
  # macOS: the test is started in its own process group (see killTestProcessGroup)
  def runTestBegin(command):
    print("Running:", " ".join(command))
    env = dict(os.environ)
    # a Python process of the test receiving SIGABRT (see dumpTestProcesses) prints its stack
    env.setdefault("PYTHONFAULTHANDLER", "1")
    p = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, env=env)
    return p
#

if sys.platform == 'darwin':
  def listSalomePorts():
    """
    macOS: ports of the SALOME sessions of the current user (one pidict file per port).
    """
    import re
    from killSalomeWithPort import getPiDict
    ports = set()
    for hidden in (True, False):
      pidict_t = getPiDict(port='#####', hidden=hidden)
      rex = re.compile('^' + re.escape(os.path.basename(pidict_t)).replace(re.escape('#####'), r'(\d+)'))
      with suppress(OSError):
        for fname in os.listdir(os.path.dirname(pidict_t)):
          m = rex.match(fname)
          if m:
            ports.add(m.group(1))
    return ports

  def killNewSalomePorts(portsBefore):
    """
    macOS: kill the SALOME sessions started by the test. Their servers are
    daemonized (setsid) so they are not in the process group of the test.
    Only when SALOME_TEST_KILL_NEW_PORTS=1 (tests run with RUN_SERIAL).
    """
    from killSalomeWithPort import killMyPort
    newPorts = sorted(listSalomePorts() - portsBefore)
    if newPorts:
      print("Kill SALOME sessions left by the test on ports:", " ".join(newPorts))
      with suppress(Exception):
        killMyPort(*newPorts)

  def dumpTestProcesses(pgid):
    """
    macOS: on timeout, show the processes of the test (process group and
    descendants) and ask the Python ones to print where they are stuck.
    """
    ps = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid=,stat=,etime=,command="],
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True).stdout
    procs = []
    for line in ps.splitlines():
      fields = line.split(None, 5)
      if len(fields) == 6:
        procs.append((int(fields[0]), int(fields[1]), int(fields[2]), fields[3], fields[4], fields[5]))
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
    for pid, _, _, stat, _, cmd in procs:
      if pid in tree and "python" in cmd.lower() and not stat.startswith("Z"):
        with suppress(ProcessLookupError, PermissionError):
          os.kill(pid, signal.SIGABRT) # PYTHONFAULTHANDLER : stack printed on stderr
#

if sys.platform == 'darwin':
  def killTestProcessGroup(process, grace=5):
    """
    macOS: SIGTERM to the whole process group of the test, then SIGKILL to what
    remains. The test runs in its own process group (start_new_session), so the
    processes it started (containers, background scripts...) are killed too,
    even when they outlive the test itself or when the timeout is reached.
    """
    import time
    if process is None:
      return
    with suppress(ProcessLookupError, PermissionError):
      os.killpg(process.pid, signal.SIGTERM)
    for _ in range(int(grace*10)):
      if process.poll() is not None:
        break
      time.sleep(0.1)
    time.sleep(0.5) # let the other members of the group handle SIGTERM
    with suppress(ProcessLookupError, PermissionError):
      os.killpg(process.pid, signal.SIGKILL)
#

def runTestEffective(process):
  out, err = process.communicate()
  res = process.returncode
  # About res value:
  # A negative value -N indicates that the child was terminated by signal N (Unix only).
  # On Unix, the value 11 generally corresponds to a segmentation fault.
  return res, out, err
#

# Display output and errors
def processResult(res, out, err):
  # Decode output
  out = out.decode('utf_8', errors='ignore') if out else ''
  err = err.decode('utf_8', errors='ignore') if err else ''

  # Execute hook if it is installed
  if getattr(processResult, '__hook', None):
    res, out, err = getattr(processResult, '__hook')(res, out, err)

  # Print standard output
  if out:
    print(out)

  # Print standard error
  if err:
    print("    ** Detected error **")
    print("Error code: ", res)
    print(err, end=' \n')
    print("    ** end of message **")

  return res
#

def installHook(hook=None):
  """Install custome hook to process test result."""
  with suppress(AttributeError, IndexError):
    hook = hook.split(',')
    hook_path = hook.pop(0)
    hook_func = hook.pop(0)
    if os.path.exists(hook_path) and hook_func:
      with open(hook_path, 'rb') as hook_script:
        dic = {}
        exec(hook_script.read(), dic)
        processResult.__hook = dic.get(hook_func)
        print("Custom hook has been installed")
#

subPIDToKill = None

# Timeout management
class TimeoutException(Exception):
  """Exception raised when test timeout is reached."""
#
def timeoutHandler(signum, frame):
  if subPIDToKill:
    try:
      os.kill(subPIDToKill, signal.SIGTERM)
    except:
      pass
  raise TimeoutException()
#

if sys.platform == 'darwin':
  def timeoutHandler(signum, frame):
    # macOS: kill the whole process group of the test, not only its first process
    timeoutHandler.fired = True
    if subPIDToKill:
      with suppress(Exception):
        import time
        dumpTestProcesses(subPIDToKill)
        time.sleep(3) # let faulthandler write the stacks
      with suppress(ProcessLookupError, PermissionError):
        os.killpg(subPIDToKill, signal.SIGTERM)
    raise TimeoutException()
#

if __name__ == "__main__":
  timeout_delay = sys.argv[1]
  args = sys.argv[2:]

  # Install hook if supplied via command line
  with suppress(IndexError, ValueError):
    index = args.index('--hook')
    args.pop(index)
    hook = args.pop(index)
    installHook(hook)

  # Add explicit call to python executable if a Python script is passed as
  # first argument
  if not args:
    print("Invalid arguments for python_test_driver.py. No command defined.")
    sys.exit(1)
  _, ext = os.path.splitext(args[0])
  if ext == ".py":
    test_and_args = [sys.executable] + args
  else:
    test_and_args = args

  # Set timeout handler
  print("Test timeout explicitly set to: %s seconds"%timeout_delay)
  timeout_sec = abs(int(timeout_delay)-10)
  if sys.platform == 'win32':
    from threading import Timer
    timer = Timer(timeout_sec, timeoutHandler)
    timer.start()
  else:
    signal.alarm(timeout_sec)
    signal.signal(signal.SIGALRM, timeoutHandler)

  res = 1
  if sys.platform == 'darwin':
    process = None
    portsBefore = None
    if os.environ.get("SALOME_TEST_KILL_NEW_PORTS") == "1":
      with suppress(Exception):
        portsBefore = listSalomePorts()
  try:
    process = runTestBegin(test_and_args)
    subPIDToKill = process.pid
    res, out, err = runTestEffective(process)
    res = processResult(res, out, err)
  except TimeoutException:
    print("FAILED : timeout(%s) is reached"%timeout_delay)
  except:
    import traceback
    traceback.print_exc()
    pass
  if sys.platform == 'darwin':
    # kill the test and everything it started (timeout reached or leftovers)
    with suppress(Exception):
      killTestProcessGroup(process)
    if getattr(timeoutHandler, 'fired', False) and process is not None:
      # output of the test until the timeout (otherwise lost), with the stacks
      with suppress(Exception):
        out, err = process.communicate(timeout=10)
        print(out.decode('utf_8', errors='ignore') if out else '')
        print(err.decode('utf_8', errors='ignore') if err else '', file=sys.stderr)
    if portsBefore is not None:
      killNewSalomePorts(portsBefore)
  if sys.platform == 'win32':
    timer.cancel()
  print("Exit test with status code:", res)
  sys.exit(res)
#
