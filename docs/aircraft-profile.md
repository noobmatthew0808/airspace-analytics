# Aircraft profile

Read-only identity and daily history queries are independent, avoiding raw observation scans. Optional local metadata CSV: `.airspace-state/aircraft-metadata.csv` (columns `icao24,registration,firstflightdate,built,serialnumber,operator,model,typecode`). No new provider or automatic bulk download. Only matching hex AND registration metadata is used; missing dates remain unknown. OpenSky legacy snapshots are not current; do not treat them as authoritative for new aircraft. The age must never be derived from receiver first sighting. Existing history endpoint unchanged.
