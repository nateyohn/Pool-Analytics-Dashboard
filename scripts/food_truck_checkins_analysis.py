"""
food_truck_checkins_analysis.py

Compares daily pool attendance (check-ins) on days a food truck was present
vs. days it wasn't, controlling for weather, weekday/weekend, and season.
The 4th of July is excluded as a known outlier day and reported separately.

Sections:
    0. 4th of July outlier check (reported separately, EXCLUDED below).
    1. Weather-bucketed comparison (truck vs. no-truck within similar weather).
    2. Regression: isolates the truck's effect on attendance while holding
       weather, weekday/weekend, and season constant. Reports the effect
       per day and as a percent of the average non-truck day.

Reads from cleaned_data/:
    checkins_cleaned.csv, weather_cleaned.csv, date_table_cleaned.csv,
    food_truck_dates.csv  (one column: date)

NOTE: The CSVs in this repo are synthetic samples, so this script will run
but its output is not meaningful and will not match the figures reported in
the README (about +27% check-ins on food truck days), which came from the
club's real data.

Usage (from the repo root):
    python scripts/food_truck_checkins_analysis.py

Dependencies: pandas, statsmodels
"""

from pathlib import Path

import pandas as pd
import statsmodels.formula.api as smf

DATA_DIR = Path(__file__).resolve().parent.parent / 'cleaned_data'

# Minimum days required in a bucket before we trust its average.
MIN_BUCKET_SIZE = 5


def temp_bucket(avg_temp: float) -> str:
    if pd.isna(avg_temp):
        return 'Unknown'
    if avg_temp < 60:
        return 'Cool (<60)'
    elif avg_temp < 75:
        return 'Mild (60-75)'
    elif avg_temp < 85:
        return 'Warm (75-85)'
    else:
        return 'Hot (85+)'


def build_dataset() -> pd.DataFrame:
    """Loads check-ins, food truck dates, weather, and date info; merges to one row per day."""

    print("Loading check-ins (pool attendance)...")
    checkins = pd.read_csv(DATA_DIR / 'checkins_cleaned.csv', usecols=['checkin_date'])
    checkins['checkin_date'] = pd.to_datetime(checkins['checkin_date'])
    daily_checkins = checkins.groupby('checkin_date', as_index=False).size()
    daily_checkins = daily_checkins.rename(columns={'checkin_date': 'date', 'size': 'checkins_count'})

    print("Loading food truck dates...")
    truck = pd.read_csv(DATA_DIR / 'food_truck_dates.csv')
    truck['date'] = pd.to_datetime(truck['date'])
    daily_checkins['food_truck_present'] = daily_checkins['date'].isin(set(truck['date']))

    print("Loading weather...")
    weather = pd.read_csv(
        DATA_DIR / 'weather_cleaned.csv',
        usecols=['date', 'temperature', 'precipitation', 'windspeed', 'humidity', 'cloud_cover'],
    )
    weather['date'] = pd.to_datetime(weather['date'])
    daily_weather = weather.groupby('date', as_index=False).agg(
        avg_temp=('temperature', 'mean'),
        total_precip=('precipitation', 'sum'),
        avg_windspeed=('windspeed', 'mean'),
        avg_humidity=('humidity', 'mean'),
        avg_cloud_cover=('cloud_cover', 'mean'),
    )
    daily_weather['is_rainy'] = daily_weather['total_precip'] > 0
    daily_weather['temp_bucket'] = daily_weather['avg_temp'].apply(temp_bucket)

    print("Loading date table (weekday/weekend, season)...")
    date_table = pd.read_csv(
        DATA_DIR / 'date_table_cleaned.csv',
        usecols=['date', 'day_of_week', 'is_weekend', 'quarter', 'month_name'],
    )
    date_table['date'] = pd.to_datetime(date_table['date'])

    combined = (
        daily_checkins
        .merge(daily_weather, on='date', how='left')
        .merge(date_table, on='date', how='left')
    )

    # Flag the 4th of July specifically (known outlier day).
    combined['is_july_4th'] = (combined['date'].dt.month == 7) & (combined['date'].dt.day == 4)

    return combined


