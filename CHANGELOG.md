Warning: truncated output (original token count: 18540)
Total output lines: 603

# v1.10.81 — Speed up the Traffic month view and fix the Planespotters logo

- Render a saved activity calendar immediately, start its refresh before the main chart, and refresh it in the background every five minutes.
- Switch the monthly activity calendar and daily ranking table in place.
- Match the Planespotters shortcut's display name to its favicon domain so the logo loads instead of showing initials.

# v1.10.80 — Fit paired launcher links on phones

- Keep pairs of short homepage shortcuts side by side on narrow phones, with tighter spacing for the smallest screens and wrapping for longer labels.

# v1.10.79 — Refine Settings tabs and launcher links

- Give each API family its own compact tab, reduce ADS-B provider spacing, and separate App Store detail cards from their clickable titles.
- Show the most recent recorded Healthchecks downtime in each check summary.
- Keep homepage secondary links together in a wrapping row and show favicons for Planespotters, HPRadar, adsb.win, Fly Overhead, and AvDelphi shortcuts.

# v1.10.78 — Expand App Store and feeder shortcuts

- Let Settings monitor multiple Apple App Store links, check them individually, and reuse the existing ntfy topic for release alerts.
- Fit the Settings and Server Status tabs without horizontal scrolling, and show Health checks as soon as that tab opens.
- Support a third launcher shortcut with either an external URL or a local port and path.
- Preserve the built-in FlightDeck monitor and existing homepage shortcuts.

# v1.10.77 — Organize Settings and clarify update completion

- Group Settings into Overview, APIs, Server Status, Website Updates, and App Store Monitoring sections, with nested Network, Live readings, Performance & Cooling, and Health checks tabs.
- Give FlightDeck its own App Store Monitoring details panel and align API provider key and verification indicators and wording.
- Confirm the website has restarted before showing update completion, and keep updater action buttons inline on phone screens.
- Add regression coverage for Settings navigation, preserved controls, updater lifecycle, and compact mobile actions.

# v1.10.76 — Keep foreground Traffic reads responsive

- Let background pattern refreshes claim the database only for one indexed day at a time, yielding the read slot to chart and calendar requests between windows.
- Retry short-lived database-busy responses for the activity calendar while its current view remains open.
- Add regression coverage for lock yielding and the calendar retry path.

# v1.10.75 — Keep the Traffic calendar rendering

- Use the active Traffic metric when rendering the activity calendar and its daily ranking graph, preventing an undefined-variable error during all-time pattern refresh.
- Add a regression check for both calendar rendering paths.

# v1.10.74 — Keep Traffic patterns available during refresh

- Read all-time hourly history in one-day indexed windows, retaining the existing aircraft-session continuity and recorded-coverage calculations while reducing per-query timeout risk.
- Revalidate the all-time aggregate every five minutes while Traffic is open. Once a five-minute snapshot expires, serve the last successful result while one background refresh runs; failed refreshes preserve that result for retry.
- Keep the last successfully rendered weekday/hour aggregates in browser storage so Traffic can draw them immediately after navigation or reload, then revalidate and replace them when fresh data arrives. No raw observations are copied or persisted.
- Preserve Traffic metrics, filters, exclusions, calculations, chart controls and layout; add regression coverage for stale responses, refresh cadence and browser snapshots.

# v1.10.73 — Stream and optimise all-time Traffic patterns

- Use the existing `sightings_hourly(hour_bucket, icao)` index for the normal unfiltered weekday/hour averages. Avoid joining every historic row to `seen_aircraft` or `route_cache` when those metadata fields are not used.
- Read hourly history in contiguous, bounded time windows and carry aircraft-session state across window boundaries. Stream hour/day aggregates so memory use no longer grows with a set for every aircraft-hour and every calendar day.
- Aggregate minute coverage in bounded windows too, combining split-hour totals without changing partial-day eligibility.
- Preserve the existing Traffic UI, metrics, session-gap/callsign rules, exclusions, London timezone handling, and filtered airline/category behaviour. Add equivalence, chunk-boundary, coverage and SQLite query-plan regression tests. Aerodrome remains read-only.

# v1.10.72 — Faster Traffic analytics queries

- Replace the unnecessary full-table `GROUP BY` over Aerodrome's callsign-keyed `route_cache` with a direct indexed join on its primary key. Preserve airline/operator enrichment and filtering while avoiding a full route-cache scan and temporary grouping for both the main Traffic chart and all-time pattern summaries.
- Add query-plan regression coverage to require indexed callsign lookup and retain airline-filter correctness. No Aerodrome schema or data changes; no unrelated pages or services changed.

