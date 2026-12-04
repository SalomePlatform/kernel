#!/usr/bin/env python3
#  -*- coding: iso-8859-1 -*-
# Copyright (C) 2007-2026  CEA, EDF, OPEN CASCADE
#
# Copyright (C) 2003-2007  OPEN CASCADE, EADS/CCR, LIP6, CEA/DEN,
# CEDRAT, EDF R&D, LEG, PRINCIPIA R&D, BUREAU VERITAS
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
import os
import sys
import psutil

from socket import AF_INET, SOCK_STREAM

import pickle

__PORT_MIN_NUMBER = 2810
__PORT_MAX_NUMBER = 2910

import logging
def createLogger():
  logger = logging.getLogger(__name__)
  #logger.setLevel(logging.DEBUG)
  logger.setLevel(logging.INFO)
  ch = logging.StreamHandler()
  ch.setLevel(logging.DEBUG)
  formatter = logging.Formatter("%(levelname)s:%(threadName)s:%(pathname)s[%(lineno)s]%(message)s")
  ch.setFormatter(formatter)
  logger.addHandler(ch)
  return logger
#
logger = createLogger()

#------------------------------------
# A file locker
def __acquire_lock(lock):
  logger.debug("ACQUIRE LOCK")
  if sys.platform == "win32":
    import msvcrt
    # lock 1 byte: file is supposed to be zero-byte long
    msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
  else:
    import fcntl
    fcntl.flock(lock, fcntl.LOCK_EX)
  logger.debug("LOCK ACQUIRED")
#
def __release_lock(lock):
  logger.debug("RELEASE LOCK")
  if sys.platform == "win32":
    import msvcrt
    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
  else:
    import fcntl
    fcntl.flock(lock, fcntl.LOCK_UN)
  logger.debug("LOCK RELEASED")
#
#------------------------------------

def _getConfigurationFilename():
  omniorbUserPath = os.getenv("OMNIORB_USER_PATH")

  from salome_utils import generateFileName
  portmanager_config = generateFileName(omniorbUserPath,
                                        prefix="salome",
                                        suffix="PortManager",
                                        extension="cfg",
                                        hidden=True)
  import tempfile
  temp = tempfile.NamedTemporaryFile()
  lock_file = os.path.join(os.path.dirname(temp.name), ".salome", ".PortManager.lock")
  try:
    oldmask = os.umask(0)
    os.makedirs(os.path.dirname(lock_file))
  except IOError:
    pass
  finally:
    os.umask(oldmask)
  temp.close()

  return (portmanager_config, lock_file)
#

def __isPortUsed(port, config):
  busy_ports = []
  for ports in config.values():
    busy_ports += ports
  return (port in busy_ports) or __isNetworkConnectionActiveOnPort(port)
#

def __isPortBoundDarwin(port):
  # macOS: psutil.net_connections() raises AccessDenied unless run as root.
  # The port is considered used if it cannot be bound (LISTEN, and also
  # TIME_WAIT: a bit more conservative than the psutil realization).
  import socket
  s = socket.socket(AF_INET, SOCK_STREAM)
  try:
    s.bind(('', port))
  except OSError:
    return True
  finally:
    s.close()
  return False
#

def __isNetworkConnectionActiveOnPort(port):
  if sys.platform == 'darwin':
    return __isPortBoundDarwin(port)
  # psutil realization
  return port in [c.laddr.port for c in psutil.net_connections(kind='inet') if \
      (c.family, c.type, c.status) == (AF_INET, SOCK_STREAM, "LISTEN")]
  #

if sys.platform == 'darwin':
  def __purgeStalePortsDarwin(config, grace=120):
    """
    macOS: remove from the registry the ports of the sessions that died without
    calling releasePort (killed on timeout, omniNames failed to start...): such
    a port stays reserved forever and the 100 ports end up exhausted, even
    after "salome killall" (it only knows the sessions with a pidict file).
    A port is stale if nothing listens on it and its omniORB configuration file
    is missing or older than `grace` seconds (a session being started has a
    fresh one). Only called when no free port is left.
    """
    import time
    from salome_utils import generateFileName
    omniorbUserPath = os.getenv("OMNIORB_USER_PATH")
    kwargs = {"with_username": True} if omniorbUserPath is not None else {}
    stale = []
    for ports in config.values():
      for port in list(ports):
        if __isPortBoundDarwin(port):
          continue
        if omniorbUserPath is not None:
          cfg = generateFileName(omniorbUserPath, prefix="omniORB", extension="cfg", hidden=True,
                                 with_hostname=True, with_port=port, **kwargs)
          try:
            if time.time() - os.path.getmtime(cfg) < grace:
              continue
          except OSError:
            pass
        ports.remove(port)
        stale.append(port)
    if stale:
      logger.warning("Ports released from the PortManager registry (no session running): %s"%str(sorted(stale)))
    return len(stale) > 0
