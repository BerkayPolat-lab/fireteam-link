# Host tests for firmware/common (decision 0022). Plain CMake, Unity, and cJSON; no ESP-IDF.
#
#   cmake -S firmware/common/test -B build/host-tests -G Ninja
#   cmake --build build/host-tests
#   ctest --test-dir build/host-tests -R '^p2_' --output-on-failure
#
# FL_SANITIZE (on by default) builds with AddressSanitizer and UndefinedBehaviorSanitizer.
cmake_minimum_required(VERSION 3.18)
project(fl_host_tests C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

option(FL_SANITIZE "Build with AddressSanitizer and UndefinedBehaviorSanitizer" ON)

include(FetchContent)
# Pinned by release tarball and hash so every machine builds the same test framework.
FetchContent_Declare(unity
  URL https://github.com/ThrowTheSwitch/Unity/archive/refs/tags/v2.6.1.tar.gz
  URL_HASH SHA256=b41a66d45a6b99758fb3202ace6178177014d52fc524bf1f72687d93e9867292
  DOWNLOAD_EXTRACT_TIMESTAMP TRUE
  SOURCE_SUBDIR not-built)
FetchContent_Declare(cjson
  URL https://github.com/DaveGamble/cJSON/archive/refs/tags/v1.7.19.tar.gz
  URL_HASH SHA256=7fa616e3046edfa7a28a32d5f9eacfd23f92900fe1f8ccd988c1662f30454562
  DOWNLOAD_EXTRACT_TIMESTAMP TRUE
  SOURCE_SUBDIR not-built)
# SOURCE_SUBDIR names a directory that does not exist, so only the sources are fetched and the
# projects' own CMake files (with their own options and install rules) are never run.
FetchContent_MakeAvailable(unity cjson)

if(FL_SANITIZE)
  add_compile_options(-fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer)
  add_link_options(-fsanitize=address,undefined)
endif()

# Third-party code builds without the project's warning flags.
add_library(unity STATIC ${unity_SOURCE_DIR}/src/unity.c)
target_include_directories(unity PUBLIC ${unity_SOURCE_DIR}/src)
add_library(cjson STATIC ${cjson_SOURCE_DIR}/cJSON.c)
target_include_directories(cjson PUBLIC ${cjson_SOURCE_DIR})
target_compile_options(cjson PRIVATE -w)

get_filename_component(FL_REPO_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../.." ABSOLUTE)
set(FL_WARNINGS -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion -Werror)

add_subdirectory(.. fl_common)
target_compile_options(fl_common PRIVATE ${FL_WARNINGS})

add_library(fl_test STATIC fl_test.c)
target_link_libraries(fl_test PUBLIC unity)
target_include_directories(fl_test PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(fl_test PUBLIC FL_REPO_DIR="${FL_REPO_DIR}")

enable_testing()

# Every suite is one executable named after its file; the p2_ prefix selects Phase 2.
set(FL_SUITES p2_bench_packet p2_battery p2_buzzer p2_debounce p2_framing p2_imu_convert p2_nmea
    p2_rand)
foreach(suite ${FL_SUITES})
  add_executable(${suite} ${suite}.c)
  target_link_libraries(${suite} PRIVATE fl_common fl_test cjson)
  target_compile_options(${suite} PRIVATE ${FL_WARNINGS})
  target_compile_definitions(${suite} PRIVATE FL_SUITE="${suite}"
    FL_TEST_FILE="firmware/common/test/${suite}.c")
  add_test(NAME ${suite} COMMAND ${suite})
endforeach()
