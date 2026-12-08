# Real model product acceptance samples

This is an opt-in/read-only visual acceptance runner. The draft feature PR runs it independently of unit tests so real product retrieval is not blocked by an unrelated unit-test failure. It does not send messages, change production or require any messenger credentials.

`python product_live_samples.py --group point --output samples/point`
`python product_live_samples.py --group time --output samples/time`
`python product_live_samples.py --group hazards --output samples/hazards`

Each group selects the latest GFS cycle published at +36 h and pins it for its native GFS products; groups may select different actual cycles. The GFS meteogram service uses its existing provider and independently records provenance. Outputs are unmodified service PNGs and CSVs, summaries, per-product metadata and SHA-256 checksums. The three groups include Moscow +24 profile/aero, Moscow +24…36 cloudgram/windgram, two-day GFS meteogram, cloud-screened icing and Godske layer map (25–50 E, 50–65 N), Moscow–Tula simple/pro, and a 100 km local composite map. Bounded sample sizes, no global GRIB. Basemap may be incomplete in clean CI; this must be noted in visual acceptance. Failed products have a JSON receipt and no synthetic replacement.

Do not infer predictive skill or independent agent approval from a generated image. Review original PNGs at full resolution and a phone-width display, check actual run, valid time, masks, units and export consistency.

Iteration PILOT-005: point group additionally exports portrait + four-panel PNG and a shared native CSV for Moscow and mountain control 43.35N,42.45E. The requested pressure range extends to 300 hPa for mountain coverage; rows outside 0–4000 gpm above model terrain are not drawn. Native gaps remain unfilled. CI samples and model provenance, not synthetic replacements, are the review source. See [ADR](PILOT-005/ADR.md) and [evidence](PILOT-005/EVIDENCE.md).

PILOT-007: hazards group generates route simple portrait and pro complete/focus/thermal portraits and common CSV; time group includes windgram_height_research (real GFS, five leads). First route run 47869489569 used 20261207 12Z, 85 raw-context rows, 50 native nodes inside, 35 outside; simple/pro CSV identical. Corrected candidate 5309607d removes clipped subtitle and makes 0–2 km part of pro. See [new visual contract](../ROUTE_PROFILE_VISUAL_REQUIREMENTS.md).
