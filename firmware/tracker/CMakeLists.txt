# ESP-IDF project for the Heltec Wireless Tracker V2 (ESP32-S3).
# These lines have to stay in this order for the ESP-IDF build system.
cmake_minimum_required(VERSION 3.16)

# firmware/common (shared C code), firmware/components (radio, health), and the tracker core
# (decision 0032) are local components.
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../common" "${CMAKE_CURRENT_LIST_DIR}/../components"
    "${CMAKE_CURRENT_LIST_DIR}/core")

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(fireteam_tracker VERSION 0.3.0)
