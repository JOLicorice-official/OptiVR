#include "aethervr_display_surface.h"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <string>
#include <utility>
#include <vector>

namespace aethervr {
namespace {

template <typename Function>
bool load_command(HMODULE module, const char* name, Function& function) {
    function = reinterpret_cast<Function>(GetProcAddress(module, name));
    if (function == nullptr) {
        std::fprintf(stderr, "Vulkan unavailable: vulkan-1.dll does not export %s\n", name);
        return false;
    }
    return true;
}

#define AETHERVR_LOAD_VULKAN_COMMAND(module, api, name) \
    load_command((module), "vk" #name, (api).name)

const VulkanApi* load_vulkan_once() {
    wchar_t system_directory[MAX_PATH] = {};
    const UINT length = GetSystemDirectoryW(system_directory, MAX_PATH);
    if (length == 0 || length >= MAX_PATH) {
        std::fprintf(stderr, "Vulkan unavailable: could not locate the Windows system directory\n");
        return nullptr;
    }

    std::wstring path(system_directory, length);
    path += L"\\vulkan-1.dll";

    HMODULE module = LoadLibraryExW(path.c_str(), nullptr, 0);
    if (module == nullptr) {
        std::fprintf(stderr, "Vulkan unavailable: vulkan-1.dll was not found in the Windows system directory\n");
        return nullptr;
    }

    VulkanApi api;
    bool complete = true;
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, CreateInstance);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, DestroyInstance);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, CreateWin32SurfaceKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, DestroySurfaceKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, EnumeratePhysicalDevices);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, GetPhysicalDeviceQueueFamilyProperties);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, GetPhysicalDeviceSurfaceSupportKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, CreateDevice);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, DestroyDevice);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, GetDeviceQueue);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, CreateCommandPool);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, DestroyCommandPool);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, AllocateCommandBuffers);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, GetPhysicalDeviceSurfaceCapabilitiesKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, GetPhysicalDeviceSurfaceFormatsKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, CreateSwapchainKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, DestroySwapchainKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, GetSwapchainImagesKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, CreateSemaphore);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, DestroySemaphore);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, CreateImage);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, GetImageMemoryRequirements);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, AllocateMemory);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, BindImageMemory);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, AcquireNextImageKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, ResetCommandBuffer);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, BeginCommandBuffer);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, CmdPipelineBarrier);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, CmdBlitImage);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, EndCommandBuffer);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, QueueSubmit);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, QueuePresentKHR);
    complete = complete && AETHERVR_LOAD_VULKAN_COMMAND(module, api, DeviceWaitIdle);

    if (!complete) {
        FreeLibrary(module);
        return nullptr;
    }

    return new VulkanApi(api);
}

#undef AETHERVR_LOAD_VULKAN_COMMAND

}

const VulkanApi* load_vulkan() {
    static const VulkanApi* const api = load_vulkan_once();
    return api;
}

namespace {

uint32_t make_vulkan_version(uint32_t major, uint32_t minor, uint32_t patch) {
    return (major << 22) | (minor << 12) | patch;
}

template <typename T, std::size_t N>
constexpr uint32_t count_of(const T (&)[N]) {
    return static_cast<uint32_t>(N);
}

struct SharedImage {
    uint32_t id;
    VkImage image;
    VkImageLayout layout;
};

class VulkanSurface final : public Surface {
public:
    VulkanSurface(
        const VulkanApi* vk,
        VkInstance instance,
        VkSurfaceKHR surface,
        uint32_t graphics_family_index,
        VkDevice device,
        VkQueue queue,
        VkCommandPool command_pool,
        VkCommandBuffer image_copy_command_buffer,
        VkSwapchainKHR swapchain,
        uint32_t swapchain_width,
        uint32_t swapchain_height,
        std::vector<VkImage> swapchain_images,
        VkSemaphore image_acquire_semaphore,
        VkSemaphore image_copy_semaphore)
        : vk_(vk),
          instance_(instance),
          surface_(surface),
          graphics_family_index_(graphics_family_index),
          device_(device),
          queue_(queue),
          command_pool_(command_pool),
          image_copy_command_buffer_(image_copy_command_buffer),
          swapchain_(swapchain),
          swapchain_width_(swapchain_width),
          swapchain_height_(swapchain_height),
          swapchain_images_(std::move(swapchain_images)),
          image_acquire_semaphore_(image_acquire_semaphore),
          image_copy_semaphore_(image_copy_semaphore) {}