#

def getPort(preferredPort=None):
  logger.debug("GET PORT")

  config_file, lock_file = _getConfigurationFilename()
  oldmask = os.umask(0)
  with open(lock_file, 'wb') as lock:
    # acquire lock
    __acquire_lock(lock)

    # read config
    config = {}
    logger.debug("read configuration file")
    try:
      with open(config_file, 'rb') as f:
        config = pickle.load(f)
    except Exception:
      logger.debug("Problem loading PortManager file: %s"%config_file)
      # In this case config dictionary is reset

    logger.debug("load config: %s"%str(config))
    appli_path = os.getenv("ABSOLUTE_APPLI_PATH", "unknown")
    try:
        config[appli_path]
    except KeyError:
        config[appli_path] = []

    # append port
    port = preferredPort
    if not port or __isPortUsed(port, config):
      port = __PORT_MIN_NUMBER
      if sys.platform == 'darwin':
        darwinPurged = False
      while __isPortUsed(port, config):
        if port == __PORT_MAX_NUMBER and sys.platform == 'darwin' and \
           not darwinPurged and __purgeStalePortsDarwin(config):
          darwinPurged = True # only once per call
          port = __PORT_MIN_NUMBER
          continue
        if port == __PORT_MAX_NUMBER:
          msg  = "\n"
          msg += "Can't find a free port to launch omniNames\n"
          msg += "Try to kill the running servers and then launch SALOME again.\n"
          raise RuntimeError(msg)
        logger.debug("Port %s seems to be busy"%str(port))
        port = port + 1
    logger.debug("found free port: %s"%str(port))
    config[appli_path].append(port)

    # write config
    logger.debug("write config: %s"%str(config))
    try:
      with open(config_file, 'wb') as f:
        pickle.dump(config, f, protocol=0)
    except IOError:
      pass

    # release lock
    __release_lock(lock)
  #

  os.umask(oldmask)
  logger.debug("get port: %s"%str(port))
  return port
#

def releasePort(port):
  port = int(port)
  logger.debug("RELEASE PORT (%s)"%port)

  config_file, lock_file = _getConfigurationFilename()
  oldmask = os.umask(0)
  with open(lock_file, 'wb') as lock:
    # acquire lock
    __acquire_lock(lock)

    # read config
    config = {}
    logger.debug("read configuration file")
    try:
      with open(config_file, 'rb') as f:
        config = pickle.load(f)
    except IOError: # empty file
      pass

    logger.debug("load config: %s"%str(config))
    appli_path = os.getenv("ABSOLUTE_APPLI_PATH", "unknown")
    try:
        config[appli_path]
    except KeyError:
        config[appli_path] = []

    # remove port from list
    ports_info = config[appli_path]
    config[appli_path] = [x for x in ports_info if x != port]

    # write config
    logger.debug("write config: %s"%str(config))
    try:
      with open(config_file, 'wb') as f:
        pickle.dump(config, f, protocol=0)
    except IOError:
      pass

    # release lock
    __release_lock(lock)

    logger.debug("released port port: %s"%str(port))

  os.umask(oldmask)
#

def getBusyPorts():
  config_file, lock_file = _getConfigurationFilename()
  oldmask = os.umask(0)
  with open(lock_file, 'wb') as lock:
    # acquire lock
    __acquire_lock(lock)

    # read config
    config = {}
    logger.debug("read configuration file")
    try:
      with open(config_file, 'rb') as f:
        config = pickle.load(f)
    except IOError: # empty file
      pass

    logger.debug("load config: %s"%str(config))
    appli_path = os.getenv("ABSOLUTE_APPLI_PATH", "unknown")
    try:
        config[appli_path]
    except KeyError:
        config[appli_path] = []

    # Scan all possible ports to determine which ones are owned by other applications
    ports_info = { 'this': [], 'other': [] }
    my_busy_ports = config[appli_path]
    for port in range(__PORT_MIN_NUMBER, __PORT_MAX_NUMBER):
      if __isPortUsed(port, config):
        logger.debug("Port %s seems to be busy"%str(port))
        if port in my_busy_ports:
          ports_info["this"].append(port)
        else:
          ports_info["other"].append(port)

    logger.debug("all busy_ports: %s"%str(ports_info))

    sorted_ports = { 'this': sorted(ports_info['this']),
                     'other': sorted(ports_info['other']) }

    # release lock
    __release_lock(lock)

  os.umask(oldmask)
  return sorted_ports
#
