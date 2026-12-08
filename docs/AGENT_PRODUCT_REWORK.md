# Agent product rework — baseline and work plan

Date: 2026-12-07. Branch: feat/agent-product-rework, from telegram-bot at 6cb75c10cabd28b274edf8863668b176b2ba14e9.
Baseline main: 9f3d377068133612fc7483ee641986d7116d2514. Identical tree b2c02ce6821eec459ce1835a46e4d26ebdb913b0. Neither branch is modified by this initiative.

## Status and installation

The attached v1 package had not been installed on either baseline tree: no docs/agents/gfs-team, .codex/agents, .claude/agents or .agents/agents. Existing AGENTS.md and docs/agents/MESSENGER_GATEWAY_AGENT.md are authoritative. The repository covers Telegram/MAX/VK/web/API, GFS and optional WeatherNext 3 (disabled by default in feature_flags.py). The package is development infrastructure, not an LLM in the running bot.

Archive SHA-256: 57d3cc8b94879272b1db70ac53629155cbd7e211a934a1871338a4b1204429dd.
Original manifest, validate.py and all five test_package.py tests passed in an isolated environment. 56 exact overlay files; five roles, eight skills, 14 requirements, 16 designed cases. Contract SHA-256: c67a31e8feeb8a2a487e6d81b189356fee23f1f333b619b50040b5f5285ee0cb.
The 16 cases are not executed agent evaluations.

The original installer restricts installation to telegram-bot. To preserve the original package and feature-branch isolation, tools/install_gfs_team.py accepts only this new branch and the reviewed archive hash. It is dry-run by default, refuses conflicts, and adds only missing files. Local synthetic checks: dry-run, conflict/no writes, byte-identical 56 files, idempotence, wrong branch, wrong archive hash, symlink guard (7/7). The original 56-file overlay is now installed in c5a1254b9dcd81035078df51415d1d59d9fb471b. Every blob SHA was compared with the original archive before publishing. The installer is retained for recovery/verification. No native agent executable or isolated coding-agent runner was available; no agent receipts, independent review, live GRIB, project unit/smoke or production verification.

To verify or recover the already installed overlay from a clean local clone:

    git fetch origin
    git switch feat/agent-product-rework
    git pull --ff-only
    python tools/install_gfs_team.py /absolute/path/gfs_profile_agent_system_v1.zip
    python tools/install_gfs_team.py /absolute/path/gfs_profile_agent_system_v1.zip --apply
    git add .agents .claude .codex docs/agents/gfs-team
    git diff --cached --check
    git diff --cached --stat

Run original package validate.py and test_package.py outside the clone; compare all installed bytes with its manifest. Review staged files, then commit on the feature branch. No merge/release until independent gates pass.

## Initial evidence-based findings (single-context audit, not agent run)

1. P0 documentation contradiction: docs/ROUTE_RISK_CONTRACT.md instructs HGT cloudCeiling minus HGT surface. docs/METEOROLOGICAL_METHODS.md §10.2 and cloudgram_product.py:276–308 instead preserve native AGL. NOAA NCEP UPP v11.0.0 AVIATION.f calceiling documents surface-relative ceiling and 20000 m no-ceiling sentinel: https://noaa-emc.github.io/UPP/upp_v11.0.0/AVIATION_8f.html . tests/test_cloudgram_product.py:71–100 includes synthetic native AGL/zero/no ceiling cases; not executed here. No second subtraction. Correct the stale contract in a separate documentation change, not formula.
2. P0 semantics to audit: cloudgram_product.py:428–430 compatibility field ceiling_msl_gpm actually stores native AGL or sentinel; cloudgram_plot.py:304–310 differentiates no ceiling from missing. route_profile_card_policy.py:258–265 aggregates only numeric ceilings, shows dash otherwise, and route_profile.py CSV writes blank for None. Plan explicit status: present/absent/unknown and ceiling_agl_m with compatible migration; do not silently rename public output.
3. P0 method consistency: icing_meteorology.py:294–366 intersects T<0, TCDC pressure-level cloud fraction and CLWMR water in the same layer (Godske adds its criterion; SFIP uses a local screen). diagnostic_profile.py:87–115, 165–195 uses separate local liquid hydrometeor proxy, up to +0.5 C, and T/RH fallback; partial hydro fields use fillna(0) with any-present availability. This is a real difference of method, not proof that either forecast is wrong. Compare cloud-only SLWC, rainwater and freezing precipitation separately; unknown must not become absence; method passport and analytic cases required before changing algorithms.
4. P1 runtime architecture: route_profile_vertical_policy.py:203–271 patches route and contract builders and policy functions; telegram_bot.py:25–28 installs meteorological policy. messenger/route_service.py imports route_profile_contract builder. Trace import order across Telegram/MAX/VK/web/CLI, test cold processes, replace patch chain only after characterization. Do not infer production output from inactive legacy code.
5. P1 product flow: messenger/menu_catalog.py has eight GFS products plus optional WN3. messenger/product_executor.py:21–22 lists eight including WN3 but excludes icing. Icing has dedicated router/service and no chat CSV by design. Audit saved recipe/schedule/export policy, do not silently add unsupported behavior.
6. P1 metadata: messenger/contracts.py:72–100 has common request/result, metadata is a free dict. Establish mandatory provenance and quality keys incrementally; use existing service boundaries and avoid a second core.

