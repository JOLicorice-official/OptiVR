#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif

#ifndef VK_USE_PLATFORM_WIN32_KHR
#define VK_USE_PLATFORM_WIN32_KHR
#endif
#ifndef VK_NO_PROTOTYPES
#define VK_NO_PROTOTYPES
#endif
#include <vulkan/vulkan.h>

#define AETHERVR_EXPORT extern "C" __declspec(dllexport)

namespace aethervr {

struct ImageRegisterInfo {
    uint32_t process_id;
    uintptr_t shared_handle;
    int64_t format;
    uint32_t width;
    uint32_t height;
    uint32_t array_size;
    uint32_t mip_count;
    uint64_t opaque_values[2];
};

struct ImagePresentInfo {
    uint32_t x;
    uint32_t y;
    uint32_t width;
    uint32_t height;
    uint32_t array_index;
};

static_assert(sizeof(ImageRegisterInfo) == 56, "ImageRegisterInfo layout changed");
static_assert(sizeof(ImagePresentInfo) == 20, "ImagePresentInfo layout changed");

class Surface {
public:
    virtual void register_image(uint32_t id, const ImageRegisterInfo& info) = 0;
    virtual void present_image(uint32_t id, const ImagePresentInfo& info) = 0;
    virtual void destroy() = 0;

    virtual ~Surface() = default;
};

[[noreturn]] inline void panic(const char* message) {
    std::fprintf(stderr, "panic: %s\n", message);
    std::fflush(stderr);
    std::abort();
}

namespace platform {

uintptr_t access_handle(uint32_t process_id, uintptr_t handle);

}
Surface* create_d3d11_surface(uintptr_t window);
Surface* create_vulkan_surface(uintptr_t display, uintptr_t window);

struct VulkanApi {
    PFN_vkCreateInstance CreateInstance = nullptr;
    PFN_vkDestroyInstance DestroyInstance = nullptr;
    PFN_vkCreateWin32SurfaceKHR CreateWin32SurfaceKHR = nullptr;
    PFN_vkDestroySurfaceKHR DestroySurfaceKHR = nullptr;
    PFN_vkEnumeratePhysicalDevices EnumeratePhysicalDevices = nullptr;
    PFN_vkGetPhysicalDeviceQueueFamilyProperties GetPhysicalDeviceQueueFamilyProperties = nullptr;
    PFN_vkGetPhysicalDeviceSurfaceSupportKHR GetPhysicalDeviceSurfaceSupportKHR = nullptr;
    PFN_vkCreateDevice CreateDevice = nullptr;
    PFN_vkDestroyDevice DestroyDevice = nullptr;
    PFN_vkGetDeviceQueue GetDeviceQueue = nullptr;
    PFN_vkCreateCommandPool CreateCommandPool = nullptr;
    PFN_vkDestroyCommandPool DestroyCommandPool = nullptr;
    PFN_vkAllocateCommandBuffers AllocateCommandBuffers = nullptr;
    PFN_vkGetPhysicalDeviceSurfaceCapabilitiesKHR GetPhysicalDeviceSurfaceCapabilitiesKHR = nullptr;
    PFN_vkGetPhysicalDeviceSurfaceFormatsKHR GetPhysicalDeviceSurfaceFormatsKHR = nullptr;
    PFN_vkCreateSwapchainKHR CreateSwapchainKHR = nullptr;
    PFN_vkDestroySwapchainKHR DestroySwapchainKHR = nullptr;
    PFN_vkGetSwapchainImagesKHR GetSwapchainImagesKHR = nullptr;
    PFN_vkCreateSemaphore CreateSemaphore = nullptr;
    PFN_vkDestroySemaphore DestroySemaphore = nullptr;
    PFN_vkCreateImage CreateImage = nullptr;
    PFN_vkGetImageMemoryRequirements GetImageMemoryRequirements = nullptr;
    PFN_vkAllocateMemory AllocateMemory = nullptr;
    PFN_vkBindImageMemory BindImageMemory = nullptr;
    PFN_vkAcquireNextImageKHR AcquireNextImageKHR = nullptr;
    PFN_vkResetCommandBuffer ResetCommandBuffer = nullptr;
    PFN_vkBeginCommandBuffer BeginCommandBuffer = nullptr;
    PFN_vkCmdPipelineBarrier CmdPipelineBarrier = nullptr;
    PFN_vkCmdBlitImage CmdBlitImage = nullptr;
    PFN_vkEndCommandBuffer EndCommandBuffer = nullptr;
    PFN_vkQueueSubmit QueueSubmit = nullptr;
    PFN_vkQueuePresentKHR QueuePresentKHR = nullptr;
    PFN_vkDeviceWaitIdle DeviceWaitIdle = nullptr;
};

const VulkanApi* load_vulkan();

}

AETHERVR_EXPORT aethervr::Surface** aethervr_display_surface_create(
    uint32_t graphics_api,
    uintptr_t display,
    uintptr_t window);

AETHERVR_EXPORT void aethervr_display_surface_register_image(
    aethervr::Surface** surface,
    uint32_t id,
    uint32_t process_id,
    uintptr_t shared_handle,
    int64_t format,
    uint32_t width,
    uint32_t height,
    uint32_t array_size,
    uint32_t mip_count,
    uint64_t opaque_value_0,
    uint64_t opaque_value_1);

AETHERVR_EXPORT void aethervr_display_surface_present_image(
    aethervr::Surface** surface,
    uint32_t id,
    uint32_t x,
    uint32_t y,
    uint32_t width,
    uint32_t height,
    uint32_t array_index);

AETHERVR_EXPORT void aethervr_display_surface_destroy(aethervr::Surface** surface);
