# CCTV Traffic Analyzer

## Project Background
Jakarta is one of the most congested cities in the world, not just in Indonesia, with traffic jams costing billions of dollars in lost productivity every year. 
On the good side, several road in Jakarta already has a wide network of publicly accessible CCTV cameras. Recent advances in computer vision now make it entirely feasible to automatically analyze CCTV camera snapshots for vehicle presence, density, and type. 

This project aims to build an end-to-end automated pipeline that captures the traffic snapshots from publicly accessible Jakarta CCTV cameras. Our project main goals are: <br>
1. Build a fully automated web scraping pipeline that captures timestamped CCTV snapshots from multiple Jakarta traffic camera URLs on a scheduled, recurring basis without any manual intervention <br>
2. Deploy a YOLO-based computer vision model that classifies each image as traffic jam or clear, counts the total number of vehicles, and breaks down vehicle types such as sedans, motorcycles, trucks, and buses <br>
3. Produce a structure dataset stored in Supabase that reveals clear hourly traffic patterns across Jakarta roads, enabling evidence-based insights for commuters and urban planners. <br>

## Project Flow
<img width="972" height="446" alt="image" src="https://github.com/user-attachments/assets/beb1181a-a6e0-44ef-87a6-7bedcfe99d03" />

## Running

```bash
cp .env.example .env          # fill in Supabase credentials
pip install -r requirements.txt
playwright install chromium
python scrape_pipeline.py     # writes run_summary.json; exits non-zero on data loss, or if every CCTV source has been offline for > 24 h
```

Unit tests (no credentials, browser or model needed):

```bash
pip install -r requirements-dev.txt
python -m pytest -q tests
```

**Note on `vehicle_count`:** it counts four-wheel motorised detections only (`car + bus + truck`). Motorcycles and bicycles are stored in their own columns.

Setting up your own GitHub + Supabase deployment: `docs/SETUP_GUIDE.md` (database schema in `sql/migrations/`). Reliable hourly triggering (external scheduler, self-hosted runner): `docs/SCHEDULING_OPTIONS.md`.

Documentation: `docs/BASELINE_AUDIT.md` (audit of the original code), `docs/CHANGELOG_STAGE2.md` (fixes and measurements), `docs/B2_ACTIONS_BASELINE.md` (operational baseline of the original deployment). The original pipeline is preserved unchanged in `baseline/scrape_pipeline_v0.py` for reproducible comparison.

## Credits

The original pipeline was written by **Muchammad Malik** ([mmalik17/cctv-traffic-analyzer](https://github.com/mmalik17/cctv-traffic-analyzer), commit `11aeb41`). Commit `ebf0e8a` in this repository is an unchanged copy of that code. Later commits extend it for research use. The original repository has no license file; permission to redistribute has been requested from the author.
