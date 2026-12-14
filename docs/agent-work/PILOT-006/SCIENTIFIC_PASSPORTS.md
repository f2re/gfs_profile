# PILOT-006 — scientific passports (candidate v0.3)

Owner instruction: implement and integrate the research candidate; no operational replacement, merge or deployment before separate science/owner gates. Method constants below are the existing code, not new thresholds.

| ID | Meaning, inputs and constraints |
| --- | --- |
| godske_m8d20_v1 | T + 8(T - Td_water) <= 0 and -20 <= T < 0, degrees C. Proxy of thermodynamic conditions near ice saturation, not proof of liquid droplets. |
| cloud_liquid_gfs_v2 | CLWMR converted to g/m3 using the existing moist gas density; T < 0, TCDC > 0%, LWC >= 0.001 g/m3. No rain or ice added. |
| godske_cloud_overlap_v1 | Intersection of Godske and cloud liquid in the same piecewise-linear native interval, not presence anywhere in one column. Thickness in gpm; no extrapolation over unknown or terrain. |
| cold_rain_gfs_v1 | RWMR converted separately to g/m3; T < 0 and rain water >= 0.001 g/m3. Not proof of SLD size or surface freezing rain. |
| sfip_liquid_screened_gfs_v2 | I=100 clip(MT(0.35 MRH+0.20 Mw+0.45 ML),0,1); same-level cloud liquid screen. Uncalibrated diagnostic index, not probability, icing severity or route grade. |

MT knots (-28,0),(-12,1),(-1,1),(+1,0); MRH=clip((RH_water-60)/35,0,1)^2; Mw knots (-0.10,-0.4),(0,0),(+0.05,1) in m/s; ML=clip(CLWMR[g/kg]/0.4,0,1). GFS omega in Pa/s is converted using w ≈ -omega/(rho*g0); SPFH is used for water-vapour pressure and dewpoint. Mass basis of the output hydrometeors remains a research blocker; existing density neglects condensate loading. TCDC is a grid-cell cloud fraction, not multiplied into or divided out of LWC. Full-domain column metrics use 1000–300 hPa; route domain remains 0–4000 gpm above model surface (not geometric clearance). Strict p<=Ps and Zg>=Zg_s applies only to research CSV until authorized.

## References and scope of evidence

* [Godske independent source: JMA NWP text no. 41, §3.3.2 pp.92–93](https://www.jma.go.jp/jma/kishou/books/nwptext/41/chapter3.pdf); [Zuev et al. 2015](https://doi.org/10.15372/AOO20151110). Original 1957 pages not retrieved; historical boundary retained.
* [Belo-Pereira 2015](https://doi.org/10.1002/met.1505); [Brown/Morcrette/Stretton EGU2018-8415, slide 5](https://presentations.copernicus.org/EGU2018/EGU2018-8415_presentation.pdf); [Morcrette et al. 2019](https://doi.org/10.1175/WAF-D-18-0177.1); [NORCE report 2-2025 p.36](https://www.norceresearch.no/assets/downloads/NORCEETreport2-2025.pdf#page=37). Source family and temperature/RH constants checked; original equation-level verification still incomplete. Published variants may use total condensate/cloud fraction; GFS is an adaptation.
* [K-FIP 2024](https://doi.org/10.1175/WAF-D-23-0160.1): model-specific recalibration and different functions; research comparator only, not implemented.
* [NCEP GRIB2 code table 4.2 moisture](https://www.nco.ncep.noaa.gov/pmb/docs/grib2/grib2_doc/grib2_table4-2-0-1.shtml); [GFS 0.25 inventory](https://www.nco.ncep.noaa.gov/pmb/products/gfs/gfs.t00z.pgrb2.0p25.f003.shtml). Check actual forecast field inventory, native typeOfLevel, units, step and grid before numerical comparisons. FV3 internal tracer basis is not sufficient to establish the output GRIB mass denominator.

## Counterexamples / owner gate

Rain only (T=-8, CLWMR=0, RWMR positive): cloud SLWC and screened SFIP zero where complete; separate cold-rain signal. Disjoint vertical intervals: overlap length zero despite two positive column flags. On 0..100 gpm with Godske margin -4..+4 and LWC 0..0.004, overlap 25..50 gpm. Missing VVEL does not suppress the cloud-water diagnostic; missing TCDC/CLWMR does not become zero. Unknown terrain blocks derived signals; source conflict is not clear sky. Live sample is model consistency, not observational skill or independent verification.

Critical gate remains blocked pending original source verification, precise GRIB mass basis, independent PILOT-005/PILOT-006 review, and owner operational decision. No automatic SFIP-to-R conversion.
