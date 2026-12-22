# AetherVR

AetherVR is a tool to run VR games/applications on PC without a VR headset. The
system tracks your head and hands using nothing but a webcam and translates the
results into virtual headset and controller inputs that are passed on to VR
applications. This is done using a custom OpenXR runtime that tricks
applications into thinking they are connected to actual VR hardware.
For more information, see [this demo video](https://www.youtube.com/watch?v=KR2vqmxGAEE).

> \\\[!CAUTION]
> PLEASE NOTE: This is just a proof of concept and not a replacement
> for a real VR headset. The hand tracking is very janky and aiming at things or
> grabbing them is still pretty hard. Will be improved.

<p align="center">
    <img src="https://marinohimself.ch/aethervr/screenshot.png" alt="AetherVR Screenshot">
</p>

## Limitations

* Hand tracking only really works when the palm faces the camera. Don't rotate
your hands too much.
* Moving your hands too quickly stops them from being recognized.
* Tracking may have issues when the camera image doesn't have enough contrast.
* The camera has to be mounted in front of the user.

## Building Manually

These are the steps you need to follow to build and run AetherVR manually.

### Windows

#### Prerequisites

* Python 3.12
* Visual Studio Build Tools
* [Banjo](https://chnoblouch.github.io/banjo-lang/getting_started.html)2?

Banjo2 seems to no longer exist, but banjo uses a different architecture

#### Building and Running

Clone this repository, open it in PowerShell, and run these commands:

```powershell
cd openxr\\\_runtime
banjo2 build
cp openxr\\\_runtime\\\_windows.json out\\\\x86\\\_64-windows-msvc-debug\\\\openxr\\\_runtime.json
cd ..\\\\display\\\_surface
banjo2 build
cd ..\\\\camera\\\_capture
banjo2 build
cd ..\\\\tracker
python -m venv venv
.\\\\venv\\\\Scripts\\\\activate
pip install -r requirements.txt
python aethervr\\\_tracker.py
```

## Components

### Tracker

The AetherVR tracker (`aethervr\\\_tracker.exe`) is a Python application that
tracks landmarks on the users head and hands using MediaPipe, converts them to
virtual headset and controller inputs, and sends them to the OpenXR runtime over
TCP.

