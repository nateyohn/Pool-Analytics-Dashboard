# Pool-Analytics-Dashboard

![Dashboard Preview](docs/executive_summary.png)

## Executive Summary
An end-to-end analytics solution built to unify transactional data across facility management systems, POS software, and local weather history. By centralizing raw data from MemberSplash and Square via a Python ETL pipeline, this project delivers actionable operational intelligence to maximize pool attendance and concession revenue.

> **Note on this repository:** The original project loads data into a Supabase (PostgreSQL) database that Power BI connects to directly. This public repo version simplifies that step: the ETL pipeline outputs cleaned CSVs (in `cleaned_data/`) instead of connecting to a live database, so anyone cloning this repo can run it without needing their own Supabase instance.

> **Note on data:** This is a public repository, so the data here is synthetic and exists only to demonstrate the pipeline and dashboard. It does not reproduce the statistical results from the original analysis. The figures reported below (r = 0.83, r = 0.51, +27%, etc.) come from the club's real records, which are not public.

![Dashboard Demo](docs/powerbi.gif)

## Table of Contents
- [Key Business Insights & Recommendations](#key-business-insights--recommendations)
- [Tech Stack & Architecture](#tech-stack--architecture)
- [Data Pipeline Architecture](#data-pipeline-architecture)
- [Power BI Data Model](#power-bi-data-model-star-schema)
- [Dashboard Visualizations](#dashboard-visualizations)
- [Repository Structure](#repository-structure)
- [How to Run Locally](#how-to-run-locally)
- [Future Improvements](#future-improvements)
- [About This Project](#about-this-project)

## Key Business Insights & Recommendations

> **Note:** The figures below (r = 0.83, r = 0.51, +27%, etc.) come from the original analysis of 4+ seasons of the club's real data. They will not reproduce from the synthetic sample data in this repository, which exists only to demonstrate the pipeline and dashboard. Recommendations were presented to the club's board in June, during the season, and are under consideration for next season.

* **Check-ins Are the Strongest Predictor of Concession Revenue (r = 0.83):** Daily facility check-ins were the strongest observed predictor of concession sales. Weather was a weaker signal: temperature was the strongest of six weather variables tested, with only a moderate relationship to check-ins (r = 0.51).
  * *Recommendation:* Since attendance drives sales, focus on driving member and guest check-ins. Implement an attendance-based loyalty perk (e.g., *Visit 10 times, get 15% off at the Snack Shack*) to reward repeat visits.
* **Food Truck Events and Attendance (+27% Check-ins):** After controlling for day of week, peak days (4th of July) and weather, food truck days were associated with a **27% increase in overall pool check-ins**, with no evidence that outside vendors cannibalized native concession sales, indicating net-positive traffic.
  * *Recommendation:* Expand the number of food truck events given the sizable uptick in attendance.
* **Inventory Stockout Risk:** Combined domain experience (lifeguard operations) with item-level sales data to identify recurring stockouts of top-selling concession items.
  * *Recommendation:* Expand capacity of top-selling items (soft pretzels) to meet current demand and reduce sales lost to stockouts.

## Tech Stack & Architecture

* **Data Extraction & Ingestion:** Manually extracted raw, unformatted CSV exports from **MemberSplash** (membership/check-ins) and **Square POS** (concessions).
* **ETL Pipeline (Python/Pandas):**
  * Cleaned messy text, standardized irregular time formats, and calculated derived fields.
  * Fetched historical hourly weather data via the **Open-Meteo API** (temperature, precipitation, wind speed, feels-like calculations).
  * Outputs cleaned, structured CSVs to `cleaned_data/` for the dashboard to read directly.
* **Semantic Modeling & Visualization (Power BI):** Loads the cleaned CSVs to build a Star Schema model, complete with custom DAX time-intelligence measures (YoY seasonal growth).

> In the original production version of this project, the pipeline upserts directly into a Supabase (PostgreSQL) database that Power BI connects to live. This repo simplifies that step to local CSVs so it can be run without a database.

## Data Pipeline Architecture
```
[ MemberSplash CSVs ] ──┐
[ Square POS CSVs   ] ──┼─> [ Python ETL Script ] ──> [ Open-Meteo API ]
                        │          │
                        │          v
                        └──> [ Cleaned CSVs ] ──> [ Power BI Dashboard ]
```

## Power BI Data Model (Star Schema)

![Power BI Relational Model](docs/data_model_schema.png)

* **Star Schema Architecture:** Centered around three core transactional fact tables (`fact_membership_sales`, `fact_checkins`, `fact_concession_sales`) and an hourly log (`fact_weather`).
* **Conformed Dimensions:** Shared dimension tables (`dim_date`, `dim_hour`) filter multiple fact tables simultaneously via single-direction `1:*` relationships, ensuring strict data integrity and performant cross-filtering.
* **Dedicated Measure Table:** Implemented an isolated `_Measures` table to store all DAX calculations (YoY growth, moving averages, period comparisons) for clean model organization.

---

## Dashboard Visualizations

### 1. Executive Overview
![Executive Overview Page](docs/executive_summary.png)
Top-line KPIs (total snack shack sales, total check-ins, and total membership sales), each with a YoY comparison callout. Below that, a dual-axis chart overlays check-ins and snack shack sales against temperature to visualize the relationship, alongside a day/hour matrix for both check-ins and sales and an item-level sales breakdown.

### 2. Concession & Inventory Performance
![Concession Performance Page](docs/concessions.png)
Total sales KPI with YoY growth, plus sales broken out by day of week, temperature, temperature bucket, item, and weather description. A day-by-hour sales matrix highlights peak and low sales windows (conditional formatting flags high/low cells), and an item-by-temperature-bucket table shows which products sell best under which conditions, the data behind the stockout recommendation above.

### 3. Check-In & Attendance Analytics
![Check-In Analytics Page](docs/check_ins.png)
Total check-ins KPI with YoY growth, plus check-ins broken out by weather condition, member type (child/adult/unknown), temperature, and hour of day. A day-by-hour matrix shows peak attendance windows (Saturday mornings stand out).

### 4. Membership Sale Analysis
![Membership Sales Page](docs/membership_sales.png)
Total memberships sold and total membership revenue KPIs, each with YoY growth. Revenue is broken out by membership/fee type (membership fee, guest fee, equity fee, etc.) and by month, showing clear seasonal peaks around April and the summer months.

---

## SQL Analysis

Queries used to check the findings above (top sellers and correlations) are in [`sql/`](sql/). They were written for the production PostgreSQL (Supabase) database and are included for reference.

## Repository Structure
```
Pool-Analytics-Dashboard/
├── scripts/               # Python ETL scripts (extraction, cleaning, weather API, food truck analysis)
├── sql/                   # Analysis queries (PostgreSQL)
├── raw_fake_data/         # Synthetically regenerated source CSVs (MemberSplash, Square, weather)
├── cleaned_data/          # Cleaned/processed output from the ETL pipeline
├── dashboard/             # Power BI (.pbix) dashboard file
├── docs/                  # Dashboard screenshots used in this README
├── requirements.txt       # Python dependencies
├── .gitignore
├── .gitattributes
├── LICENSE.txt
└── README.md
```

## Tech Stack & Dependencies

* **Language:** Python 3.13
* **ETL Libraries:** `pandas`, `numpy`, `requests`, `python-dateutil`, `openpyxl`
* **Analysis Libraries:** `statsmodels`
* **Database & Storage:** CSV (Supabase/PostgreSQL used in the original production version, not required to run this repo)
* **Analysis:** SQL (PostgreSQL), used for ad hoc checks like top sellers and correlations
* **Business Intelligence:** Power BI Desktop (DAX, Power Query)

---

## How to Run Locally

1. **Clone the repository:**
   ```bash
   git clone https://github.com/nateyohn/Pool-Analytics-Dashboard.git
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

## Future Improvements
- **Automate ingestion:** Replace manual CSV exports from MemberSplash/Square with a scheduled API pull or scraper to eliminate manual extraction steps.
- **Predictive modeling:** Layer in a forecasting model (e.g., attendance prediction based on weather + day-of-week) to move from descriptive to predictive analytics.
- **Real-time refresh:** Migrate from manual/scheduled Power BI refresh to a streaming or near-real-time pipeline for same-day operational decisions.

## About This Project
This project was built to analyze 4+ seasons of real attendance, sales, and weather data for a regional swim club, with findings and strategy recommendations presented directly to the club's executive board. Underlying data in this public repository has been synthetically regenerated to protect member and business privacy.

Built by Nate Yohn, Information Systems & Analytics student at Shippensburg University.
📧 nate.m.yohn@gmail.com | [LinkedIn](https://www.linkedin.com/in/nate-yohn-54763524a/)

## License
This project is licensed under the MIT License. See the `LICENSE.txt` file for details.