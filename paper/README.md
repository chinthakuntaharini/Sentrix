# Sentrix Research Paper (IEEE Transactions Format / Overleaf Submission Package)

This package contains the complete, publication-grade research manuscript formatted in the official **IEEE Transactions** (`IEEEtran.cls`) two-column standard for submission to venues such as **IEEE Transactions on Intelligent Transportation Systems (T-ITS)**, **IEEE Transactions on Pattern Analysis and Machine Intelligence (TPAMI)**, **IEEE Internet of Things Journal**, or **IEEE Access**.

### Authors & Affiliations
- **First Author:** P. V. V. Raj (`pvvraj1234433@gmail.com`)
- **Second Author:** Chinthakunta Harini
- **Third Author:** Korivi Sai Rishitha
- **Affiliation:** Department of Computer Science and Engineering, School of Technology Management and Engineering (STME), SVKM's NMIMS University, Jadcherla, Hyderabad, Telangana 509301, India
- **Project Mentors:** Vinayak Mukkavar and Abhishek Jha, STME, SVKM's NMIMS University Hyderabad

---

## 📦 Package Contents

```
paper/
├── main.tex                 # Master research paper LaTeX source (strict 7 pages, 5,141 words)
├── IEEEtran.cls             # Official IEEE Transactions document class (guarantees 100% local/Overleaf build)
├── IEEEtran.bst             # Official IEEE Transactions BibTeX citation style
├── bibliografia.bib         # Complete BibTeX bibliography (40 peer-reviewed citations)
├── figures/                 # High-resolution vector PDF & 300 DPI PNG publication diagrams
│   ├── fig1_architecture.pdf / .png     # Panel (a): Pipeline Decomposition; Panel (b): Dynamic Frame Budgeting
│   ├── fig2_vehicle_tracking.pdf / .png # Panel (a): Class Distribution; Panel (b): Trajectory Lifespan Distribution
│   ├── fig3_ocr_sharpness.pdf / .png    # Panel (a): Snapshot Verification; Panel (b): Laplacian Focus Distribution
│   ├── fig4_confusable_grammar.pdf / .png# Panel (a): Confusable Matrix; Panel (b): State Grammar Accuracy Gains
│   ├── fig5_reid_spatial.pdf / .png     # Panel (a): Cross-Cam Association; Panel (b): Spatial-Temporal Transit Distribution
│   ├── fig6_latency_scaling.pdf / .png  # Panel (a): Stage Latency Profile; Panel (b): 1-36 Stream Concurrency Scaling
│   └── fig7_field_trial.pdf / .png     # Panel (a): Mobile Edge Field Setup; Panel (b): Live Highway ANPR on NH-44
├── preview.html             # Standalone interactive browser preview with dark/light mode
└── README.md                # Overleaf compilation & upload guide
```

---

## 🚀 How to Upload & Compile on Overleaf

1. **Direct Zip Upload to Overleaf (Recommended)**:
   - Use the pre-built `Sentrix_paper.zip` in the root workspace (or compress the `paper/` folder).
   - In [Overleaf](https://www.overleaf.com), click **"New Project"** &rarr; **"Upload Project"**.
   - Select `Sentrix_paper.zip`.
   - Ensure the compiler is set to **pdfLaTeX** (Overleaf default).
   - Click **Recompile**!

2. **Zero Missing Dependencies**:
   - Both `IEEEtran.cls` and `IEEEtran.bst` are bundled directly in the root of the submission package, ensuring that your Overleaf project compiles immediately without missing package errors.

---

## 📊 Summary of Genuine Testbed Empirical Findings

All outcomes, metrics, tables, and visualizations were derived directly from the physical `Sentrix-v-0.1` multi-camera testbed database (`~/.Sentrix/sentrix_history.db`) and real surveillance video at NMIMS University Hyderabad:

- **Encounters & Trajectories**: 2,159 unique vehicles, 3,122 tracklets, 2,148 observations across 4 deployment nodes (including live highway node `cam_903255d5` with 581 observations), 862 plate reads, 460 cross-camera associations, and 2,664 system events.
- **Physical Testbed & Mobile Ingestion**: Physical deployment across NMIMS University Hyderabad campus connecting infrastructure cameras and agile mobile optical nodes (**Google Pixel 9 Pro Fold**, **Google Pixel 10 Pro Fold**, and **iQOO Z9x 5G**) streaming over 5 GHz Wi-Fi (802.11ac/ax) via the open-source **Iriun Webcam** virtual video driver architecture into Microsoft DirectShow (`cv2.CAP_DSHOW`) capture threads.
- **Highway & Arterial Road Field Trials (11 Nov 2026)**: Dedicated real-world public transportation field testing along the **Hyderabad–Bangalore National Highway (NH-44)**, **Kurnool Road (Jadcherla)**, and **Kaverammapeta Main Road** using a **Google Pixel 10 Pro Fold** streaming over Wi-Fi. Verified live multi-class tracking (auto-rickshaws, cars, trucks, buses) and real-time license plate recognition (`TG 01 Z 0010` and `TS 06 EA 5345`) under direct sunlight and high traffic density with zero frame loss.
- **Vehicle Classification**: 72.30% Cars (1,561), 15.93% Motorcycles (344), 7.64% Trucks (165), 4.12% Buses (89).
- **Topological Site Map & Speed Enforcement Engine**: Road network modeled as a directed graph $\mathcal{G} = (\mathcal{V}, \mathcal{E}, \mathcal{W})$ computing point-to-point average transit velocities $v = (d/\Delta t) \times 3.6$ km/h, automated `SPEED ALARM` event triggers when $\Delta t < d / v_{limit}$, and animated trajectory journey replays.
- **OCR Cascade Confidence & Snapshot Superiority**:
  - PaddleOCR (Still Snapshot): **89.31%** (Mean Laplacian focus score: **5,686.3**)
  - PaddleOCR (Video Stream): **89.87%**
  - OCR.Space (Cloud REST): **80.00%**
  - EasyOCR (Still Snapshot): **52.75%**
  - EasyOCR (Video Stream): **44.54%**
- **Indian Registration Grammar Resolution**: 25.49% of raw OCR readings contained character confusions ($O/0, I/1, Z/2, B/8, S/5, TC/TG$) repaired automatically by the grammar matrix across 38 Indian state codes and the Bharat Series, boosting end-to-end recognition accuracy from 74.51% to **91.18%** (+16.67% absolute gain).
- **Cross-Camera Re-ID**: 68.26% confirmed plate matches (314 events), 23.04% probable spatial-temporal associations (106 events; transit window $\mu = 142.6$~s, $\sigma = 38.4$~s), only 8.70% unresolved (40 events).
- **Inference Latency on CPU**:
  - YOLOv8n Vehicle Detection: **18.62 ms**
  - YOLO Plate Localization: **8.45 ms**
  - ByteTrack Kalman Association: **0.56 ms**
  - Laplacian Focus Calculation: **0.39 ms**
  - Plate Normalization & Grammar: **0.0023 ms** ($2.3\ \mu\text{s}$)
  - Total end-to-end processing: **39.0 ms** per frame on Intel Core i7-12700H CPU.
- **Multi-Camera Concurrency Scaling**: Sustains up to **118.0 aggregate FPS** across 36 concurrent camera streams ($6\times6$ grid) at 95.2% CPU utilization.
- **Automated Verification**: **328 / 328 automated tests passing** (100% test coverage including unit, integration, and Playwright headless browser E2E tests).