    static VulkanSurface* create(const VulkanApi* vk, uintptr_t display, uintptr_t window) {
        (void)display;

        VkInstance instance = VK_NULL_HANDLE;
        VkSurfaceKHR surface = VK_NULL_HANDLE;
        VkDevice device = VK_NULL_HANDLE;
        VkQueue queue = VK_NULL_HANDLE;
        VkCommandPool command_pool = VK_NULL_HANDLE;
        VkCommandBuffer image_copy_command_buffer = VK_NULL_HANDLE;
        VkSwapchainKHR swapchain = VK_NULL_HANDLE;
        VkSemaphore image_acquire_semaphore = VK_NULL_HANDLE;
        VkSemaphore image_copy_semaphore = VK_NULL_HANDLE;
        uint32_t graphics_family_index = 0;
        uint32_t swapchain_width = 0;
        uint32_t swapchain_height = 0;
        std::vector<VkImage> swapchain_images;

        do {
            VkApplicationInfo application_info = {};
            application_info.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
            application_info.pNext = nullptr;
            application_info.pApplicationName = "AetherVR Display Surface";
            application_info.applicationVersion = make_vulkan_version(1, 0, 0);
            application_info.pEngineName = "";
            application_info.engineVersion = make_vulkan_version(1, 0, 0);
            application_info.apiVersion = make_vulkan_version(1, 1, 0);

            const char* instance_layers[] = {
                "VK_LAYER_KHRONOS_validation",
            };

            const char* instance_extensions[] = {
                "VK_KHR_surface",
                "VK_KHR_win32_surface",
            };

            VkInstanceCreateInfo create_info = {};
            create_info.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
            create_info.pNext = nullptr;
            create_info.flags = 0;
            create_info.pApplicationInfo = &application_info;
            create_info.enabledLayerCount = count_of(instance_layers);
            create_info.ppEnabledLayerNames = instance_layers;
            create_info.enabledExtensionCount = count_of(instance_extensions);
            create_info.ppEnabledExtensionNames = instance_extensions;

            VkResult result = vk->CreateInstance(&create_info, nullptr, &instance);
            if (result != VK_SUCCESS) {
                std::fprintf(stderr, "Vulkan: Failed to create instance (VkResult %d)\n",
                             static_cast<int>(result));
                goto fail;
            }

            VkWin32SurfaceCreateInfoKHR surface_create_info = {};
            surface_create_info.sType = VK_STRUCTURE_TYPE_WIN32_SURFACE_CREATE_INFO_KHR;
            surface_create_info.pNext = nullptr;
            surface_create_info.flags = 0;
            surface_create_info.hinstance = GetModuleHandleA(nullptr);
            surface_create_info.hwnd = reinterpret_cast<HWND>(window);

            result = vk->CreateWin32SurfaceKHR(instance, &surface_create_info, nullptr, &surface);
            if (result != VK_SUCCESS) {
                std::fprintf(stderr, "Vulkan: Failed to create surface (VkResult %d)\n",
                             static_cast<int>(result));
                goto fail;
            }

            uint32_t physical_device_count = 0;
            vk->EnumeratePhysicalDevices(instance, &physical_device_count, nullptr);

            if (physical_device_count == 0) {
                std::fprintf(stderr, "Vulkan: No physical devices have been found\n");
                goto fail;
            }

            std::vector<VkPhysicalDevice> physical_devices(physical_device_count);
            vk->EnumeratePhysicalDevices(instance, &physical_device_count, physical_devices.data());

            VkPhysicalDevice physical_device = physical_devices[0];

            uint32_t queue_family_count = 0;
            vk->GetPhysicalDeviceQueueFamilyProperties(physical_device, &queue_family_count, nullptr);

            std::vector<VkQueueFamilyProperties> queue_families(queue_family_count);
            vk->GetPhysicalDeviceQueueFamilyProperties(
                physical_device, &queue_family_count, queue_families.data());

            bool has_graphics_family = false;

            for (std::size_t i = 0; i < queue_families.size(); ++i) {
                if ((queue_families[i].queueFlags & VK_QUEUE_GRAPHICS_BIT) != 0) {
                    graphics_family_index = static_cast<uint32_t>(i);
                    has_graphics_family = true;
                    break;
                }
            }

            if (!has_graphics_family) {
                std::fprintf(stderr, "Vulkan: Failed to find graphics queue family\n");
                goto fail;
            }

            VkBool32 has_present_support = VK_FALSE;
            vk->GetPhysicalDeviceSurfaceSupportKHR(
                physical_device, graphics_family_index, surface, &has_present_support);

            if (has_present_support == VK_FALSE) {
                std::fprintf(stderr, "Vulkan: Queue family has no surface support\n");
                goto fail;
            }

            float queue_priority = 1.0f;

            VkDeviceQueueCreateInfo queue_create_info = {};
            queue_create_info.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
            queue_create_info.pNext = nullptr;
            queue_create_info.flags = 0;
            queue_create_info.queueFamilyIndex = graphics_family_index;
            queue_create_info.queueCount = 1;
            queue_create_info.pQueuePriorities = &queue_priority;

            const char* device_extensions[] = {
                "VK_KHR_swapchain",
            };

            VkPhysicalDeviceFeatures physical_device_features = {};

            VkDeviceCreateInfo device_create_info = {};
            device_create_info.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
            device_create_info.pNext = nullptr;
            device_create_info.flags = 0;
            device_create_info.queueCreateInfoCount = 1;
            device_create_info.pQueueCreateInfos = &queue_create_info;
            device_create_info.enabledLayerCount = 0;
            device_create_info.ppEnabledLayerNames = nullptr;
            device_create_info.enabledExtensionCount = count_of(device_extensions);
            device_create_info.ppEnabledExtensionNames = device_extensions;
            device_create_info.pEnabledFeatures = &physical_device_features;

            result = vk->CreateDevice(physical_device, &device_create_info, nullptr, &device);
            if (result != VK_SUCCESS) {
                std::fprintf(stderr, "Vulkan: Failed to create device (VkResult %d)\n",
                             static_cast<int>(result));
                goto fail;
            }

            vk->GetDeviceQueue(device, graphics_family_index, 0, &queue);

            VkCommandPoolCreateInfo command_pool_create_info = {};
            command_pool_create_info.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
            command_pool_create_info.pNext = nullptr;
            command_pool_create_info.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
            command_pool_create_info.queueFamilyIndex = graphics_family_index;

            result = vk->CreateCommandPool(device, &command_pool_create_info, nullptr, &command_pool);
            if (result != VK_SUCCESS) {
                std::fprintf(stderr, "Vulkan: Failed to create command pool (VkResult %d)\n",
                             static_cast<int>(result));
                goto fail;
            }

            VkCommandBufferAllocateInfo command_buffer_allocate_info = {};
            command_buffer_allocate_info.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
            command_buffer_allocate_info.pNext = nullptr;
            command_buffer_allocate_info.commandPool = command_pool;
            command_buffer_allocate_info.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
            command_buffer_allocate_info.commandBufferCount = 1;

            result = vk->AllocateCommandBuffers(
                device, &command_buffer_allocate_info, &image_copy_command_buffer);
            if (result != VK_SUCCESS) {
                std::fprintf(stderr, "Vulkan: Failed to allocate command buffer (VkResult %d)\n",
                             static_cast<int>(result));
                goto fail;
            }

            VkSurfaceCapabilitiesKHR surface_capabilities = {};
            vk->GetPhysicalDeviceSurfaceCapabilitiesKHR(
                physical_device, surface, &surface_capabilities);

            uint32_t surface_format_count = 0;
            vk->GetPhysicalDeviceSurfaceFormatsKHR(
                physical_device, surface, &surface_format_count, nullptr);

            std::vector<VkSurfaceFormatKHR> surface_formats(surface_format_count);
            vk->GetPhysicalDeviceSurfaceFormatsKHR(
                physical_device, surface, &surface_format_count, surface_formats.data());

            VkSurfaceFormatKHR surface_format = {};
            bool has_surface_format = false;

            for (const VkSurfaceFormatKHR& candidate : surface_formats) {
                if (candidate.format == VK_FORMAT_B8G8R8A8_SRGB) {
                    surface_format = candidate;
                    has_surface_format = true;
                    break;
                }
            }

            if (!has_surface_format) {
                std::fprintf(stderr, "Vulkan: Surface does not support any compatible format\n");
                goto fail;
            }

            swapchain_width = 640;
            swapchain_height = 640;

            if (surface_capabilities.currentExtent.width != 0xFFFFFFFF) {
                swapchain_width = surface_capabilities.currentExtent.width;
            }

            if (surface_capabilities.currentExtent.height != 0xFFFFFFFF) {
                swapchain_height = surface_capabilities.currentExtent.height;
            }

            VkSwapchainCreateInfoKHR swapchain_create_info = {};
            swapchain_create_info.sType = VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR;
            swapchain_create_info.pNext = nullptr;
            swapchain_create_info.flags = 0;
            swapchain_create_info.surface = surface;
            swapchain_create_info.minImageCount = surface_capabilities.minImageCount;
            swapchain_create_info.imageFormat = surface_format.format;
            swapchain_create_info.imageColorSpace = surface_format.colorSpace;
            swapchain_create_info.imageExtent.width = swapchain_width;
            swapchain_create_info.imageExtent.height = swapchain_height;
            swapchain_create_info.imageArrayLayers = 1;
            swapchain_create_info.imageUsage = VK_IMAGE_USAGE_TRANSFER_DST_BIT;
            swapchain_create_info.imageSharingMode = VK_SHARING_MODE_EXCLUSIVE;
            swapchain_create_info.queueFamilyIndexCount = 0;
            swapchain_create_info.pQueueFamilyIndices = nullptr;
            swapchain_create_info.preTransform = surface_capabilities.currentTransform;
            swapchain_create_info.compositeAlpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
            swapchain_create_info.presentMode = VK_PRESENT_MODE_FIFO_KHR;
            swapchain_create_info.clipped = VK_TRUE;
            swapchain_create_info.oldSwapchain = VK_NULL_HANDLE;

            result = vk->CreateSwapchainKHR(device, &swapchain_create_info, nullptr, &swapchain);
            if (result != VK_SUCCESS) {
                std::fprintf(stderr, "Vulkan: Failed to create swapchain (VkResult %d)\n",
                             static_cast<int>(result));
                goto fail;
            }

            uint32_t swapchain_image_count = 0;
            vk->GetSwapchainImagesKHR(device, swapchain, &swapchain_image_count, nullptr);

            swapchain_images.resize(swapchain_image_count);
            vk->GetSwapchainImagesKHR(
                device, swapchain, &swapchain_image_count, swapchain_images.data());

            VkSemaphoreCreateInfo semaphore_create_info = {};
            semaphore_create_info.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO;
            semaphore_create_info.pNext = nullptr;
            semaphore_create_info.flags = 0;

            result = vk->CreateSemaphore(
                device, &semaphore_create_info, nullptr, &image_acquire_semaphore);
            if (result != VK_SUCCESS) {
                std::fprintf(stderr, "Vulkan: Failed to create semaphore (VkResult %d)\n",
                             static_cast<int>(result));
                goto fail;
            }

            result = vk->CreateSemaphore(
                device, &semaphore_create_info, nullptr, &image_copy_semaphore);
            if (result != VK_SUCCESS) {
                std::fprintf(stderr, "Vulkan: Failed to create semaphore (VkResult %d)\n",
                             static_cast<int>(result));
                goto fail;
            }

            return new VulkanSurface(
                vk,
                instance,
                surface,
                graphics_family_index,
                device,
                queue,
                command_pool,
                image_copy_command_buffer,
                swapchain,
                swapchain_width,
                swapchain_height,
                std::move(swapchain_images),
                image_acquire_semaphore,
                image_copy_semaphore);
        } while (false);

    fail:
        if (device != VK_NULL_HANDLE) {
            if (image_copy_semaphore != VK_NULL_HANDLE) {
                vk->DestroySemaphore(device, image_copy_semaphore, nullptr);
            }
            if (image_acquire_semaphore != VK_NULL_HANDLE) {
                vk->DestroySemaphore(device, image_acquire_semaphore, nullptr);
            }
            if (swapchain != VK_NULL_HANDLE) {
                vk->DestroySwapchainKHR(device, swapchain, nullptr);
            }
            if (command_pool != VK_NULL_HANDLE) {
                vk->DestroyCommandPool(device, command_pool, nullptr);
            }
            vk->DestroyDevice(device, nullptr);
        }
        if (surface != VK_NULL_HANDLE) {
            vk->DestroySurfaceKHR(instance, surface, nullptr);
        }
        if (instance != VK_NULL_HANDLE) {
            vk->DestroyInstance(instance, nullptr);
        }
        return nullptr;
    }

