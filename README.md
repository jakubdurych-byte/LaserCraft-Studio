# LaserCraft & Image Converter

A minimal, clean desktop application for **converting image formats**, **removing backgrounds (PhotoRoom-grade Studio AI & Color/Threshold)**, **making region/object cutouts**, **upgrading image resolution**, and **tracing vector SVG files for laser engraving and cutting**.

## Quick Start

Run the launcher script from the project folder:

```bash
./run.sh
```

Or launch directly with the virtual environment Python:

```bash
.venv/bin/python main.py
```

---

## Core Features

1. **PhotoRoom-Quality Studio AI Background Remover (`1. BG & Cutout` Tab)**
   - **Studio AI HD (`BRIA RMBG-1.4`)**: Pre-installed 1024×1024 commercial-grade segmentation model paired with **Edge Alpha Matting & Foreground Color Decontamination (Defringing)** to eliminate background halos around hair, fur, products, and complex objects.
   - **Instant Auto-Border & Color/Threshold Removal**: 1-click border background removal, White/Black BG removal, and interactive Eyedropper color picker with **Outer Background Only** protection.

2. **Interactive Cutout Tool (`Cutout Lasso` in Toolbar & `1. BG & Cutout` Tab)**
   - Draw freehand or polygon selections around any region of the photo on the canvas, then choose:
     - **Keep Selected Area (Isolate Cutout)**: Cuts out the selected piece and makes everything outside transparent.
     - **Smart AI Object Cutout (Snap to Edges)**: Uses GrabCut + edge matting inside your drawn loop to snap to the object's exact contours automatically.
     - **Cut Out Hole (Delete Inside)**: Punches a transparent hole inside the selected area.

3. **Resolution Upgrader / Super-Resolution (`2. Upscale & Edit` Tab)**
   - **2× Crisp Vector-Ready Upscale (Logos / Laser Art)**: Removes pixelation stair-stepping and reconstructs razor-sharp curves for laser engraving.
   - **2× HD Photo Super-Resolution**: Edge-preserving bilateral denoising, LAB local micro-contrast enhancement (CLAHE), and multi-scale unsharp masking.
   - **4× Ultra HD Upscale** & **1× Clarify & De-Noise**.

4. **Interactive Vector Tracing Tool (`Trace Draw` & `Magic Trace` in Toolbar & `3. Trace & SVG` Tab)**
   - **Live Vector Trace Overlay**: Toggle **Show Live Vector Trace Overlay on Image** to see auto-traced contours (green) and manually traced paths (cyan) directly on top of your photo.
   - **Draw Trace Lines (`Trace Draw`)**: Click point-by-point or drag freehand on the canvas to draw custom laser vector lines (right-click to finish an open path, double-click or click the start point to close a loop).
   - **Magic Trace Shape (`Magic Trace`)**: Click any shape or object on the photo to automatically trace its outline contour into a vector path.
   - **6 SVG Vector Modes**: *Filled Silhouette*, *Vector Outlines (Laser Cut)*, *Centerline (Single-Line)*, *Edge Contours*, *Full Color Vector*, and *Manual Trace Paths Only*.
