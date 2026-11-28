cmake_minimum_required(VERSION 3.20)
project(fdrive_audio C)

file(DOWNLOAD
    https://raw.githubusercontent.com/mackron/miniaudio/0.11.24/miniaudio.h
    "${CMAKE_CURRENT_BINARY_DIR}/miniaudio.h"
    EXPECTED_HASH SHA256=c029554572ae71a94b7825ef1ab9bd7e646344a79e2e852a03f8b18e428c1443
    TLS_VERIFY ON)
file(DOWNLOAD
    https://raw.githubusercontent.com/mackron/miniaudio/0.11.24/extras/stb_vorbis.c
    "${CMAKE_CURRENT_BINARY_DIR}/stb_vorbis.c"
    EXPECTED_HASH SHA256=4c7cb2ff1f7011e9d67950446b7eb9ca044f2e464d76bfbb0b84dd2e23e65636
    TLS_VERIFY ON)
add_library(fdrive_audio SHARED mixer.c)
target_include_directories(fdrive_audio PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
if(MSVC)
    target_compile_options(fdrive_audio PRIVATE /utf-8)
endif()
set_target_properties(fdrive_audio PROPERTIES WINDOWS_EXPORT_ALL_SYMBOLS ON)
if(UNIX AND NOT APPLE)
    target_link_libraries(fdrive_audio PRIVATE dl pthread m)
endif()
install(TARGETS fdrive_audio DESTINATION .)
file(DOWNLOAD
    https://raw.githubusercontent.com/mackron/miniaudio/0.11.24/LICENSE
    "${CMAKE_CURRENT_BINARY_DIR}/LICENSE-miniaudio.txt"
    EXPECTED_HASH SHA256=457f1b500e0adf6bc059edddfa78a2f62012e7c3bb43476c20e0bd23b25ba0eb
    TLS_VERIFY ON)
install(FILES "${CMAKE_CURRENT_BINARY_DIR}/LICENSE-miniaudio.txt" LICENSE-stb_vorbis.txt DESTINATION .)