    void register_image(uint32_t id, const ImageRegisterInfo& info) override {
        const VulkanApi* vk = vk_;
        uintptr_t local_handle = platform::access_handle(info.process_id, info.shared_handle);

        VkExternalMemoryImageCreateInfo external_memory_image_create_info = {};
        external_memory_image_create_info.sType = VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_IMAGE_CREATE_INFO;
        external_memory_image_create_info.pNext = nullptr;
        external_memory_image_create_info.handleTypes = VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_BIT;

        VkFormat format = static_cast<VkFormat>(info.format);
        VkImageUsageFlags usage = 0;

        if (format == VK_FORMAT_D16_UNORM) {
            usage = VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
        } else {
            usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
        }

        VkImageCreateInfo image_create_info = {};
        image_create_info.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO;
        image_create_info.pNext = &external_memory_image_create_info;
        image_create_info.flags = 0;
        image_create_info.imageType = VK_IMAGE_TYPE_2D;
        image_create_info.format = format;
        image_create_info.extent.width = info.width;
        image_create_info.extent.height = info.height;
        image_create_info.extent.depth = 1;
        image_create_info.mipLevels = info.mip_count;
        image_create_info.arrayLayers = info.array_size;
        image_create_info.samples = VK_SAMPLE_COUNT_1_BIT;
        image_create_info.tiling = VK_IMAGE_TILING_OPTIMAL;
        image_create_info.usage = usage;
        image_create_info.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
        image_create_info.queueFamilyIndexCount = 1;
        image_create_info.pQueueFamilyIndices = &graphics_family_index_;
        image_create_info.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;

        VkImage image = VK_NULL_HANDLE;

        if (vk->CreateImage(device_, &image_create_info, nullptr, &image) != VK_SUCCESS) {
            panic("Vulkan: Failed to create image");
        }

        VkMemoryDedicatedAllocateInfo dedicated_allocate_info = {};
        dedicated_allocate_info.sType = VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO;
        dedicated_allocate_info.pNext = nullptr;
        dedicated_allocate_info.buffer = VK_NULL_HANDLE;
        dedicated_allocate_info.image = image;

        VkImportMemoryWin32HandleInfoKHR import_info = {};
        import_info.sType = VK_STRUCTURE_TYPE_IMPORT_MEMORY_WIN32_HANDLE_INFO_KHR;
        import_info.pNext = &dedicated_allocate_info;
        import_info.handleType = VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_BIT;
        import_info.handle = reinterpret_cast<HANDLE>(local_handle);
        import_info.name = nullptr;

        VkMemoryRequirements memory_requirements = {};
        vk->GetImageMemoryRequirements(device_, image, &memory_requirements);

        VkMemoryAllocateInfo allocate_info = {};
        allocate_info.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
        allocate_info.pNext = &import_info;
        allocate_info.allocationSize = memory_requirements.size;
        allocate_info.memoryTypeIndex = static_cast<uint32_t>(info.opaque_values[1]);

        VkDeviceMemory memory = VK_NULL_HANDLE;

        if (vk->AllocateMemory(device_, &allocate_info, nullptr, &memory) != VK_SUCCESS) {
            panic("Vulkan: Failed to import image memory");
        }

        if (vk->BindImageMemory(device_, image, memory, 0) != VK_SUCCESS) {
            panic("Vulkan: Failed to bind imported memory to image");
        }

        images_.push_back(SharedImage{id, image, VK_IMAGE_LAYOUT_UNDEFINED});
    }