def july_4th_breakdown(df: pd.DataFrame):
    print("\n" + "=" * 60)
    print("0. 4TH OF JULY: REPORTED SEPARATELY, EXCLUDED BELOW")
    print("=" * 60)

    july_4th = df[df['is_july_4th']].sort_values('date')
    if july_4th.empty:
        print("No 4th of July dates found in the data.")
        return

    cols = ['date', 'checkins_count', 'food_truck_present', 'avg_temp', 'is_rainy', 'is_weekend']
    print(july_4th[cols].to_string(index=False))

    rest = df[~df['is_july_4th']]
    print(f"\n4th of July average check-ins: {july_4th['checkins_count'].mean():,.0f} "
          f"(n={len(july_4th)})")
    print(f"All other days average check-ins: {rest['checkins_count'].mean():,.0f} "
          f"(n={len(rest)})")
    print(f"4th of July is {july_4th['checkins_count'].mean() / rest['checkins_count'].mean():.1f}x "
          f"an average day.")
    print(f"\n{len(july_4th)} day(s) excluded from all sections below.")


def bucketed_comparison(df: pd.DataFrame):
    print("\n" + "=" * 60)
    print("1. WEATHER-BUCKETED COMPARISON (4th of July excluded)")
    print("=" * 60)

    bucketed = df.groupby(['temp_bucket', 'is_rainy', 'food_truck_present'])['checkins_count'].agg(
        days='count', avg_daily_checkins='mean'
    ).round(1)
    print(bucketed)

    thin = bucketed[bucketed['days'] < MIN_BUCKET_SIZE]
    if not thin.empty:
        print(f"\nCaution: {len(thin)} bucket(s) have fewer than {MIN_BUCKET_SIZE} days. "
              "Treat those rows as a loose signal, not a solid conclusion.")


def regression_analysis(df: pd.DataFrame):
    print("\n" + "=" * 60)
    print("2. REGRESSION (isolates truck effect on attendance, 4th of July excluded)")
    print("=" * 60)

    required_cols = ['checkins_count', 'food_truck_present', 'avg_temp', 'is_rainy',
                     'avg_windspeed', 'avg_humidity', 'avg_cloud_cover',
                     'is_weekend', 'quarter']
    model_df = df.dropna(subset=required_cols).copy()
    model_df['is_rainy'] = model_df['is_rainy'].astype(int)
    model_df['food_truck_present'] = model_df['food_truck_present'].astype(int)
    model_df['is_weekend'] = model_df['is_weekend'].astype(int)

    if len(model_df) < 20:
        print("Not enough complete rows to run this regression.")
        return

    formula = ('checkins_count ~ food_truck_present + avg_temp + is_rainy + avg_windspeed '
               '+ avg_humidity + avg_cloud_cover + is_weekend + C(quarter)')
    model = smf.ols(formula, data=model_df).fit()
    print(model.summary())

    coef = model.params['food_truck_present']
    p_value = model.pvalues['food_truck_present']
    print(f"\nInterpretation: holding weather, weekday/weekend, and season constant, the food "
          f"truck is associated with a change of {coef:,.1f} check-ins per day (p={p_value:.4f}).")
    print("=> Statistically significant" if p_value < 0.05 else
          "=> Not statistically significant at the 0.05 level; could be noise.")

    # Express the effect as a percent of the average non-truck day.
    baseline = model_df.loc[model_df['food_truck_present'] == 0, 'checkins_count'].mean()
    low, high = model.conf_int().loc['food_truck_present']
    print(f"Effect: {coef / baseline:+.1%} of the average non-truck day "
          f"(95% CI {low / baseline:+.1%} to {high / baseline:+.1%}); "
          f"n = {int(model_df['food_truck_present'].sum())} truck days "
          f"out of {len(model_df)} days with check-ins")


def main():
    full_df = build_dataset()

    july_4th_breakdown(full_df)

    # Everything from here on excludes the 4th of July entirely.
    df = full_df[~full_df['is_july_4th']].copy()

    bucketed_comparison(df)
    regression_analysis(df)


if __name__ == "__main__":
    main()