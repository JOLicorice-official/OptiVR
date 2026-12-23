#include "aethervr_display_surface.h"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif

#include <windows.h>
#include <d3d11_1.h>
#include <dxgi1_2.h>

#include <cinttypes>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

namespace aethervr {
namespace {

struct SharedImage {
    uint32_t id;
    ID3D11Texture2D* texture;
    IDXGIKeyedMutex* mutex;
};

class D3D11Surface final : public Surface {
public:
    D3D11Surface(
        ID3D11Device1* device_as_device1,
        ID3D11DeviceContext* device_context,
        ID3D11Texture2D* buffer,
        IDXGISwapChain1* swapchain)
        : device_as_device1_(device_as_device1),
          device_context_(device_context),
          buffer_(buffer),
          swapchain_(swapchain) {}

    static D3D11Surface* create(uintptr_t window) {
        IDXGIFactory2* factory = nullptr;
        if (CreateDXGIFactory1(IID_PPV_ARGS(&factory)) != S_OK) {
            panic("Failed to create DXGI factory");
        }

        IDXGIAdapter* adapter = nullptr;
        if (factory->EnumAdapters(0, &adapter) != S_OK) {
            panic("Failed to find a DXGI adapter");
        }

        DXGI_ADAPTER_DESC desc = {};
        if (adapter->GetDesc(&desc) != S_OK) {
            panic("Failed to get DXGI adapter description");
        }

        uint64_t adapter_luid = 0;
        static_assert(sizeof(adapter_luid) == sizeof(desc.AdapterLuid), "LUID size mismatch");
        std::memcpy(&adapter_luid, &desc.AdapterLuid, sizeof(adapter_luid));
        std::printf("Using adapter with LUID %llu\n",
                    static_cast<unsigned long long>(adapter_luid));

        D3D_FEATURE_LEVEL feature_level = D3D_FEATURE_LEVEL_11_1;
        ID3D11Device* device = nullptr;
        ID3D11DeviceContext* device_context = nullptr;

        if (D3D11CreateDevice(
                adapter,
                D3D_DRIVER_TYPE_UNKNOWN,
                nullptr,
                0,
                &feature_level,
                1,
                D3D11_SDK_VERSION,
                &device,
                nullptr,
                &device_context) != S_OK) {
            panic("Failed to create D3D11 device");
        }

        std::printf("Device created\n");

        ID3D11Device1* device_as_device1 = nullptr;
        if (device->QueryInterface(IID_PPV_ARGS(&device_as_device1)) != S_OK) {
            panic("Failed to access ID3D11Device1 interface of device");
        }

        IUnknown* device_as_iunknown = nullptr;
        if (device->QueryInterface(IID_PPV_ARGS(&device_as_iunknown)) != S_OK) {
            panic("Failed to access IUnknown interface of device");
        }

        DXGI_SWAP_CHAIN_DESC1 swapchain_desc = {};
        swapchain_desc.Width = 1080;
        swapchain_desc.Height = 1080;
        swapchain_desc.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
        swapchain_desc.Stereo = FALSE;
        swapchain_desc.SampleDesc.Count = 1;
        swapchain_desc.SampleDesc.Quality = 0;
        swapchain_desc.BufferUsage = DXGI_USAGE_UNORDERED_ACCESS;
        swapchain_desc.BufferCount = 2;
        swapchain_desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
        swapchain_desc.Scaling = DXGI_SCALING_STRETCH;
        swapchain_desc.AlphaMode = DXGI_ALPHA_MODE_UNSPECIFIED;
        swapchain_desc.Flags = 0;

        IDXGISwapChain1* swapchain = nullptr;
        if (factory->CreateSwapChainForHwnd(
                device_as_iunknown,
                reinterpret_cast<HWND>(window),
                &swapchain_desc,
                nullptr,
                nullptr,
                &swapchain) != S_OK) {
            panic("Failed to create swapchain");
        }

        std::printf("Swapchain created\n");

        ID3D11Texture2D* buffer = nullptr;
        if (swapchain->GetBuffer(0, IID_PPV_ARGS(&buffer)) != S_OK) {
            panic("Failed to get swapchain buffer");
        }

        std::printf("Got swapchain buffer\n");

        device_as_iunknown->Release();
        device->Release();
        adapter->Release();
        factory->Release();

        return new D3D11Surface(device_as_device1, device_context, buffer, swapchain);
    }

    void register_image(uint32_t id, const ImageRegisterInfo& info) override {
        uintptr_t local_handle = platform::access_handle(info.process_id, info.shared_handle);

        ID3D11Texture2D* texture = nullptr;
        if (device_as_device1_->OpenSharedResource1(
                reinterpret_cast<HANDLE>(local_handle),
                IID_PPV_ARGS(&texture)) != S_OK) {
            panic("Failed to open foreign texture");
        }

        std::printf("Opened foreign texture\n");

        IDXGIKeyedMutex* mutex = nullptr;
        if (texture->QueryInterface(IID_PPV_ARGS(&mutex)) != S_OK) {
            panic("Failed to access IDXGIKeyedMutex interface of mutex");
        }

        images_.push_back(SharedImage{id, texture, mutex});
    }

