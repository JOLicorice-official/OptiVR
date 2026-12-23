#pragma once

#include <stdint.h>

#if defined(AETHERVR_CAMERA_CAPTURE_BUILDING_DLL) || defined(AETHERVR_CAMERA_BUILDING_DLL)
#  if defined(_WIN32)
#    define AETHERVR_CAMERA_CAPTURE_API __declspec(dllexport)
#  else
#    define AETHERVR_CAMERA_CAPTURE_API __attribute__((visibility("default")))
#  endif
#elif defined(_WIN32)
#  define AETHERVR_CAMERA_CAPTURE_API __declspec(dllimport)
#else
#  define AETHERVR_CAMERA_CAPTURE_API
#endif

#ifdef __cplusplus
extern "C" {
#endif

struct FFIResolution {
    uint32_t width;
    uint32_t height;
};

struct FFICamera {
    uint32_t id;
    uint8_t *name;
    FFIResolution *resolutions;
    uint32_t num_resolutions;
};

struct FFICameraList {
    FFICamera *cameras;
    uint32_t num_cameras;
};

struct FFICaptureFrame {
    uint32_t width;
    uint32_t height;
    uint8_t *pixels;
};

struct CameraCapture {
    void *sdl_camera;
};

AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_init(void);
AETHERVR_CAMERA_CAPTURE_API FFICameraList *aethervr_camera_enumerate(void);
AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_destroy_list(FFICameraList *list);
AETHERVR_CAMERA_CAPTURE_API CameraCapture *aethervr_camera_open(
    uint32_t camera_id, uint32_t frame_width, uint32_t frame_height);
AETHERVR_CAMERA_CAPTURE_API FFICaptureFrame *aethervr_camera_capture_frame(
    CameraCapture *capture);
AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_destroy_frame(FFICaptureFrame *frame);
AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_close(CameraCapture *capture);
AETHERVR_CAMERA_CAPTURE_API void aethervr_camera_deinit(void);

#ifdef __cplusplus
}
#endif