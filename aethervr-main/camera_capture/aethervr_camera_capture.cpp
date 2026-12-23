#ifndef AETHERVR_CAMERA_CAPTURE_BUILDING_DLL
#define AETHERVR_CAMERA_CAPTURE_BUILDING_DLL
#endif
#include "aethervr_camera_capture.h"

#include <SDL3/SDL.h>

#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <vector>

namespace {

struct Resolution {
    uint32_t width;
    uint32_t height;
};

struct Camera {
    uint32_t id;

    bool operator==(const Camera &other) const { return id == other.id; }

    static std::vector<Camera> enumerate() {
        int num_cameras = 0;
        SDL_CameraID *cameras = SDL_GetCameras(&num_cameras);

        std::vector<Camera> result;
        if (cameras != nullptr) {
            result.reserve(num_cameras > 0 ? static_cast<size_t>(num_cameras) : 0);
            for (int i = 0; i < num_cameras; ++i) {
                result.push_back(Camera{cameras[i]});
            }
            SDL_free(cameras);
        }
        return result;
    }

    const char *name() const {
        const char *name = SDL_GetCameraName(static_cast<SDL_CameraID>(id));
        return name != nullptr ? name : "";
    }

    std::vector<Resolution> resolutions() const {
        int num_specs = 0;
        SDL_CameraSpec **specs =
            SDL_GetCameraSupportedFormats(static_cast<SDL_CameraID>(id), &num_specs);

        std::vector<Resolution> resolutions;
        if (specs != nullptr) {
            for (int i = 0; i < num_specs; ++i) {
                if (specs[i] == nullptr) {
                    continue;
                }
                const uint32_t width = static_cast<uint32_t>(specs[i]->width);
                const uint32_t height = static_cast<uint32_t>(specs[i]->height);

                bool exists = false;
                for (const Resolution &resolution : resolutions) {
                    if (resolution.width == width && resolution.height == height) {
                        exists = true;
                        break;
                    }
                }
                if (!exists) {
                    resolutions.push_back(Resolution{width, height});
                }
            }
            SDL_free(specs);
        }
        return resolutions;
    }
};

struct CaptureFrame {
    uint32_t width;
    uint32_t height;
    uint8_t *pixels;

    CaptureFrame(uint32_t w, uint32_t h, uint8_t *p) : width(w), height(h), pixels(p) {}

    ~CaptureFrame() { std::free(pixels); }

    CaptureFrame(const CaptureFrame &) = delete;
    CaptureFrame &operator=(const CaptureFrame &) = delete;
};

struct CameraCaptureImpl {
    SDL_Camera *sdl_camera = nullptr;

    ~CameraCaptureImpl() { close(); }

    void close() {
        if (sdl_camera != nullptr) {
            SDL_CloseCamera(sdl_camera);
            sdl_camera = nullptr;
        }
    }

    CameraCaptureImpl(const CameraCaptureImpl &) = delete;
    CameraCaptureImpl &operator=(const CameraCaptureImpl &) = delete;
    CameraCaptureImpl() = default;

    static CameraCaptureImpl *open(const Camera &camera, const Resolution &resolution) {
        SDL_CameraSpec spec{};
        spec.format = SDL_PIXELFORMAT_RGB24;
        spec.colorspace = SDL_COLORSPACE_UNKNOWN;
        spec.width = static_cast<int>(resolution.width);
        spec.height = static_cast<int>(resolution.height);
        // FIX vs. .bnj source: numerator/denominator were swapped there
        // (1/60 fps). 60/1 is the intended 60 fps.
        spec.framerate_numerator = 60;
        spec.framerate_denominator = 1;
        SDL_Camera *sdl_camera =
            SDL_OpenCamera(static_cast<SDL_CameraID>(camera.id), &spec);
        if (sdl_camera == nullptr) {
            return nullptr;
        }
        auto *capture = new CameraCaptureImpl();
        capture->sdl_camera = sdl_camera;
        return capture;
    }

    CaptureFrame *capture_frame() {
        Uint64 timestamp_ns = 0;
        SDL_Surface *surface = SDL_AcquireCameraFrame(sdl_camera, &timestamp_ns);
        if (surface == nullptr) {
            return nullptr;
        }

        const uint32_t width = static_cast<uint32_t>(surface->w);
        const uint32_t height = static_cast<uint32_t>(surface->h);
        const uint32_t pitch = static_cast<uint32_t>(surface->pitch);
        const uint32_t row_size = 3 * width; // RGB24

        if (pitch < row_size || surface->pixels == nullptr) {
            SDL_ReleaseCameraFrame(sdl_camera, surface);
            return nullptr;
        }

        uint8_t *pixels_copy = static_cast<uint8_t *>(
            std::malloc(static_cast<size_t>(row_size) * height));
        if (pixels_copy == nullptr) {
            SDL_ReleaseCameraFrame(sdl_camera, surface);
            return nullptr;
        }

        const uint8_t *pixels = static_cast<const uint8_t *>(surface->pixels);
        for (uint32_t row = 0; row < height; ++row) {
            const uint8_t *src = &pixels[static_cast<size_t>(row) * pitch];
            uint8_t *dst = &pixels_copy[static_cast<size_t>(row) * row_size];
            std::memcpy(dst, src, row_size);
        }

        SDL_ReleaseCameraFrame(sdl_camera, surface);

        return new CaptureFrame(width, height, pixels_copy);
    }
};

template <typename T>
T *alloc_array(size_t count) {
    if (count == 0) {
        count = 1;
    }
    return static_cast<T *>(std::malloc(count * sizeof(T)));
}

CameraCaptureImpl *as_impl(CameraCapture *capture) {
    return capture != nullptr
               ? static_cast<CameraCaptureImpl *>(capture->sdl_camera)
               : nullptr;
}

}

