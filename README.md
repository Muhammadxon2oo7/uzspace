# Hydrolitics — From flood pixels to inspection priorities

**Uzspace Hackathon 2026 · Challenge 1: Flood Impact Analysis (Sardoba Dam Breach, 1 May 2020)**

> Work in progress — this README is completed as each pipeline stage lands.

Hydrolitics maps likely new flooding from a Sentinel-1 pre/post pair, separates it from permanent water,
and turns the flood footprint into potentially exposed cropland (ha), roads (km) and a ranked list of
locations to check first. Everything runs offline on a laptop from the official data pack.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python run_pack.py --pack /path/to/uzspace_ch1_sardoba_flood_pack --out outputs/
```

The data pack is **not** included in this repository (see *Data* below).
