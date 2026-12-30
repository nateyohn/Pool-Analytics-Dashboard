# Pool-Analytics-Dashboard

![Dashboard Preview](docs/executive_summary.png)

## Executive Summary
An end-to-end analytics and forecasting solution built to unify transactional data across facility management systems, POS software, and local weather history. By centralizing raw data from MemberSplash and Square via a Python ETL pipeline, this project delivers both **descriptive BI intelligence** (Power BI Star Schema) and **predictive operational forecasting** (LightGBM + Ridge ensemble) to optimize lifeguard staffing, pool attendance, and concession revenue.

> **Note on this repository:** The original production project loads data into a Supabase (PostgreSQL) database that Power BI connects to directly. This public repo version simplifies the ETL step to output cleaned CSVs (in `cleaned_data/`), and `scripts/prediction_model.py` is included with anonymized environment variables (`.env.example`) for architectural reference.

> **Note on data:** Because this is a public repository, the sample data here is synthetic and exists only to demonstrate the pipeline and dashboard. Production database credentials, facility coordinates, and raw operational datasets are omitted for privacy. All statistical and cross-validation metrics reported below come from the club's real historical records (4+ seasons).

![Dashboard Demo](docs/powerbi.gif)

## Table of Contents
- [Key Business Insights & Recommendations](#key-business-insights--recommendations)
- [Predictive Forecasting & Staffing Model](#predictive-forecasting--staffing-model)
- [Tech Stack & Architecture](#tech-stack--architecture)
- [Data Pipeline Architecture](#data-pipeline-architecture)
- [Power BI Data Model](#power-bi-data-model-star-schema)
- [Dashboard Visualizations](#dashboard-visualizations)
- [Repository Structure](#repository-structure)
- [How to Run Locally](#how-to-run-locally)
- [Future Improvements](#future-improvements)
- [About This Project](#about-this-project)

## Key Business Insights & Recommendations

> **Note:** The figures below come from the original analysis of 4+ seasons of the club's real data. Recommendations were presented to the club's board in June and are under consideration for next season.

- **Check-ins Are the Strongest Predictor of Concession Revenue (r = 0.83):** Daily facility check-ins were the strongest observed predictor of concession sales. Weather was a weaker single-variable signal: temperature was the strongest of six weather variables tested, with only a moderate relationship to check-ins (r = 0.51).
  - *Recommendation:* Focus on driving member and guest check-ins (e.g., an attendance-based loyalty perk such as *Visit 10 times, get 15% off at the Snack Shack*) to reward repeat visits.
- **Food Truck Events and Attendance (+27% Check-ins):** After controlling for day of week, peak holidays (4th of July), and weather, food truck days were associated with a **27% increase in overall pool check-ins**, with no evidence that outside vendors cannibalized native concession sales.
  - *Recommendation:* Expand the number of food truck events given the net-positive traffic lift.
- **Inventory Stockout Risk:** Combined domain experience (lifeguard operations) with item-level sales data to identify recurring stockouts of top-selling concession items.
  - *Recommendation:* Expand capacity of top-selling items (soft pretzels) to meet peak demand and reduce sales lost to stockouts.
- **Projected Lifeguard Staffing Savings (~40–170 hrs / ~$530–$2,200 per season):** Replaced a static 6-to-7-guard seasonal schedule with dynamic, forecast-driven staffing tiers. Based on 4–4.5 hr shifts, a conservative 2-hr early-cut floor on slow days, and a $13/hr blended wage baseline, dynamic tiering projects ~40–170 avoidable idle guard hours on slow days (23.7%) over staffed that can be saved or reallocated toward peak coverage.

## Predictive Forecasting & Staffing Model

Located in `scripts/prediction_model.py`, this two-stage production pipeline generates 7-day rolling attendance forecasts, recommended guard tiers, and expected concession net sales using **29 engineered calendar, weather, and event features** (feels-like lags, dew point, heat surge, rain washout risk, holiday proximity, school-out ramps, and event flags).

### Model Architecture
- **Stage 1 — Check-In Forecaster (`CheckinBlendModel`):** Ensemble blend of **LightGBM** (65% weight, quantile loss $\alpha = 0.60$) and **Ridge regression** (35% weight), with a historical median fallback override for July 4th. Using quantile loss $\alpha = 0.60$ intentionally builds a conservative **+9.15 swimmer safety bias** to minimize under-staffing risk.
- **Stage 2 — Concession Sales Forecaster (`StratifiedRateSalesModel`):** Lightweight lookup multiplier layered onto predicted check-ins using historical **median spend per check-in** stratified by `is_weekend` and `has_food_truck`.

### Leave-One-Season-Out Cross-Validation Results (342 Clean Operating Days)

| Target / Metric | Model (Honest CV) | Calendar Baseline (`off_day` + `school_out` avg) | Lift vs. Baseline |
| :--- | :---: | :---: | :--- |
| **Check-ins MAE** | **90.24** | 128.30 | **-29.7% lower error** |
| **Check-ins R²** | **0.54** | 0.03 | Strong lift over calendar baseline |
| **Staffing Exact Tier** | **59.6%** | 53.2% | **+6.4 pts** |
| **Staffing Within 1 Tier** | **98.5%** | 94.4% | **+4.1 pts** (+9.15 swimmer safety bias) |
| **Concession Sales R²** *(actual check-ins)* | **0.66** | — | Upper bound; validates spend-rate logic |
| **Concession Sales R²** *(end-to-end)* | **0.39** | — | Compounds weather/attendance error |

Note on Sales Model: Using actual attendance, the stratified spend-rate model explains 66% of concession sales variance ($R^2 = 0.66$, consistent with the $r = 0.83$ check-ins-to-sales correlation above). End-to-end ($R^2 = 0.39$) is lower only because it uses predicted check-ins from a week out, compounding weather forecast error on slow/rainy days.

## Tech Stack & Architecture

- **Data Extraction & Ingestion:** Raw CSV exports from **MemberSplash** (membership/check-ins) and **Square POS** (concessions).
- **ETL & Forecasting Pipeline (Python):**
  - Cleaned messy text, standardized irregular time formats, and engineered 29 weather/calendar/event features.
  - Fetched hourly historical and 7-day forecast weather data via the **Open-Meteo API**.
  - Trained and evaluated the dual-model forecasting pipeline (`LightGBM`, `scikit-learn`).
- **Semantic Modeling & Visualization (Power BI):** Star Schema model with custom DAX time-intelligence measures (YoY seasonal growth) and a week-by-week summer attendance heatmap.

> In the original production version, the pipeline upserts directly into a Supabase (PostgreSQL) database that Power BI connects to live.

## Data Pipeline Architecture
```text
[ MemberSplash CSVs ] ──┐
[ Square POS CSVs   ] ──┼─> [ Python ETL Script ] ──> [ Open-Meteo API ]
                        │          │
                        │          v
                        │   [ Cleaned CSVs / Supabase (prod) ]
                        │          │
                        │          ├──> [ Dual-Model Forecaster (LightGBM + Ridge) ]
                        │          │          (7-day check-ins, guard tiers, sales)
                        │          v
                        └────────> [ Power BI Dashboard ]
```

## Power BI Data Model (Star Schema)

![Power BI Relational Model](docs/data_model_schema.png)

- **Star Schema Architecture:** Centered around three core transactional fact tables (`fact_membership_sales`, `fact_checkins`, `fact_concession_sales`) and an hourly log (`fact_weather`).
- **Conformed Dimensions:** Shared dimension tables (`dim_date`, `dim_hour`) filter multiple fact tables simultaneously via single-direction `1:*` relationships, ensuring strict data integrity and performant cross-filtering.
- **Dedicated Measure Table:** Isolated `_Measures` table storing all DAX calculations (YoY growth, moving averages, period comparisons) for clean model organization.

## Dashboard Visualizations

### 1. Executive Overview
![Executive Overview Page](docs/executive_summary.png)
Top-line KPIs (total snack shack sales, total check-ins, and total membership sales), each with a YoY comparison callout. Below that, a dual-axis chart overlays check-ins and snack shack sales against temperature alongside day/hour matrices and item-level breakdowns.

### 2. Concession & Inventory Performance
![Concession Performance Page](docs/concessions.png)
Total sales KPI with YoY growth, plus sales broken out by day of week, temperature bucket, item, and weather description. Includes a day-by-hour sales matrix and an item-by-temperature-bucket table behind the stockout recommendation.

### 3. Check-In & Attendance Analytics
![Check-In Analytics Page](docs/check_ins.png)
Total check-ins KPI with YoY growth, broken out by weather condition, member type, temperature, and hour of day. Includes a day-by-hour matrix highlighting peak attendance windows.

### 4. Membership Sale Analysis
![Membership Sales Page](docs/membership_sales.png)
Total memberships sold and revenue KPIs with YoY growth, broken out by membership/fee type and month to highlight seasonal peaks.

## SQL Analysis

Queries used to validate findings (top sellers and correlations) are in [`sql/`](sql/). Written for the production PostgreSQL (Supabase) database and included for reference.

## Repository Structure
```text
Pool-Analytics-Dashboard/
├── scripts/               # Python ETL, food truck analysis, and dual-model forecaster (prediction_model.py)
├── sql/                   # Analysis queries (PostgreSQL)
├── raw_fake_data/         # Synthetically regenerated source CSVs (MemberSplash, Square, weather)
├── cleaned_data/          # Cleaned/processed output from the ETL pipeline
├── dashboard/             # Power BI (.pbix) dashboard file
├── docs/                  # Dashboard screenshots used in this README
├── .env.example           # Environment variable template (Supabase URL/key, pool coordinates)
├── requirements.txt       # Python dependencies
├── .gitignore
├── .gitattributes
├── LICENSE.txt
└── README.md
```

## Tech Stack & Dependencies

- **Language:** Python 3.13
- **ETL & Analysis:** `pandas`, `numpy`, `requests`, `python-dateutil`, `openpyxl`, `statsmodels`
- **Machine Learning:** `lightgbm`, `scikit-learn`, `joblib`, `python-dotenv`
- **Database & Storage:** CSV (public repo) / Supabase PostgreSQL (production)
- **Business Intelligence:** Power BI Desktop (DAX, Power Query)

## How to Run Locally

1. **Clone the repository:**
   ```bash
   git clone [https://github.com/nateyohn/Pool-Analytics-Dashboard.git](https://github.com/nateyohn/Pool-Analytics-Dashboard.git)
   cd Pool-Analytics-Dashboard
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Run the ETL pipeline:**
   ```bash
   python scripts/pool_data_etl_script.py
   ```

4. **Open the Power BI dashboard:**
   Open `dashboard/pool_data_analysis.pbix` in Power BI Desktop. It reads directly from the CSVs in `cleaned_data/`, so no database connection is required.

5. **(Optional) Run the food truck analysis:**
   ```bash
   python scripts/food_truck_checkins_analysis.py
   ```
   Runs on the synthetic sample data; results are illustrative only.

*(Note: `scripts/prediction_model.py` requires live Supabase credentials and environment variables defined in `.env.example` and is provided for code review and architectural reference.)*

## Future Improvements
- **Automate ingestion:** Replace manual CSV exports from MemberSplash/Square with scheduled API pulls to eliminate manual extraction steps.
- **Concession model tuning:** Incorporate item-level POS features and temperature-adjusted spend rates to tighten end-to-end sales forecast accuracy.
- **Real-time refresh:** Migrate from manual/scheduled Power BI refresh to a near-real-time pipeline for same-day operational decisions.

## About This Project
This project was built to analyze 4+ seasons of real attendance, sales, and weather data for a regional swim club, with findings, dynamic staffing forecasts, and strategy recommendations presented directly to the club's executive board. Underlying data in this public repository has been synthetically regenerated to protect member and business privacy.

Built by Nate Yohn, Information Systems & Analytics student at Shippensburg University.  
📧 nate.m.yohn@gmail.com | [LinkedIn](https://www.linkedin.com/in/nate-yohn-54763524a/)

## License
This project is licensed under the MIT License. See the `LICENSE.txt` file for details.