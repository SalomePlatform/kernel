# Copyright (C) 2015-2026  CEA, EDF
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

SET(TEST_NAMES
  TestMinimalExample
  TestConcurrentSession
  )

IF (WIN32)
  SET(PY_EXEC $ENV{PYTHONBIN})
ENDIF()

FOREACH(tfile ${TEST_NAMES})
  SET(TEST_NAME ${COMPONENT_NAME}_SALOME_CONCURRENT_${tfile})
  IF(APPLE)
    # macOS: run through the test driver (own process group, killed with its
    # children on timeout, stacks of the stuck Python processes printed) and kill
    # the SALOME sessions left by the test: their servers are daemonized, so
    # they would keep their ports after a timeout. Serial run: the sessions
    # created meanwhile are those of this test only.
    ADD_TEST(${TEST_NAME} ${PYTHON_TEST_DRIVER} ${TIMEOUT} ${tfile}.py)
    SET_TESTS_PROPERTIES(${TEST_NAME} PROPERTIES LABELS "${COMPONENT_NAME}" RUN_SERIAL TRUE
                                                 ENVIRONMENT "SALOME_TEST_KILL_NEW_PORTS=1")
  ELSE()
  ADD_TEST(${TEST_NAME} ${PY_EXEC} ${tfile}.py)
  SET_TESTS_PROPERTIES(${TEST_NAME} PROPERTIES LABELS "${COMPONENT_NAME}" TIMEOUT ${TIMEOUT})
  ENDIF()
ENDFOREACH()
