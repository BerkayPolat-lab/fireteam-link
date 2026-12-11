# Tracker core: protocol and behavior logic in plain C11 with no ESP-IDF, FreeRTOS, or RadioLib
# headers (decision 0032). It builds as an ESP-IDF component in the tracker image and as a
# static library for the host tests in firmware/common/test.
set(FL_TRACKER_CORE_SRCS
    src/core.c
    src/detector.c
    src/logfile.c
    src/store.c)

if(ESP_PLATFORM)
  idf_component_register(SRCS ${FL_TRACKER_CORE_SRCS} INCLUDE_DIRS include REQUIRES common)
  if(CONFIG_FL_BENCH_MAN_DOWN_ORIENTATION_45)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE FL_MD_BENCH_ANGLE_DEG=45)
  endif()
  return()
endif()

add_library(fl_tracker_core STATIC ${FL_TRACKER_CORE_SRCS})
target_include_directories(fl_tracker_core PUBLIC include)
target_link_libraries(fl_tracker_core PUBLIC fl_common m)
