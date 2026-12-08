# PILOT-004 — product concepts and bounded implementation

Baseline: 0c4a8e79148177676079c66739d76edd0c701d35. Actual native samples run 47751787636 on 2026-12-07 (10 PNG, 3 CSV). This is work in one context, not independent agent delegation. Native runners unavailable; role scope in task.json is the executable handoff. The unresolved ceiling packing case and common icing method remain separate critical gates (PILOT-002/003).

Compare three concepts:
A. Existing 1000–100 hPa four-panel overview — broad context, cramped lower layer, scale contaminated by 1 hPa maximum.
B. Corrected overview — retain native layout; only displayed levels set axes, Vmax reported separately for visible and off-plot column, temperature axes adaptive, visibility text contrast, route counts instead of percentage.
C. Compact research lower atmosphere — 0–4000 geopotential metres relative to native model surface. Same GFS run/grid; actual HGT/PRES required; strict p≤Ps and Zg≥Zg_s, no synthetic surface winds, no interpolation outside available isobaric nodes. This is not geometric clearance and not enabled in bot UI. A separate chart protects context and keeps lower layers readable.

B is candidate baseline; C is a complementary proposed product, not replacement. Acceptance requires image/CSV/metadata, comparison at phone size, boundary cases and independent review. The previous CSV example gave Vmax 24.6 m/s in 1000–100 hPa vs 63.4 m/s full column; do not use upper-column maximum to scale visible data. No threshold or calculation method changes in B.

Native agents have not run. Real product runner exports C for review. Gate: not accepted until tests, actual model receipts and independent verification. No merge/deployment.
