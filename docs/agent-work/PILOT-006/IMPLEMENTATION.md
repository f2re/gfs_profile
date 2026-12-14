# PILOT-006 — opt-in engineering candidate

Status: **DRAFT / critical gate blocked / research only**. Owner requested implementation, integration and verification after the research report. This does not waive the independent scientific gate or authorize operational method/threshold changes, merge or deployment.

Base: `95bbc176a02ee49428c7a870fc6f8d696471b294` (v2026.12.08-gfs.1).

## Decision

* Reuse the existing regional `compute_icing_fields` as the shared implementation; do not reproduce the SFIP curves or invent a mapping to R0–R3.
* The legacy regional terrain tolerance remains exactly as released. The explicit `strict_terrain=True` candidate uses p<=Ps and Zg>=Zg_s. No water, temperature, SFIP or route-risk thresholds changed.
* `icing_research.column_from_input` extracts one exact grid node, all 17 native pressure slots, from the existing strict regional GRIB reader. The CSV retains raw phases and explicitly distinguishes CLWMR, RWMR, ICMR, Godske, cold rain, cloud conflict and SFIP. Missing data are blank, including cloud-conflict screened outputs; the legacy scientific engine's column reductions are explicitly marked available/partial, not total-domain absence. Column reductions cover 1000–300 hPa, not route 0–4000 gpm.
* The shared route service has an opt-in keyword `include_icing_research=True`. Route research loads a small regional tile on the exact existing waypoint grid/run/lead. No nearest substitution, no stale fallback; capped at 25 waypoints; repeated keys reused. This separate download is deliberate for strict IO/provenance parity, not a claim of same original file or byte packing. Any error fails the explicitly requested research result; default production requests never do this IO.
* The icing service has an opt-in keyword `include_icing_research=True` and explicit request.point. The research sidecar uses the already loaded regional tile and actual snapped GFS node. No new messenger command; no changes to existing PNGs, summaries, legacy CSV or scores when opt-in is absent. Experimental CSV is not operational flight guidance.

## Gate / limitations

The assumed mass denominator and density approximation are unchanged from v2, tagged unverified; publication of this candidate does not establish their correctness. Do not change thresholds or use K-FIP; Morcrette primary formula/source verification, independent PILOT-005 and PILOT-006 gates and observed skill remain open. No forecast skill claim. This is an author implementation/test context.

## Tests

`python -m unittest discover -s tests -p test_pilot006_research.py -v` covers shared point parity, phase separation, missing velocity, conflict, strict terrain, unknown, stale and CSV. Existing CI tests still apply. The existing live smoke additionally compares wider regional and narrow route tiles at the exact +24/+384 real profile keys (not a live client delivery or whole route). The stringent numeric parity checks are explicit; GRIB packing differences may block the gate. Review CI on the exact candidate commit, not a previous release. No independent verification receipt is fabricated.

## Coverage semantics and edge conditions

The candidate CSV distinguishes `unavailable`, `partial` and `complete_sampled` for cloud, Godske overlap and SFIP. A missing terrain reference is unavailable, not complete; a known below-ground node is not a missing above-ground field. `complete_sampled` refers only to the native sampled domain and never implies continuous vertical coverage, absence beyond the domain, or safe flying. A map research request rejects a different source lead/run. Narrow route tiles avoid the +180/-180 normalization seam. Added regression fixtures cover these cases.

## Live audit after run 49352259245 (candidate cd3e0bfb)

Python 3.10/3.11 each ran 908 tests (2/1 skipped, no failures). Base live profile +24 and +384 and diagnostic/profile/composite map succeeded. The new strict cross-tile assertion failed at +24, 1000 hPa: surface HGT 24.69937515258789 vs 24.699373245239258 gpm. The log is [artifact 16792066543](https://github.com/f2re/gfs_profile/actions/runs/49352259245/artifacts/16792066543). No +384 research parity claim for that run.

Do not widen the numerical gate with an arbitrary relative tolerance. The follow-up smoke separately demands exact equality on the same actual input and checks differently packed tile values against actual ecCodes `packingError` from the two messages (intersection of their uncertainty intervals, not proof of equality of original values). It verifies the decoded double/float32 cast, Section 4/5 identity and packing receipts, and equality of discrete diagnostic states. Continuous derived deltas are reported, not called exact or calibrated. Unsupported packing metadata for a differing value, changed availability/classification or incompatible intervals block the live gate. Both leads are attempted. Sources: [NCEP DRT 5.0](https://www.nco.ncep.noaa.gov/pmb/docs/grib2/grib2_doc/grib2_temp5-0.shtml), [DRT 5.2](https://www.nco.ncep.noaa.gov/pmb/docs/grib2/grib2_doc/grib2_temp5-2.shtml), [ecCodes packing error](https://confluence.ecmwf.int/spaces/UDOC/pages/208501579/Why%2Bare%2Bthere%2Bsometimes%2Bsmall%2Bnegative%2Bprecipitation%2Baccumulations%2B-%2BecCodes%2BGRIB%2BFAQ). No science threshold was changed. Results must be read from the exact follow-up commit.
