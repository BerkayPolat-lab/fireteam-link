# Host tests for firmware/common and firmware/tracker/core (decisions 0022 and 0033). Plain CMake,
# Unity, cJSON, and Mbed TLS; no ESP-IDF.
#
#   cmake -S firmware/common/test -B build/host-tests -G Ninja
#   cmake --build build/host-tests
#   ctest --test-dir build/host-tests -R '^p[23]_' --output-on-failure
#
# FL_SANITIZE (on by default) builds with AddressSanitizer and UndefinedBehaviorSanitizer.
# FL_COVERAGE instruments firmware/common and firmware/tracker/core for gcovr (P3-R11):
#
#   cmake -S firmware/common/test -B build/host-coverage -G Ninja -DFL_COVERAGE=ON
#   cmake --build build/host-coverage && ctest --test-dir build/host-coverage -R '^p[23]_'
#   gcovr --root . --filter firmware/common/src/ --filter firmware/tracker/core/src/ \
#     --fail-under-line 90 build/host-coverage
cmake_minimum_required(VERSION 3.18)
project(fl_host_tests C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

option(FL_SANITIZE "Build with AddressSanitizer and UndefinedBehaviorSanitizer" ON)
option(FL_COVERAGE "Instrument the firmware libraries for coverage" OFF)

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

# Mbed TLS 3.6.3, the release ESP-IDF v5.5 ships, so the host tests exercise the same GCM code
# the boards run (decision 0035). Only its crypto library is built, with its own flags.
FetchContent_Declare(mbedtls
  URL https://github.com/Mbed-TLS/mbedtls/releases/download/mbedtls-3.6.3/mbedtls-3.6.3.tar.bz2
  URL_HASH SHA256=64cd73842cdc05e101172f7b437c65e7312e476206e1dbfd644433d11bc56327
  DOWNLOAD_EXTRACT_TIMESTAMP TRUE)
set(ENABLE_PROGRAMS OFF CACHE BOOL "" FORCE)
set(ENABLE_TESTING OFF CACHE BOOL "" FORCE)
set(GEN_FILES OFF CACHE BOOL "" FORCE)
set(MBEDTLS_FATAL_WARNINGS OFF CACHE BOOL "" FORCE)
set(DISABLE_PACKAGE_CONFIG_AND_INSTALL ON CACHE BOOL "" FORCE)
FetchContent_MakeAvailable(mbedtls)
set_target_properties(mbedtls mbedx509 PROPERTIES EXCLUDE_FROM_ALL TRUE)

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
add_subdirectory(../../tracker/core fl_tracker_core)
target_compile_options(fl_tracker_core PRIVATE ${FL_WARNINGS})
if(FL_COVERAGE)
  # Only the code under test is instrumented; the suites link the gcov runtime.
  target_compile_options(fl_common PRIVATE --coverage -O0)
  target_compile_options(fl_tracker_core PRIVATE --coverage -O0)
  add_link_options(--coverage)
endif()

add_library(fl_test STATIC fl_test.c framing_vectors.c)
target_link_libraries(fl_test PUBLIC unity cjson fl_common)
target_include_directories(fl_test PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_compile_definitions(fl_test PUBLIC FL_REPO_DIR="${FL_REPO_DIR}")
target_compile_options(fl_test PRIVATE ${FL_WARNINGS})

set(FL_CORE_TEST_DIR ${CMAKE_CURRENT_SOURCE_DIR}/../../tracker/core/test)
add_library(fl_core_fakes STATIC ${FL_CORE_TEST_DIR}/fakes.c)
target_link_libraries(fl_core_fakes PUBLIC fl_tracker_core fl_test)
target_include_directories(fl_core_fakes PUBLIC ${FL_CORE_TEST_DIR})
target_compile_options(fl_core_fakes PRIVATE ${FL_WARNINGS})

enable_testing()

# Every suite is one executable named after its file; the p2_ and p3_ prefixes select a phase.
function(fl_suite suite dir rel_dir)
  add_executable(${suite} ${dir}/${suite}.c)
  target_link_libraries(${suite} PRIVATE fl_core_fakes)
  target_compile_options(${suite} PRIVATE ${FL_WARNINGS})
  target_compile_definitions(${suite} PRIVATE FL_SUITE="${suite}"
    FL_TEST_FILE="${rel_dir}/${suite}.c")
  add_test(NAME ${suite} COMMAND ${suite})
endfunction()

# Phase 2: firmware/common/test
foreach(suite p2_bench_packet p2_battery p2_buzzer p2_debounce p2_framing p2_imu_convert p2_nmea
        p2_rand)
  fl_suite(${suite} ${CMAKE_CURRENT_SOURCE_DIR} firmware/common/test)
endforeach()

# Phase 3: shared code in firmware/common/test, tracker core in firmware/tracker/core/test
fl_suite(p3_common_vectors ${CMAKE_CURRENT_SOURCE_DIR} firmware/common/test)
foreach(suite p3_status p3_cadence p3_sos p3_man_down_detector p3_state_table p3_commands
        p3_relay p3_persistence p3_log)
  fl_suite(${suite} ${FL_CORE_TEST_DIR} firmware/tracker/core/test)
endforeach()

# The sample evaluation log in protocol/test-vectors/, written by the real core (decision 0041).
# p3_log_sample fails when the core's output no longer matches the committed file; after an
# intended format change, regenerate it with `cmake --build <build dir> --target tracker_log_sample`
# and update protocol/tracker-log.md and the Python loader in the same change.
get_filename_component(FL_REPO_ROOT ${CMAKE_CURRENT_SOURCE_DIR}/../../.. ABSOLUTE)
set(FL_LOG_SAMPLE ${FL_REPO_ROOT}/protocol/test-vectors/tracker-log-sample.csv)
add_executable(log_sample ${FL_CORE_TEST_DIR}/log_sample.c)
target_link_libraries(log_sample PRIVATE fl_core_fakes)
target_compile_options(log_sample PRIVATE ${FL_WARNINGS})
add_custom_target(tracker_log_sample COMMAND log_sample ${FL_LOG_SAMPLE} VERBATIM)
add_test(NAME p3_log_sample
         COMMAND ${CMAKE_COMMAND} -DEXE=$<TARGET_FILE:log_sample>
                 -DOUT=${CMAKE_CURRENT_BINARY_DIR}/tracker-log-sample.csv
                 -DEXPECTED=${FL_LOG_SAMPLE}
                 -P ${CMAKE_CURRENT_SOURCE_DIR}/compare_log_sample.cmake)
