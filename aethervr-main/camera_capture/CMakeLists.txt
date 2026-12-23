cmake_minimum_required(VERSION 3.16)
project(aethervr_camera_capture CXX C)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)   # required to link static SDL into .dll

# ---- SDL3, built statically -------------------------------------------
# Prefer a system/static SDL3 if present; otherwise fetch and build it.
option(AETHERVR_FETCH_SDL "Fetch and build SDL3 statically if not found" ON)
find_package(SDL3 CONFIG QUIET COMPONENTS SDL3-static)
if(NOT SDL3_FOUND)
    find_package(SDL3 CONFIG QUIET)          # shared fallback (warned below)
endif()

if(NOT SDL3_FOUND AND AETHERVR_FETCH_SDL)
    include(FetchContent)
    set(SDL_STATIC ON CACHE BOOL "" FORCE)
    set(SDL_SHARED OFF CACHE BOOL "" FORCE)
    set(SDL_TEST_LIBRARY OFF CACHE BOOL "" FORCE)
    FetchContent_Declare(sdl3
        GIT_REPOSITORY https://github.com/libsdl-org/SDL.git
        GIT_TAG release-3.2.16
        GIT_SHALLOW TRUE)
    FetchContent_MakeAvailable(sdl3)
endif()

# ---- The library: output name is exactly `aethervr_camera_capture` ----
add_library(aethervr_camera_capture SHARED aethervr_camera_capture.cpp)
target_compile_definitions(aethervr_camera_capture
    PRIVATE AETHERVR_CAMERA_CAPTURE_BUILDING_DLL)
target_include_directories(aethervr_camera_capture PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
set_target_properties(aethervr_camera_capture PROPERTIES
    OUTPUT_NAME aethervr_camera_capture
    CXX_VISIBILITY_PRESET hidden
    VISIBILITY_INLINES_HIDDEN ON)

if(TARGET SDL3::SDL3-static)
    target_link_libraries(aethervr_camera_capture PRIVATE SDL3::SDL3-static)
    message(STATUS "aethervr_camera_capture: statically linking SDL3 (:SDL3-static)")
elseif(TARGET SDL3::SDL3)
    target_link_libraries(aethervr_camera_capture PRIVATE SDL3::SDL3)
    message(WARNING "aethervr_camera_capture: NO static SDL3 found - linking shared SDL3; "
                    "the output WILL depend on SDL3.dll/.so at runtime")
else()
    message(FATAL_ERROR "SDL3 not found. Install SDL3 CMake package or set -DAETHERVR_FETCH_SDL=ON")
endif()

if(WIN32)
    # Static SDL3 on Windows needs these system libs
    target_link_libraries(aethervr_camera_capture PRIVATE winmm imm32 version cfgmgr32)
endif()