## Product program

Four equal workflows: point/region, route, time evolution, monitoring. 0–4000 m AGL is the intended low-altitude decision-support domain; retain pressure/MSL and higher calculation context when needed. Keep commands and existing products compatible. No operational go/no-go claim.

| Product | Existing implementation | Next acceptance target |
|---|---|---|
| /profile | gfs_core, profile_plot, messenger/profile_service | exact grid/run/time, p/z/T/Td/RH/wind, terrain mask, AGL and MSL |
| /aero | aero_product, aero_meteorology, aero_plot | parcel provenance, CAPE/CIN/zero levels, accessible mobile and expert diagram |
| /windgram | windgram_product, windgram_plot | time-height, LLJ/shear/inversions, common quality masks |
| /cloudgram | cloudgram_product, cloudgram_render | separate cloud base/ceiling, sentinel vs missing, cloud/precip/visibility |
| /meteogram | meteogram_core, meteogram_plot, report | accumulation intervals, UTC/local, mobile first; provider-specific units |
| /map | composite_map*, map_animation | common run and bounds, true grid resolution, no overlapping overlays |
| /icing | icing_meteorology, icing_render, icing_service | preserve screened composite, Godske layer overlap, distinguish cloud water and rain; missing mask |
| /route | route_profile*, route_service | ETA per point, terrain/vertical datum, same objective masks for simple/pro, quality coverage |
| /wn3 | weathernext3_* | optional source, capability contract, ensemble spread not deterministic certainty |
| monitoring | existing recipes/scheduler | actual new run, unchanged user recipe, no duplicate sends, explicit icing coverage |

Product flow: location/region/route -> product -> single lead or time range and altitude as applicable -> preview actual run/valid -> one editable progress message -> common result -> mobile/expert view -> repeat/export/save if supported. Preserve direct commands and all lead pagination; no duplicate platform calculations.

## Delegation queue and release gate

PILOT-001: read-only cloudCeiling task, see docs/agent-work/PILOT-001/task.json. Agent statuses blocked pending native runtime (package installed); the above findings are a single-context audit. Proposed initial budget 3 active contexts, 2 repair rounds, 45 minutes, not a claim of execution.

P0.1 chief-architect: scope, baseline, authority, trace and acceptance gates.
P0.2 meteorology-researcher: GRIB source/levels/units, method passports for ceiling and icing; synthetic oracle.
P0.3 software-engineer: explicit diagnostic and quality contract, cold-process import-order tests; one writer per file.
P0.4 visualization-architect: mobile/pro render contract, absent/unknown distinction, navigation and legend audit.
P0.5 independent-verifier: separate context, closed rubric, raw evidence; no release for critical fail/unverified.
Then migrate one product at a time: cloudgram/route semantics -> shared icing primitives -> profiles/time-height -> maps/meteogram -> monitoring/provider capabilities. Do not rewrite all modules at once or add infrastructure to the running bot.

Acceptance: original 16 cases (typical/boundary/failure), requirement matrix R01–R14, same snapshot and receipt; full unittest; two gfs_core live commands at Krasnodar +24 and Moscow +384; route/cloudgram/icing smoke; Telegram/MAX/VK and web/API parity, existing menu and commands; visual PNG review; runtime CPU/RAM and cache; separate independent verdict. Critical method/architecture changes require owner decision. No merge into main or deployment by this work.

## Follow-up 2026-12-07

See [PILOT-001 report](agent-work/PILOT-001/REPORT.md) for confirmed source and trace findings. Candidate fixes 4912b249 and ed655978 preserve explicit ceiling quality and resolve the common route builder/renderer on every transport. Five isolated ceiling contract tests passed; no full project test, live GRIB, native agent run or release is claimed. [PILOT-002](agent-work/PILOT-002/task.json) is the acceptance task, [PILOT-003](agent-work/PILOT-003/task.json) the subsequent icing-method audit. [Role queue](agent-work/QUEUE.md) is not a run receipt.

## Iteration 005: shared native terrain contract and mobile candidate

See [PILOT-005 ADR](agent-work/PILOT-005/ADR.md), [evidence](agent-work/PILOT-005/EVIDENCE.md) and [next scientific task](agent-work/PILOT-006/task.json). Two external public-source research receipts are real; native coding agents and separate independent verifier remain blocked. No change to icing/CAT thresholds, ceiling sentinel tolerance, production or messenger commands.