# v1.10.71 — Repair performance controls and speed up Traffic

- Fix incorrectly escaped Bash parameter expansions in both root-owned performance helper scripts; add end-to-end shell tests for silent/maximum actions, request validation and result reporting.
- Start the saved Europe/London performance scheduler with the web server. Detect stale root-owned helper copies and clearly request a one-time installer refresh rather than silently timing out.
- Make the installer refresh and restart only the Airspace Analytics performance-control path unit when rerun; no ADS-B feeder, Aerodrome or Docker services are touched.
- Cache all-time weekday/hour summaries for ten minutes and warm that aggregate cache in the background after startup. Aerodrome remains read-only; no raw observations are copied or persisted.
- Load the Traffic activity calendar and all-time pattern summaries independently, isolating panel errors. Queue read-only analytics behind an active query instead of failing immediately during warm-up.
- Add targeted scheduler, cache, shell-helper and Traffic-loading regression tests. Preserve existing Traffic charts, filters, exclusions and breakdowns.

# v1.10.70 — FlightDeck App Store update alerts

- Monitor the UK App Store listing for FlightDeck every 10 minutes. Notify through the existing Airspace Analytics ntfy server, topic and saved token when the version changes; include release notes and a direct App Store link. Add Settings status and manual check. First run records the current version without sending a false alert. No changes to aircraft alert rules, receiver, Aerodrome or feeder services.

# v1.10.69 — Scheduled performance and cooling controls

- Add trusted-network dashboard controls for Silent and Maximum performance, using the existing CPU latency service and powerprofilesctl profiles; add editable daily UK-local schedule. No feeder, Aerodrome database, analytics or iOS app changes.

# v1.10.68 — Read-only server temperature monitoring

- Add Settings server status with CPU package temperature, interval CPU usage, RAM, current power profile and exposed fan RPM; local 24-hour temperature history, sampled once per minute, and 1-hour/24-hour charts. No fan, power, network or feeder changes. Missing hardware data remains unavailable.

# v1.10.67 — Local aircraft reference sources

- Import tar1090's full CSV registry in a separate local SQLite index; add bounded ADSBdb receiver-driven aircraft and route requests, with private raw retention and stale route handling. Existing SkyLink, OpenSky, live receiver and verified routes retain precedence. No new live data feed or Aerodrome changes.

# v1.10.66 — Flight Tracker live status and departure gates

- Include currently tracked registrations in the existing shared live aircraft cache. Match fresh airborne data by registration, flight time window and compatible callsign or corroborated route; display the observed callsign and preserve confirmed operational status. Do not fabricate take-off time or ETA. Pass matched live callsign to ACARS. Consume FlightByte documented status phase and AirLabs single-flight timing/status fields. Poll closer to departure within existing quotas, include Berlin timezone fallback, and clearly report missing departure gates in provider diagnostics. No ACARS adapter changes.

# v1.10.65 — Cleaner Flight Tracker source layout

- Remove inline provider names and received timestamps from timings, airport facts, aircraft, weather and ACARS message cards. Centralize provider diagnostics, field and message provenance, links and credits in Data sources. Translate known provider statuses into readable labels while retaining details. No backend, collection, notification, API or settings changes.

# v1.10.64 — Clean current flight cards and reliable ACARS notifications

- Remove visible flight timeline; update status and ETA silently, prevent stale status regressions, prefer FlightByte estimates, preserve current arrival/departure facts and suppress obsolete assignment notifications. Stop routine polling after confirmed arrival and post-arrival window. Expire push backlog after 20 minutes. Enable ntfy caching for short summaries and assignment notifications. Show delivery counts and AI status, separate archive-only records, suppress compatible duplicate metadata, retain personal Airframes raw messages locally for 24 hours, retain existing public archive rules, and improve conservative local weather and label summaries. Existing ACARS adapters unchanged.

# v1.10.63 — Groq connection diagnostics

- Identify the HTTP client explicitly and display sanitized Groq permission, authentication and Cloudflare error details. Refresh s…13540 tokens truncated…onnection test.
- Improve malformed aircraft field handling and broaden A340/747 ICAO type presets.
- Update obsolete Traffic contract tests to match v1.9.8 and require all tests to pass cleanly.