    void present_image(uint32_t id, const ImagePresentInfo& info) override {
        SharedImage* shared_image = nullptr;

        for (SharedImage& image : images_) {
            if (image.id == id) {
                shared_image = &image;
            }
        }

        if (shared_image == nullptr) {
            return;
        }

        if (shared_image->mutex->AcquireSync(1, 10) != S_OK) {
            std::printf("Failed to acquire mutex!\n");
            return;
        }

        ID3D11Resource* destination = nullptr;
        if (buffer_->QueryInterface(IID_PPV_ARGS(&destination)) != S_OK) {
            panic("Failed to query ID3D11Resource interface of copy destination");
        }

        ID3D11Resource* source = nullptr;
        if (shared_image->texture->QueryInterface(IID_PPV_ARGS(&source)) != S_OK) {
            panic("Failed to query ID3D11Resource interface of copy source");
        }

        D3D11_BOX source_box = {};
        source_box.left = info.x;
        source_box.top = info.y;
        source_box.front = 0;
        source_box.right = info.x + info.width;
        source_box.bottom = info.y + info.height;
        source_box.back = 1;

        device_context_->CopySubresourceRegion(
            destination,
            0,
            0,
            0,
            0,
            source,
            info.array_index,
            &source_box);

        swapchain_->Present(0, 0);

        if (shared_image->mutex->ReleaseSync(0) != S_OK) {
            std::printf("Failed to release mutex!\n");
        }

        source->Release();
        destination->Release();
    }

    void destroy() override {
        for (SharedImage& image : images_) {
            image.mutex->Release();
            image.texture->Release();
        }
        images_.clear();

        buffer_->Release();
        swapchain_->Release();
        device_context_->Release();
        device_as_device1_->Release();

        delete this;
    }

private:
    ID3D11Device1* device_as_device1_;
    ID3D11DeviceContext* device_context_;
    ID3D11Texture2D* buffer_;
    IDXGISwapChain1* swapchain_;
    std::vector<SharedImage> images_;
};

}

namespace platform {

uintptr_t access_handle(uint32_t process_id, uintptr_t handle) {
    HANDLE process = OpenProcess(PROCESS_DUP_HANDLE, FALSE, process_id);

    if (process == nullptr) {
        panic("Failed to open target process");
    }

    std::printf("Opened target process\n");

    HANDLE local_handle = nullptr;

    if (DuplicateHandle(
            process,
            reinterpret_cast<HANDLE>(handle),
            GetCurrentProcess(),
            &local_handle,
            0,
            FALSE,
            DUPLICATE_SAME_ACCESS) == 0) {
        panic("Failed to duplicate handle");
    }

    std::printf("Handle duplicated\n");

    if (CloseHandle(process) == 0) {
        panic("Failed to close process handle");
    }

    std::printf("Process handle closed\n");

    return reinterpret_cast<uintptr_t>(local_handle);
}

}

Surface* create_d3d11_surface(uintptr_t window) {
    return D3D11Surface::create(window);
}

}

namespace {

void log_u32(const char* label, uint32_t value) {
    std::printf("  %s: %" PRIu32 "\n", label, value);
}

void log_i64(const char* label, int64_t value) {
    std::printf("  %s: %" PRId64 "\n", label, value);
}

void log_usize(const char* label, uintptr_t value) {
    std::printf("  %s: %" PRIuPTR "\n", label, value);
}

}

AETHERVR_EXPORT aethervr::Surface** aethervr_display_surface_create(
    uint32_t graphics_api,
    uintptr_t display,
    uintptr_t window) {
    std::printf("Creating display surface\n");

    aethervr::Surface* surface = nullptr;

    if (graphics_api == 0) {
        surface = aethervr::create_vulkan_surface(display, window);
        if (surface != nullptr) {
            std::printf("Vulkan surface created\n");
        }
    } else if (graphics_api == 1) {
        surface = aethervr::create_d3d11_surface(window);
        std::printf("D3D11 surface created\n");
    } else {
        std::fprintf(stderr, "Unsupported graphics API: %" PRIu32 "\n", graphics_api);
    }

    if (surface == nullptr) {
        return nullptr;
    }

    return new aethervr::Surface*(surface);
}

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
    uint64_t opaque_value_1) {
    std::printf("Registering surface image\n");
    log_u32("ID", id);
    log_u32("Process ID", process_id);
    log_usize("Shared handle", shared_handle);
    log_i64("Format", format);
    log_u32("Width", width);
    log_u32("Height", height);
    log_u32("Array size", array_size);
    log_u32("Mip count", mip_count);

    aethervr::ImageRegisterInfo info;
    info.process_id = process_id;
    info.shared_handle = shared_handle;
    info.format = format;
    info.width = width;
    info.height = height;
    info.array_size = array_size;
    info.mip_count = mip_count;
    info.opaque_values[0] = opaque_value_0;
    info.opaque_values[1] = opaque_value_1;

    if (surface == nullptr || *surface == nullptr) {
        return;
    }

    (*surface)->register_image(id, info);
}

AETHERVR_EXPORT void aethervr_display_surface_present_image(
    aethervr::Surface** surface,
    uint32_t id,
    uint32_t x,
    uint32_t y,
    uint32_t width,
    uint32_t height,
    uint32_t array_index) {
    aethervr::ImagePresentInfo info;
    info.x = x;
    info.y = y;
    info.width = width;
    info.height = height;
    info.array_index = array_index;

    if (surface == nullptr || *surface == nullptr) {
        return;
    }

    (*surface)->present_image(id, info);
}

AETHERVR_EXPORT void aethervr_display_surface_destroy(aethervr::Surface** surface) {
    std::printf("Destroying display surface\n");

    if (surface == nullptr) {
        return;
    }

    if (*surface != nullptr) {
        (*surface)->destroy();
    }

    delete surface;
}