extern "C" {

AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_init(void) {
    SDL_Init(SDL_INIT_CAMERA);
}

AETHERVR_CAMERA_CAPTURE_API FFICameraList *aethervr_camera_enumerate(void) {
    const std::vector<Camera> cameras = Camera::enumerate();

    FFICameraList *ffi_list = alloc_array<FFICameraList>(1);
    if (ffi_list == nullptr) {
        return nullptr;
    }
    ffi_list->num_cameras = static_cast<uint32_t>(cameras.size());
    ffi_list->cameras = alloc_array<FFICamera>(cameras.size());
    if (ffi_list->cameras == nullptr) {
        std::free(ffi_list);
        return nullptr;
    }

    for (size_t i = 0; i < cameras.size(); ++i) {
        const Camera &camera = cameras[i];
        const char *name = camera.name();
        const std::vector<Resolution> resolutions = camera.resolutions();

        FFICamera &ffi_camera = ffi_list->cameras[i];
        ffi_camera.id = static_cast<uint32_t>(camera.id);

        const size_t name_len = std::strlen(name);
        ffi_camera.name = alloc_array<uint8_t>(name_len + 1);
        if (ffi_camera.name != nullptr) {
            std::memcpy(ffi_camera.name, name, name_len);
            ffi_camera.name[name_len] = '\0';
        }

        ffi_camera.num_resolutions = static_cast<uint32_t>(resolutions.size());
        ffi_camera.resolutions = alloc_array<FFIResolution>(resolutions.size());
        for (size_t j = 0; j < resolutions.size(); ++j) {
            ffi_camera.resolutions[j] = FFIResolution{resolutions[j].width,
                                                      resolutions[j].height};
        }
    }

    return ffi_list;
}

AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_destroy_list(FFICameraList *list) {
    if (list == nullptr) {
        return;
    }
    for (uint32_t i = 0; i < list->num_cameras; ++i) {
        std::free(list->cameras[i].name);
        std::free(list->cameras[i].resolutions);
    }
    std::free(list->cameras);
    std::free(list);
}

AETHERVR_CAMERA_CAPTURE_API CameraCapture *aethervr_camera_open(
    uint32_t camera_id, uint32_t frame_width, uint32_t frame_height) {
    const Camera camera{static_cast<uint32_t>(camera_id)};
    const Resolution resolution{frame_width, frame_height};

    CameraCaptureImpl *impl = CameraCaptureImpl::open(camera, resolution);
    if (impl == nullptr) {
        return nullptr;
    }

    CameraCapture *capture =
        static_cast<CameraCapture *>(std::malloc(sizeof(CameraCapture)));
    if (capture == nullptr) {
        delete impl;
        return nullptr;
    }
    capture->sdl_camera = impl;
    return capture;
}

AETHERVR_CAMERA_CAPTURE_API FFICaptureFrame *aethervr_camera_capture_frame(
    CameraCapture *capture) {
    CameraCaptureImpl *impl = as_impl(capture);
    if (impl == nullptr) {
        return nullptr;
    }

    for (;;) {
        CaptureFrame *frame = impl->capture_frame();
        if (frame != nullptr) {
            FFICaptureFrame *ffi_frame = alloc_array<FFICaptureFrame>(1);
            if (ffi_frame == nullptr) {
                delete frame;
                return nullptr;
            }
            ffi_frame->width = frame->width;
            ffi_frame->height = frame->height;
            ffi_frame->pixels = frame->pixels;
            frame->pixels = nullptr;
            delete frame;
            return ffi_frame;
        }
        SDL_Delay(4);
    }
}

AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_destroy_frame(FFICaptureFrame *frame) {
    if (frame == nullptr) {
        return;
    }
    std::free(frame->pixels);
    std::free(frame);
}

AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_close(CameraCapture *capture) {
    if (capture == nullptr) {
        return;
    }
    delete as_impl(capture);
    std::free(capture);
}

AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_deinit(void) {
    SDL_Quit();
}

}