- New compact Alerts tab beside Traffic; previous Traffic drilldown, charts and launcher unchanged.
- Per-aircraft ICAO hex state tracking, independent rules for type, registration, callsign, hex, operator or military; distance and minimum/maximum barometric altitude filters.
- Live Ultrafeeder JSON polling with receiver.json location, read-only Aerodrome metadata fallback, and separate local alerts-only SQLite state (not a second sightings database).
- ntfy settings, optional bearer token, test push and recent events. Events rearm on confirmed exit, not a shared type-wide cooldown; handles temporary position loss and signal jitter.
- Work in isolated feature branch pending local receiver/ntfy acceptance and full regression checks; release to main only after review.

# Changelog

## v1.9.8 — 13 November 2026
- Make launcher management a compact list with individually expandable shortcut editors; keep Save, Remove, Reorder, Add and Restore Defaults.
- Leave the v1.9.7 daily Traffic default, automatic midnight rollover, measure buttons, all-time average exclusions, database navigation and dark theme unchanged.
- Add regression tests for editor rendering and existing controls. No Aerodrome or feeder changes.


## v1.9.7 — 13 November 2026
- Default Traffic to today's Europe/London calendar day with its full hourly x-axis, without changing zoom or saved aircraft history. Roll to the next date at midnight and on tab return.
- Offer Visits, Aircraft and Samples as live buttons beside the Traffic heading; keep dark theme only.
- Exclude 9 November 2026 from all-time weekday/hour averages by default. Add/remove other excluded days in Settings. This browser-only preference never changes Aerodrome's SQLite data or the main graph.
- Keep launcher link management collapsed until selected. Make the existing Aerodrome database details panel an invisible link to the database explorer.
- Preserve current service launcher, charts, date heatmap, database browsing, and updater logic; add new regression tests.


## v1.9.6 — 11 November 2026
- Roll back v1.9.5's unsupported Safari deep-link scheme after iOS reported invalid addresses.
- Restore the exact working v1.9.4 launcher: normal HTTP(S) links and prior browser behaviour.
- Add regression tests. Leave all charts, calendars, database code, styling and updater unchanged.


## v1.9.5 — 11 November 2026
- On iOS Home Screen web apps, launcher links request full Safari via the iOS 17+ x-safari-http(s) URL scheme (including HTTP local addresses).
- Leave links unchanged in regular Safari, Android, desktop browsers, and internal Airspace Analytics navigation.
- Add browser-simulation regression tests for both local and external launcher links.
- No edits to styles, database, Aerodrome collection, heatmaps, charts, or updater.


## v1.9.4 — 11 November 2026
- Fix launcher error `$(...).forEach is not a function` by using the multi-element `$$()` selector.
- Add a regression test for single-element selectors used with Array methods.
- No changes to traffic charts, database, heatmap, links, logos, updater, or styling.


## v1.9.3 — 11 November 2026
- Restore Aerodrome to View Stats and repair ADSB.im's port to 1099 on existing browsers, keeping custom launcher shortcuts.
- Show official Aerodrome and SkyStats icons; improve icon fit and permit only their trusted image hosts.
- Prevent a future-month selection from hiding the year calendar with “Start must be before end”. Back to year remains available.
- Preserve the entire ADS-B analytics/query engine, charts, zoom, calendar rendering, and updater.


## v1.9.2 — 11 November 2026
- Equal-size month cards throughout the year activity calendar on desktop and mobile.
- Unrecorded days remain blank, and tapping a month works as before.
- No changes to aircraft statistics or other website sections.

## v1.9.1 — 11 November 2026
- Complete the exact requested launcher shortcuts and service-logo fallback, including browser migration of previously saved built-in shortcuts.
- Preserve the existing mobile Traffic layout and 38 passing tests while refining desktop graph/calendar proportions.
- Keep the Settings shortcut editor functional with logo-domain and secondary feeder-map fields.


## v1.9.0 — 11 November 2026
- Desktop-only Traffic layout: a wider working area, shorter main traffic chart and six calendar months per row on large monitors. Phone Traffic layout and its graph interactions remain unchanged.
- Launcher rebuilt into **View Stats** and **Feeder Website Status** with the exact supplied receiver addresses, plus independent feeder-map links for Plane Finder and ADS-B Exchange.
- Brand-coloured icons use service website favicons where available, with matching readable local fallback marks when offline. Existing app favicon is used for the Airspace Analytics tile.
- One-time migration refreshes the built-in link destinations while preserving custom-added links; the Settings editor now supports group, logo domain and an optional second link.
- No Aerodrome database, ADS-B feeder, systemd service, retention, or updater logic changes.


