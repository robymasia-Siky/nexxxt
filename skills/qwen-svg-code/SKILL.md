---
name: qwen-svg-code
description: Generate production-grade vector graphics, animated UI components, audio plugin knobs/meters/faceplates, icons, and interactive diagrams as pure executable SVG code (inspired by QwenLM/Qwen-SVG).
---

# Qwen-SVG Pure Code Generation Skill

Use this skill whenever the user asks for UI graphics, logos, icons, audio plugin faceplates/knobs/meters/waveforms, diagrams, or animated vector visuals.

## Core Principles (SVG-as-Code)
1. **Pure Executable Vector Code:** Output clean, self-contained, human-editable `<svg>` files with explicit `viewBox`, semantic `<g id="...">` component groups, reusable `<defs>` (`linearGradient`, `radialGradient`, `filter`, `clipPath`), and zero external asset dependencies.
2. **Audio Plugin & JUCE Integration:**
   - For JUCE (`juce::Drawable::createFromImageData` / `BinaryData`), keep SVG compatible with JUCE's SVG parser: prefer explicit `<path>`, `<circle>`, `<rect>`, `<line>`, `<polygon>`, `<linearGradient>`, and `<g transform="...">` over complex CSS `@keyframes` or `<foreignObject>` when targeting C++ JUCE components.
   - For rotary knobs, faders, VU/LUFS meters, and EQ curves: organize into clean separate groups (`#bezel`, `#track`, `#indicator`, `#ticks`, `#label`) so values/angles can be driven programmatically.
3. **Web & Animated CodeVideo (`@keyframes` / `<animateTransform>`):**
   - For browser/web UIs, use `<animate>`, `<animateTransform>`, or scoped `<style>` `@keyframes` inside the SVG for smooth 60fps vector motion (glow pulses, waveforms, loading rings, interactive hover states).
4. **Precision & Verification:**
   - Always compute coordinates mathematically on a clean `viewBox` grid (e.g., `0 0 256 256` for icons/knobs, `0 0 1200 700` for faceplates).
   - Never leave overlapping or clipped labels, unclosed paths, or missing `xmlns="http://www.w3.org/2000/svg"`.
   - Validate well-formed XML after writing (`python -c "import xml.etree.ElementTree as ET; ET.parse('file.svg')"`).