    void present_image(uint32_t id, const ImagePresentInfo& info) override {
        const VulkanApi* vk = vk_;
        SharedImage* shared_image = nullptr;

        for (SharedImage& image : images_) {
            if (image.id == id) {
                shared_image = &image;
            }
        }

        if (shared_image == nullptr) {
            return;
        }

        uint32_t swapchain_image_index = 0;

        if (vk->AcquireNextImageKHR(
                device_,
                swapchain_,
                UINT64_MAX,
                image_acquire_semaphore_,
                VK_NULL_HANDLE,
                &swapchain_image_index) != VK_SUCCESS) {
            panic("Vulkan: Failed to acquire swapchain image");
        }

        if (vk->ResetCommandBuffer(image_copy_command_buffer_, 0) != VK_SUCCESS) {
            panic("Vulkan: Failed to reset image copy command buffer");
        }

        VkCommandBufferBeginInfo command_buffer_begin_info = {};
        command_buffer_begin_info.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        command_buffer_begin_info.pNext = nullptr;
        command_buffer_begin_info.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        command_buffer_begin_info.pInheritanceInfo = nullptr;

        if (vk->BeginCommandBuffer(image_copy_command_buffer_, &command_buffer_begin_info) != VK_SUCCESS) {
            panic("Vulkan: Failed to begin image copy command buffer");
        }

        VkImage swapchain_image = swapchain_images_[swapchain_image_index];

        insert_image_layout_transition(
            image_copy_command_buffer_,
            shared_image->image,
            0,
            VK_ACCESS_TRANSFER_READ_BIT,
            shared_image->layout,
            VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
            VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
            VK_PIPELINE_STAGE_TRANSFER_BIT);

        insert_image_layout_transition(
            image_copy_command_buffer_,
            swapchain_image,
            0,
            VK_ACCESS_TRANSFER_WRITE_BIT,
            VK_IMAGE_LAYOUT_UNDEFINED,
            VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
            VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
            VK_PIPELINE_STAGE_TRANSFER_BIT);

        VkImageBlit blit_region = {};
        blit_region.srcSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        blit_region.srcSubresource.mipLevel = 0;
        blit_region.srcSubresource.baseArrayLayer = info.array_index;
        blit_region.srcSubresource.layerCount = 1;
        blit_region.srcOffsets[0].x = static_cast<int32_t>(info.x);
        blit_region.srcOffsets[0].y = static_cast<int32_t>(info.y);
        blit_region.srcOffsets[0].z = 0;
        blit_region.srcOffsets[1].x = static_cast<int32_t>(info.x + info.width);
        blit_region.srcOffsets[1].y = static_cast<int32_t>(info.y + info.height);
        blit_region.srcOffsets[1].z = 1;
        blit_region.dstSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        blit_region.dstSubresource.mipLevel = 0;
        blit_region.dstSubresource.baseArrayLayer = 0;
        blit_region.dstSubresource.layerCount = 1;
        blit_region.dstOffsets[0].x = 0;
        blit_region.dstOffsets[0].y = 0;
        blit_region.dstOffsets[0].z = 0;
        blit_region.dstOffsets[1].x = static_cast<int32_t>(swapchain_width_);
        blit_region.dstOffsets[1].y = static_cast<int32_t>(swapchain_height_);
        blit_region.dstOffsets[1].z = 1;

        vk->CmdBlitImage(
            image_copy_command_buffer_,
            shared_image->image,
            VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
            swapchain_image,
            VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
            1,
            &blit_region,
            VK_FILTER_LINEAR);

        insert_image_layout_transition(
            image_copy_command_buffer_,
            shared_image->image,
            VK_ACCESS_TRANSFER_READ_BIT,
            0,
            VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
            VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
            VK_PIPELINE_STAGE_TRANSFER_BIT,
            VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT);

        shared_image->layout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;

        insert_image_layout_transition(
            image_copy_command_buffer_,
            swapchain_image,
            VK_ACCESS_TRANSFER_WRITE_BIT,
            0,
            VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
            VK_IMAGE_LAYOUT_PRESENT_SRC_KHR,
            VK_PIPELINE_STAGE_TRANSFER_BIT,
            VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT);

        if (vk->EndCommandBuffer(image_copy_command_buffer_) != VK_SUCCESS) {
            panic("Vulkan: Failed to end image copy command buffer");
        }

        VkPipelineStageFlags submit_wait_stage = VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT;

        VkSubmitInfo submit_info = {};
        submit_info.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        submit_info.pNext = nullptr;
        submit_info.waitSemaphoreCount = 1;
        submit_info.pWaitSemaphores = &image_acquire_semaphore_;
        submit_info.pWaitDstStageMask = &submit_wait_stage;
        submit_info.commandBufferCount = 1;
        submit_info.pCommandBuffers = &image_copy_command_buffer_;
        submit_info.signalSemaphoreCount = 1;
        submit_info.pSignalSemaphores = &image_copy_semaphore_;

        if (vk->QueueSubmit(queue_, 1, &submit_info, VK_NULL_HANDLE) != VK_SUCCESS) {
            panic("Vulkan: Failed to submit to queue");
        }

        VkPresentInfoKHR present_info = {};
        present_info.sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR;
        present_info.pNext = nullptr;
        present_info.waitSemaphoreCount = 1;
        present_info.pWaitSemaphores = &image_copy_semaphore_;
        present_info.swapchainCount = 1;
        present_info.pSwapchains = &swapchain_;
        present_info.pImageIndices = &swapchain_image_index;
        present_info.pResults = nullptr;

        if (vk->QueuePresentKHR(queue_, &present_info) != VK_SUCCESS) {
            panic("Vulkan: Failed to present image");
        }

        vk->DeviceWaitIdle(device_);
    }

