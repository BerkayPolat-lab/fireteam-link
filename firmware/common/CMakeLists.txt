# Code shared by the tracker and the gateway: plain C11 with no ESP-IDF headers, so it builds as
# an ESP-IDF component on the boards and as a static library for the host tests in test/.
set(FL_COMMON_SRCS
    src/aead.c
    src/bench_packet.c
    src/battery.c
    src/buzzer_patterns.c
    src/debounce.c
    src/framing.c
    src/imu_convert.c
    src/nmea.c
    src/packet.c
    src/relay.c
    src/replay.c)

if(ESP_PLATFORM)
  # AES-GCM uses ESP-IDF's Mbed TLS, with the AES peripheral (decision 0035).
  idf_component_register(SRCS ${FL_COMMON_SRCS} INCLUDE_DIRS include PRIV_REQUIRES mbedtls)
  return()
endif()

add_library(fl_common STATIC ${FL_COMMON_SRCS})
target_include_directories(fl_common PUBLIC include)
# The host build links the Mbed TLS release that ESP-IDF v5.5 ships (test/CMakeLists.txt).
target_link_libraries(fl_common PRIVATE mbedcrypto)
