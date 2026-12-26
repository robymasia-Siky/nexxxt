---
name: audio-plugin-dsp-juce
description: Professional C++20/JUCE/VST3/CLAP audio plugin architecture, real-time safe DSP, lock-free audio thread rules, oversampling, smoothing, and UI separation.
---

# Audio Plugin & Real-Time DSP Engineering (JUCE / VST3 / AU / CLAP)

Follow these non-negotiable standards whenever designing, writing, or reviewing audio plugins and DSP software:

## 1. Real-Time Audio Thread Rules (`processBlock`)
- **Zero heap allocation** inside `processBlock` / audio callbacks (`new`, `malloc`, `std::vector::push_back`, `std::string`). Pre-allocate all buffers and scratch memory in `prepareToPlay`.
- **Zero locks or blocking** (`std::mutex`, `lock_guard`, syscalls, file I/O, logging, UI calls). Use `std::atomic` (relaxed/acquire-release) or lock-free SPSC FIFOs for audio↔UI communication.
- **No unbounded loops or exceptions** on the audio thread.
- Enable **ScopedNoDenormals** and flush denormals inside recursive filters/feedback loops.

## 2. DSP Quality & Mathematical Rigor
- Smooth all user-facing parameters (`juce::SmoothedValue` or one-pole exponential smoother) to eliminate zipper noise and clicks.
- Account for **variable sample rates** (44.1 kHz – 192 kHz) and **variable buffer sizes** (16 – 4096 samples, including 1-sample blocks).
- Apply **oversampling** (2x–8x minimum-phase or linear-phase) before non-linear waveshapers, saturation, compression, or distortion to control aliasing.
- Report exact **latency** (`setLatencySamples`) whenever using lookahead, linear-phase filters, or oversampling.
- Support both **mono and stereo** (and arbitrary channel counts) cleanly; handle `bypass` with click-free crossfade.

## 3. Clean Architecture & UI Separation
- Isolate pure DSP kernels in standalone, host-independent C++ classes (easy to unit test offline without a DAW).
- Use `juce::AudioProcessorValueTreeState` (APVTS) for thread-safe parameters, host automation, and preset serialization.
- Render GUI metering/spectrum scopes on a throttled `Timer` (~30–60 Hz) reading lock-free atomics/FIFOs—never touch `AudioProcessorEditor` from the audio thread.

## 4. Build & Validation Workflow
- Prefer **CMake** (`FetchContent` or submodule for JUCE/CLAP) with reproducible Release builds (`-O3` / `/O2`).
- Always validate compiled plugins with **pluginval** (strictness level 5–10), Steinberg **VST3 validator**, or **clap-validator** and run headless DSP impulse/null/NaN/Inf tests before declaring done.
