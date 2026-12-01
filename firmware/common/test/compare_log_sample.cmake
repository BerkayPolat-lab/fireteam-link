# Runs log_sample and compares its output with the committed sample (see CMakeLists.txt).
execute_process(COMMAND ${EXE} ${OUT} RESULT_VARIABLE rc)
if(NOT rc EQUAL 0)
  message(FATAL_ERROR "log_sample failed (${rc})")
endif()
execute_process(COMMAND ${CMAKE_COMMAND} -E compare_files ${OUT} ${EXPECTED} RESULT_VARIABLE diff)
if(NOT diff EQUAL 0)
  message(FATAL_ERROR "The core's log output differs from ${EXPECTED}. If the format change is "
                      "intended, run the tracker_log_sample target and update "
                      "protocol/tracker-log.md and fireteam_link.analysis.tracker_log.")
endif()