    void destroy() override {
        vk_->DestroySemaphore(device_, image_copy_semaphore_, nullptr);
        vk_->DestroySemaphore(device_, image_acquire_semaphore_, nullptr);

        vk_->DestroySwapchainKHR(device_, swapchain_, nullptr);
        vk_->DestroyCommandPool(device_, command_pool_, nullptr);
        vk_->DestroyDevice(device_, nullptr);
        vk_->DestroySurfaceKHR(instance_, surface_, nullptr);
        vk_->DestroyInstance(instance_, nullptr);

        delete this;
    }

private:
    void insert_image_layout_transition(
        VkCommandBuffer command_buffer,
        VkImage image,
        VkAccessFlags src_access_mask,
        VkAccessFlags dst_access_mask,
        VkImageLayout old_layout,
        VkImageLayout new_layout,
        VkPipelineStageFlags src_stage_mask,
        VkPipelineStageFlags dst_stage_mask) {
        const VulkanApi* vk = vk_;
        VkImageMemoryBarrier barrier = {};
        barrier.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
        barrier.pNext = nullptr;
        barrier.srcAccessMask = src_access_mask;
        barrier.dstAccessMask = dst_access_mask;
        barrier.oldLayout = old_layout;
        barrier.newLayout = new_layout;
        barrier.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        barrier.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        barrier.image = image;
        barrier.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        barrier.subresourceRange.baseMipLevel = 0;
        barrier.subresourceRange.levelCount = 1;
        barrier.subresourceRange.baseArrayLayer = 0;
        barrier.subresourceRange.layerCount = 1;

        vk->CmdPipelineBarrier(
            command_buffer,
            src_stage_mask,
            dst_stage_mask,
            0,
            0,
            nullptr,
            0,
            nullptr,
            1,
            &barrier);
    }

    const VulkanApi* vk_;
    VkInstance instance_;
    VkSurfaceKHR surface_;
    uint32_t graphics_family_index_;
    VkDevice device_;
    VkQueue queue_;
    VkCommandPool command_pool_;
    VkCommandBuffer image_copy_command_buffer_;
    VkSwapchainKHR swapchain_;
    uint32_t swapchain_width_;
    uint32_t swapchain_height_;
    std::vector<VkImage> swapchain_images_;

    VkSemaphore image_acquire_semaphore_;
    VkSemaphore image_copy_semaphore_;

    std::vector<SharedImage> images_;
};

}

Surface* create_vulkan_surface(uintptr_t display, uintptr_t window) {
    const VulkanApi* vk = load_vulkan();
    if (vk == nullptr) {
        return nullptr;
    }
    return VulkanSurface::create(vk, display, window);
}

}
