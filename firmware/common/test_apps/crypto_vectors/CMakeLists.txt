# On-board crypto vector check (P3-R01, decision 0035): runs firmware/common's AES-GCM and nonce
# code on the ESP32-S3's AES peripheral, driven by tools/bench/crypto_vectors.py.
cmake_minimum_required(VERSION 3.16)
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../..")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(fl_crypto_vectors VERSION 0.3.0)
