# LaserCraft Studio 3.3.1

A modern, modular, offline-first creative suite for **Photo Grading, Raster Editing, Vector Design, Tracing, Laser Fabrication, Motion Graphics, Video Editing, and Multi-Format Export** built with Python & PyQt6.

> **Official Launch Trailer:** [LaserCraft_Studio_2.2_Trailer.mp4](LaserCraft_Studio_2.2_Trailer.mp4) (1080p 60fps showcase)

## Quick Start

```bash
./run.sh
```

Or directly via the virtual environment:

```bash
.venv/bin/python main.py [optional_file_or_project]
```

Run the automated test suite:

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -v tests/
```

---

## Standalone Installers (Windows & Linux)

LaserCraft Studio 2.0 can be packaged as a **completely standalone desktop application** (no Python installation required on the target PC).

### Windows Installer (`LaserCraftStudio-Setup-2.0.0.exe`)

- **Option A — Automatic Cloud Build (No Python needed on Windows):**
  Push a tag (e.g. `git tag v2.0.0 && git push --tags`) or trigger **Actions → Build Standalone Installers** on GitHub. Download `LaserCraftStudio-Windows` from the workflow artifacts — it includes both:
  - `LaserCraftStudio-Setup-2.0.0.exe` (standard Windows installer with Start Menu, Desktop shortcut, `.lcproj` file association & uninstaller)
  - `LaserCraftStudio-2.0.0-windows-portable.zip` (unzip and run `LaserCraftStudio.exe` anywhere)
- **Option B — Build Locally on Windows:**
  Double-click `packaging\windows\build_windows.bat` (install [Inno Setup 6](https://jrsoftware.org/isinfo.php) if you also want the `.exe` setup wizard).

### Arch Linux / CachyOS Native Package

Install directly from GitHub Releases (no AUR account required — download locally first so `pacman` uses `LocalFileSigLevel = Optional`):

```bash
curl -LO https://github.com/jakubdurych-byte/LaserCraft-Studio/releases/download/v3.3.1/lasercraft-studio-3.3.1-1-any.pkg.tar.zst
sudo pacman -U lasercraft-studio-3.3.1-1-any.pkg.tar.zst
```

Or build from source with `makepkg`:

```bash
cd packaging/arch
updpkgsums && makepkg -si
```

Once published to the AUR, install and update with any AUR helper:

```bash
yay -S lasercraft-studio
```

### Linux Standalone Bundle

```bash
./packaging/linux/build_linux.sh
```

Produces `dist/LaserCraftStudio/LaserCraftStudio` and `dist/LaserCraftStudio-2.0.0-linux-x86_64.tar.gz`.

---

## Architecture

- **`lasercraft/core/`** — Unified multi-layer `Document` model (raster, vector, group layers, blend modes, masks, guides, motion & video project data), immutable-array snapshot `History` (undo/redo), `DocumentController`, `TaskManager` (background `QThreadPool` with progress & cancellation), QPainter compositor, and native `.lcproj` v2 ZIP project format with autosave & crash recovery.
- **`lasercraft/io/`** — Multi-format converter & importer/exporter: PNG, JPG/JPEG, WebP, AVIF, BMP, TIFF/TIF, GIF, ICO, PSD (read), SVG, vector-preserving PDF (`QPdfWriter`), ASCII DXF (import & export), EPS 3.0, and camera RAW (`.dng`, `.cr2`, `.nef`, `.arw`, etc. via `rawpy`), with presets, resize options, metadata/ICC profile controls, honest codec capability reporting, and live export size preview.
- **`lasercraft/motion/`** — Keyframe animation engine with 6 easing curves (`linear`, `ease_in`, `ease_out`, `ease_in_out`, `bounce_out`, `hold`), animated layer transforms, blur, typewriter text reveal, entrance/exit transitions, motion paths, and Animated GIF / Animated WebP / PNG Sequence / MP4 / WebM exporters.
- **`lasercraft/video/`** — Multi-track video & audio timeline engine with `ffprobe`/OpenCV media probing, audio waveform peaks, cached frame decoding, clip splitting/trimming/moving, transitions, speed, color correction, title & image overlays, clip keyframes, and MP4 / MOV / WebM rendering with FFmpeg audio mixing (plus OpenCV fallback).
- **`lasercraft/ui/workspaces/`** — 8 modular Creative Suite modes (**Photo** | **Raster** | **Vector** | **Trace** | **Laser** | **Motion** | **Video** | **Export**) with signature **Obsidian Studio** visual identity (22 contrast-verified themes including `Obsidian Studio`, `Warm Studio`, `Deep Ocean`, and `Light Canvas`), animated gliding mode capsule with distinct workspace moods & artboard framing, cross-workspace `Send to...` handoffs, balanced workspace-specific tool rails with expandable grouped flyouts, **interactive animated hover tool preview cards**, pinned favorites & recents, Measure/Caliper tool, **centralized platform-aware Keyboard Shortcut System** (138+ conflict-free context-scoped actions across 15 categories, tool-group cycling, tactile on-canvas HUD feedback, focus protection, dedicated Shortcut Manager with conflict resolution & JSON import/export, and `Ctrl+Shift+P` Command Search), Lightroom-inspired Photo tools, color-coded Laser Operations, After Effects-inspired Motion Timeline, DaVinci Resolve-inspired Video Timeline, and dedicated Export Studio.
- **`lasercraft/raster/`** —
  - `adjustments.py`: 17 non-destructive raster adjustments (brightness, contrast, exposure, gamma, saturation, vibrance, hue, temperature, tint, shadows/highlights, levels, curves, color balance, selective color, sharpen, Gaussian/motion blur, noise reduction, grain, vignette, threshold, posterize, grayscale, sepia, invert).
  - `transforms.py`: crop, 90° & arbitrary rotation, straighten (auto-crop), flip, resize, 4-point perspective correction, auto-trim.
  - `selection.py`: rectangle, ellipse, freehand lasso, polygon, magic wand, color range, GrabCut object selection, AI subject selection, selection brush, invert/expand/contract/feather.
  - `cutout.py`: local BRIA RMBG-1.4 ONNX AI background removal (plus smart-border & color-key), edge refinement, halo removal, foreground color decontamination, and background replacement (transparent, solid, gradient, image, blurred original + drop shadow).
  - `enhance.py`: 2×/4×/custom upscaling & enhancement with 6 distinct content presets (`photo`, `logo`, `illustration`, `pixel_art`, `document`, `laser`), Richardson-Lucy deblurring, and image restoration.
- **`lasercraft/vector/`** —
  - `model.py` & `render.py`: editable vector shapes (`PathShape`, `RectShape`, `EllipseShape`, `PolygonShape`, `StarShape`, `LineShape`, `TextShape`, `GroupShape`), cubic Bézier nodes, and linear/radial gradients.
  - `svg_io.py`: real XML SVG importer (preserving editable shapes, groups, transforms, styles, gradients) and clean/laser-friendly SVG exporter.
  - `ops.py`: de Casteljau node insertion, deletion, corner/smooth/symmetric conversion, path split/join, align, distribute, mirror, rotate, scale, boolean ops (`union`, `subtract`, `intersect`, `xor`), and path simplification/cleanup.
  - `tracing.py`: 9 image-to-vector tracing modes (silhouette, outlines, centerline, edges, color separation, multicolor, sketch, logo, photo simplify) returning editable vector layers.
- **`lasercraft/laser/`** — Geometry validator (duplicate lines, overlapping paths, open/closed paths, self-intersections, tiny shapes, excessive nodes) and laser optimizer (deduplication, endpoint joining, hairline stroke normalization, inner-first + nearest-neighbor travel ordering, color separation, cut/score/engrave preview, LightBurn/Glowforge/xTool/RDWorks presets, and Floyd-Steinberg/Jarvis/Bayer raster engraving dithering).
- **`lasercraft/ai/`** — Offline-first model status manager & 10 local creative tools (background removal, object select, smart enhance, restore, super-resolution, auto-cleanup, sketch-to-line-art, photo-to-illustration, region segmentation, vector assist).
- **`lasercraft/batch/`** — Resilient batch automation pipeline with ordered workflow steps, reusable JSON presets, folder recursion, progress reporting, and cancellation.
- **`lasercraft/ui/`** —
  - **Minimalist Contextual Studio Architecture** (`main_window.py`, `home_screen.py`, `inspector.py`, `tool_rail.py`, `command_palette.py`): Distraction-free top bar with live `Saved`/`Unsaved` status, Undo/Redo, integrated document tabs, and context-aware actions; compact grouped tool rail with flyouts (`Select`, `Move`, `Selection`, `Crop`, `Brush`, `Eraser`, `Pen & Path`, `Shapes`, `Text`, `Trace`, `Navigate`); `Ctrl+K` Command Palette; contextual right inspector with progressive disclosure across Cutout, Trace, Laser, Adjustments, Enhance, and Export, plus a collapsible Layers/History drawer; quiet floating Canvas HUD; and a single-screen Home Hub.
  - **Expressive Theme Studio & 18 Built-in Themes** (`theme.py`, `theme_studio.py`): *Laser Forge*, *Studio Slate*, *Midnight Studio*, *Alabaster Atelier*, *Obsidian*, *Aurora*, *Cyberpunk*, *Forest*, *Lavender Dreams*, *Crimson*, *Ocean*, *Warm Minimal*, *Nord Studio*, *Dracula Studio*, *Light Studio*, *AMOLED*, *Graphite Studio*, and *High Contrast (Accessible)*, plus **Theme Component Mixer**, Automatic OS System Theme, harmonious Random Theme Generator, panel/toolbar/canvas/icon-weight tokens, WCAG contrast audit, and `.lctheme.json` import/export.
  - **Workspace Presets, Animations & Streamlined Preferences** (`animations.py`, `preferences.py`, `preferences_dialog.py`, `toolbar_editor.py`): 5 focused workspace presets (*Minimal*, *Standard*, *Advanced*, *Vector*, *Laser*) + custom saved layouts with persistent panel geometry, visual toolbar editor, zero-stutter theme crossfade transitions, floating toasts, smooth canvas zoom, OS reduced-motion support, and consolidated 5-section live Preferences.
