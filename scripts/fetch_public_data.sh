#!/usr/bin/env bash
# Download the public GP snapshots used by the configs/public/* validation runs.
# CelesTrak returns the current element set, so re-running this refreshes epochs.
set -euo pipefail
cd "$(dirname "$0")/.."
out=data/samples/public
mkdir -p "$out"
base=https://celestrak.org/NORAD/elements/gp.php

fetch() {
  curl -sS --fail --max-time 60 --retry 3 -o "$out/$2" "$1"
  echo "fetched $2 ($(wc -c < "$out/$2") bytes)"
}

fetch "$base?CATNR=25544&FORMAT=TLE" iss_25544.tle
fetch "$base?CATNR=25544&FORMAT=JSON" iss_25544_omm.json
fetch "$base?CATNR=49260&FORMAT=TLE" landsat9_49260.tle
fetch "$base?CATNR=49260&FORMAT=JSON" landsat9_49260_omm.json
