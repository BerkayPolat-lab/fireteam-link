# ESP-IDF project for the Heltec Wireless Tracker V2 (ESP32-S3).
# These lines have to stay in this order for the ESP-IDF build system.
cmake_minimum_required(VERSION 3.16)

# firmware/common (shared C code) and firmware/components (radio, health) are local components.
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../common" "${CMAKE_CURRENT_LIST_DIR}/../components")

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(fireteam_tracker VERSION 0.2.0)
