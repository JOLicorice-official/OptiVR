cmake_minimum_required(VERSION 3.20)
project(aethervr_display_surface LANGUAGES CXX)

if(NOT WIN32)
    message(FATAL_ERROR "This C++ port targets Windows only.")
endif()

if(NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
    message(FATAL_ERROR
        "This DLL uses the x64 Banjo ABI (ushandle/usize are 64-bit). Configure an x64 build.")
endif()

add_library(aethervr_display_surface SHARED
    aethervr_display_surface.h
    surface_core.cpp
    surface_vulkan.cpp
)

target_compile_features(aethervr_display_surface PRIVATE cxx_std_17)
set(AETHERVR_OUTPUT_NAME "aethervr_display_surface" CACHE STRING
    "Base name of the generated DLL (without .dll)")
set_target_properties(aethervr_display_surface PROPERTIES
    CXX_EXTENSIONS OFF
    PREFIX ""
    OUTPUT_NAME "${AETHERVR_OUTPUT_NAME}"
)

target_compile_definitions(aethervr_display_surface PRIVATE
    NOMINMAX
    WIN32_LEAN_AND_MEAN
    UNICODE
    _UNICODE
    VK_NO_PROTOTYPES
    VK_USE_PLATFORM_WIN32_KHR
)

# d3d11.dll and dxgi.dll ship with Windows. Linking their Windows SDK import
# libraries puts normal system-DLL imports in the PE import table, so the loader
# resolves them from System32. Do not copy either DLL beside this DLL.
target_link_libraries(aethervr_display_surface PRIVATE d3d11 dxgi)

# Vulkan is deliberately NOT import-linked. vulkan-1.lib is not needed for
# linking, and no static import of vulkan-1.dll is placed in the DLL. The code
# loads vulkan-1.dll from the Windows system directory only when a Vulkan
# surface is requested. A machine without Vulkan therefore still loads this
# DLL and can use the D3D11 surface.
#
# Only the Vulkan C headers are needed at build time (from the Vulkan SDK or a
# package containing vulkan/vulkan.h). No Vulkan import library is required.
find_path(AETHERVR_VULKAN_INCLUDE_DIR
    NAMES vulkan/vulkan.h
    HINTS
        "$ENV{VULKAN_SDK}/Include"
        "$ENV{VULKAN_SDK}/include"
        "$ENV{VULKAN_SDK}/x86_64/include"
        "$ENV{VULKAN_SDK}/x86/include"
)
if(NOT AETHERVR_VULKAN_INCLUDE_DIR AND DEFINED ENV{VULKAN_SDK})
    file(GLOB _aethervr_vulkan_sdk_roots LIST_DIRECTORIES true
        "$ENV{VULKAN_SDK}/*"
    )
    foreach(_root IN LISTS _aethervr_vulkan_sdk_roots)
        if(EXISTS "${_root}/include/vulkan/vulkan.h")
            set(AETHERVR_VULKAN_INCLUDE_DIR "${_root}/include")
            break()
        endif()
    endforeach()
endif()
if(NOT AETHERVR_VULKAN_INCLUDE_DIR)
    message(FATAL_ERROR
        "vulkan/vulkan.h was not found. Install the Vulkan SDK (headers only are "
        "enough; no Vulkan import library is linked) or set "
        "AETHERVR_VULKAN_INCLUDE_DIR to the directory containing vulkan/vulkan.h.")
endif()
target_include_directories(aethervr_display_surface PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}"
    "${AETHERVR_VULKAN_INCLUDE_DIR}"
)

if(MSVC)
    target_compile_options(aethervr_display_surface PRIVATE /W4 /permissive-)
else()
    target_compile_options(aethervr_display_surface PRIVATE -Wall -Wextra -Wpedantic)
endif()