## v1.8.0 — 10 November 2026
- Year calendar now leaves days with no actual observed aircraft empty rather than colouring zero-filled API buckets. Unobserved days have faint unboxed date numbers only.
- Year calendar is the default. Tap anywhere on a month card to open that month's daily calendar; tap the year button to return. Removed the Year/Month selector.
- Added verified airline ICAO callsign prefixes observed in the user's hourly export (Eurowings, BA Cityflyer, Norwegian, ITA, easyJet Switzerland, DHL, AJet, Air Algérie, AeroLogic, etc.) and normalised known 3-letter operator codes to full names.
- Actual user export analysis: 3,972 hourly records; 424 commercial records had previously unrecognised nonblank callsign prefixes; 223 had no usable callsign/operator. Residual Unknown is kept rather than invented.
- All Aerodrome and receiver data remain read-only. No feeder or service configuration changed.


## v1.7.0 — 10 November 2026
- Sparse traffic charts place year/month/week bars at the left, retaining full-width time scale.
- No transient corner notifications.
- Year heatmap is a full 12-month calendar of daily traffic; select a month for its month calendar.
- Removed Week and Day heatmap controls.
- GitHub updates are one-click from trusted local/Tailscale clients, with same-origin checks but no update token required.
- Estimated commercial visits first marked Unknown are attributed to a recognised airline if a callsign appears later within the same continuous visit.
- Added tests for sparse chart layout, calendar drilldown and airline late identification.

# Changelog

## v1.5.0 — 10 November 2026
- Restored v1.3 traffic chart zoom behaviour, rather than v1.4 fixed year-to-hour navigation.
- Hourly and average-by-hour charts fit phone width, with every hour labelled on 24-hour views.
- Selected date period moved to a header above the main graph; hourly x-axis shows hour numbers only.
- Removed horizontal chart scrolling and touch pointermove tooltips; taps still zoom into traffic intervals.
- Replaced sidebar/mobile bottom tabs with Home, Traffic and Patterns at top left, Settings cog at top right.
- Removed Compare, Aircraft and Saved Views navigation; moved Database into Settings as a link.
- Kept the v1.3 analytics and read-only Aerodrome database engine. Added an optional read-only script for unknown airline diagnosis.
- Single chart-style button controls all breakdown panels.

# Changelog

## 1.3.0 — Flexible analysis and cleaner presentation

- Replaced time-preset chips and the 46-hour example with a single duration control (minutes through years), custom UK date/time range, or all history. Available in Traffic, Patterns and Compare.
- Remove explanatory boxes, installation/about section, and recurring caveat banners; retain real error messages.
- Fix weekday averages showing 0 after a fresh Aerodrome install: include observed partial days when enough minute samples exist; no sample now returns null/dash, not zero.
- Separate commercial airline breakdown from all-aviation operator breakdown. Add conservative airline-prefix inference from recognised commercial callsigns; no records or categories are overwritten.
- Make existing update pairing automatic on the browser that already has a token, and hide the token input under optional new-browser pairing. The backend remains authenticated.
- Numeric comparison offset rather than a list of arbitrary preset choices.


## 1.2.0 — Compact redesign

- Separate application launcher at `/`, with Airspace Analytics pinned as the first link. No duplicated statistics, large hero, or promotional copy.
- Analytics workspace available at `/analytics` on the **same port**, retaining the existing Aerodrome read-only data APIs.
- Reduced analytics navigation to Traffic, Patterns, Compare, Aircraft, Database and Settings.
- Simplified Traffic view: single primary graph, metric toggle, quick date choices, automatic grouping, click-to-drill, Zoom out/Reset, and line/bar modes.
- Moved aviation breakdowns, deeper filters, explanations and saved views into collapsible sections.
- Launcher links now support Add, Remove, Move up/down, Reset defaults and editable full URLs/ports; the pinned Analytics link cannot be accidentally deleted.
- Retained the existing in-app authenticated GitHub updater and prior `sessionStorage` update token.
- Mobile interface and typography redesigned for density and clarity.

## 1.1.0

Original release with Aerodrome read-only reporting, update controls, and historical analysis.

