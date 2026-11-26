# Code shared by the tracker and the gateway: plain C11 with no ESP-IDF headers, so it builds as
# an ESP-IDF component on the boards and as a static library for the host tests in test/.
set(FL_COMMON_SRCS
    src/bench_packet.c
    src/battery.c
    src/buzzer_patterns.c
    src/debounce.c
    src/framing.c
    src/imu_convert.c
    src/nmea.c)

if(ESP_PLATFORM)
  idf_component_register(SRCS ${FL_COMMON_SRCS} INCLUDE_DIRS include)
  return()
endif()

add_library(fl_common STATIC ${FL_COMMON_SRCS})
target_include_directories(fl_common PUBLIC include)
