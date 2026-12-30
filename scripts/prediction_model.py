"""
Pool forecaster (v6 - Dual Model Edition).

Predicts both full-day check-ins and total daily net sales.
Outputs expected ranges, guard tiers, and total revenue to Supabase.
"""
import os
import sys

import joblib
import numpy as np
import pandas as pd
import requests
from dotenv import load_dotenv
from lightgbm import LGBMRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from supabase import create_client

BASE = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(BASE, "checkin_sales_model_v6.pkl")

load_dotenv(os.path.join(BASE, ".env"))

# Load location from environment variables to avoid hardcoding facility coordinates
LAT = float(os.getenv("POOL_LAT", "40.00"))
LON = float(os.getenv("POOL_LON", "-77.50"))

RETRAIN = False
FORCE = False  # Set True locally if running off-season tests

TIER_CUTS = [180, 420, 650, 850]
TIER_GUARDS = [4, 6, 7, 8, 10]
MIN_VALID_SALES = 25.0

# Dates excluded from training/CV due to smoke events, partial closures, or logging outages
EXCLUDED_DATES = {
    "2026-06-22", "2023-07-12", "2024-08-17", "2026-07-09",
    "2023-06-07", "2023-06-08", "2023-06-09",
}

sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])

FEATURES = [
    "doy_sin", "doy_cos", "dow", "is_weekend",
    "school_out", "days_into_summer", "summer_ramp", "season_tail",
    "holiday_near", "holiday_x_heat",
    "has_food_truck", "has_swim_meet", "has_party", "event_count",
    "max_feels_like", "peak_feels_like", "heat_surge",
    "avg_cloud_cover", "sun_heat",
    "total_operating_precip", "peak_precip", "rain_washout_risk", "max_windspeed",
    "peak_dew_point",
    "feels_like_lag1", "precip_lag1", "feels_like_3day_avg",
    "consecutive_hot_days", "temp_momentum",
]


def tier(n):
    return np.searchsorted(TIER_CUTS, np.asarray(n), side="right")


def is_july_fourth(series_or_dt):
    dt = pd.to_datetime(series_or_dt)
    return (dt.dt.month == 7) & (dt.dt.day == 4)


def calculate_dew_point(temp_f, humidity):
    temp_c = (temp_f - 32) * 5 / 9
    rh = np.clip(humidity, 1, 100)
    a, b = 17.27, 237.7
    alpha = ((a * temp_c) / (b + temp_c)) + np.log(rh / 100.0)
    dp_c = (b * alpha) / (a - alpha)
    return (dp_c * 9 / 5) + 32


def _to_numeric_array(df, cols):
    cols = list(cols)
    out = pd.DataFrame(index=df.index)
    for col in cols:
        s = df[col] if col in df.columns else pd.Series(0.0, index=df.index)
        out[col] = pd.to_numeric(s, errors="coerce").fillna(0.0).astype(np.float64)
    return out.to_numpy(dtype=np.float64)


def load_history():
    rows = sb.table("v_daily_training_features").select("*").limit(2000).execute().data
    df = pd.DataFrame(rows)
    df["is_weekend"] = pd.to_numeric(df["is_weekend"], errors="coerce").fillna(0).astype(int)
    for col in ["has_food_truck", "has_swim_meet", "has_party"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int) if col in df.columns else 0
    df["event_count"] = pd.to_numeric(df["event_count"], errors="coerce").fillna(0).astype(int) if "event_count" in df.columns else 0
    return df


def find_seasons(hist):
    hist = hist.assign(date_dt=pd.to_datetime(hist["date"]))
    wk = hist[hist["is_weekend"] == 0]
    seasons = {}
    for yr, g in wk.groupby(wk["date_dt"].dt.year):
        g = g.sort_values("date_dt").reset_index(drop=True)
        full = (g["open_hour"] < 15).astype(int)
        ahead = full[::-1].rolling(3, min_periods=3).min()[::-1]
        behind = full.rolling(3, min_periods=3).min()
        starts, ends = g.loc[ahead == 1, "date_dt"], g.loc[behind == 1, "date_dt"]
        if not starts.empty:
            last_full = ends.iloc[-1]
            returned = ((g["date_dt"] > last_full) & (full == 0)).any()
            seasons[yr] = (starts.iloc[0], last_full + pd.Timedelta(days=1) if returned else None)
    return seasons


def season_bounds(year, seasons):
    done = [(o.dayofyear, i.dayofyear) for o, i in seasons.values() if i is not None]
    jan1 = pd.Timestamp(year, 1, 1)
    out, back = seasons.get(year, (None, None))
    if out is None:
        out = jan1 + pd.Timedelta(days=int(np.median([d[0] for d in done])) - 1)
    if back is None:
        back = jan1 + pd.Timedelta(days=int(np.median([d[1] for d in done])) - 1)
    return out, back


def holiday_near(d):
    y = d.year
    m = pd.Timestamp(y, 5, 31)
    memorial = m - pd.Timedelta(days=m.weekday())
    s = pd.Timestamp(y, 9, 1)
    labor = s + pd.Timedelta(days=(7 - s.weekday()) % 7)
    days = [abs((d - h).days) for h in (pd.Timestamp(y, 7, 4), pd.Timestamp(y, 6, 19), memorial, labor)]
    return float(np.exp(-min(days) / 1.5))


def add_calendar(df, seasons):
    df = df.copy()
    df["date_dt"] = pd.to_datetime(df["date"])
    yrs = df["date_dt"].dt.year
    bounds = {y: season_bounds(y, seasons) for y in yrs.unique()}
    out = pd.to_datetime(yrs.map(lambda y: bounds[y][0]))
    back = pd.to_datetime(yrs.map(lambda y: bounds[y][1]))

    doy = df["date_dt"].dt.dayofyear
    df["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
    df["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
    df["dow"] = df["date_dt"].dt.dayofweek
    df["is_weekend"] = (df["dow"] >= 5).astype(int)
    df["holiday_near"] = df["date_dt"].apply(holiday_near)
    df["off_day"] = ((df["is_weekend"] == 1) | (df["holiday_near"] > 0.99)).astype(int)
    df["school_out"] = ((df["date_dt"] >= out) & (df["date_dt"] < back)).astype(int)

    days_in = (df["date_dt"] - out).dt.days
    df["days_into_summer"] = days_in.clip(-14, 90)
    df["summer_ramp"] = np.where(days_in >= 0, 1.0 - np.exp(-np.maximum(0, days_in) / 10.0), 0.0)

    days_to_in = (back - df["date_dt"]).dt.days
    df["days_to_school_in"] = days_to_in.clip(-14, 60)
    df["season_tail"] = np.where(days_to_in <= 20, np.exp(-np.maximum(0, 20 - days_to_in) / 7.0), 1.0)
    return df


def add_weather_features(df):
    df = df.sort_values("date_dt").reset_index(drop=True)
    if "peak_feels_like" not in df.columns:
        df["peak_feels_like"] = df["max_feels_like"]
    if "peak_precip" not in df.columns:
        df["peak_precip"] = df["total_operating_precip"]
    if "peak_humidity" not in df.columns:
        df["peak_humidity"] = 55.0

    df["peak_dew_point"] = calculate_dew_point(df["peak_feels_like"], df["peak_humidity"])
    df["heat_surge"] = np.maximum(0.0, df["max_feels_like"] - 80.0)
    df["holiday_x_heat"] = df["holiday_near"] * df["heat_surge"]
    df["sun_heat"] = df["max_feels_like"] * (100.0 - df["avg_cloud_cover"]) / 100.0
    df["rain_washout_risk"] = (
        (df["peak_precip"] >= 0.04)
        | ((df["avg_cloud_cover"] > 70) & (df["total_operating_precip"] > 0.03))
    ).astype(int)

    g = df.groupby(df["date_dt"].dt.year)
    df["feels_like_lag1"] = g["max_feels_like"].shift(1).fillna(df["max_feels_like"])
    df["precip_lag1"] = g["total_operating_precip"].shift(1).fillna(0.0)
    df["feels_like_3day_avg"] = g["max_feels_like"].transform(lambda s: s.rolling(3, min_periods=1).mean())
    df["temp_momentum"] = df["max_feels_like"] - df["feels_like_3day_avg"]

    hot_flag = (df["max_feels_like"] >= 85).astype(int)
    df["consecutive_hot_days"] = hot_flag.groupby((hot_flag != hot_flag.shift(1)).cumsum()).cumsum() * hot_flag
    return df


def filter_clean_operating_days(df):
    j4_mask = is_july_fourth(df["date"])
    manual_mask = df["date"].astype(str).isin(EXCLUDED_DATES)
    too_small = df["actual_checkins"] < 50
    short_hours = df["observed_span_hours"] < 5.0 if "observed_span_hours" in df.columns else False
    return df[~(j4_mask | manual_mask | too_small | short_hours)].copy()


class CheckinBlendModel:
    def __init__(self, lgbm_weight=0.65, ridge_alpha=25.0, j4_fallback=950):
        self.lgbm_weight = lgbm_weight
        self.ridge_alpha = ridge_alpha
        self.j4_fallback = j4_fallback
        self.lgbm = LGBMRegressor(
            objective="quantile",
            alpha=0.60,
            num_leaves=15,
            max_depth=4,
            min_child_samples=8,
            learning_rate=0.035,
            n_estimators=220,
            subsample=0.85,
            subsample_freq=1,
            colsample_bytree=0.85,
            random_state=42,
            verbose=-1,
        )
        self.ridge = make_pipeline(StandardScaler(), Ridge(alpha=ridge_alpha))
        self.j4_pred = j4_fallback

    def fit(self, df, feats):
        X = _to_numeric_array(df, feats)
        y = pd.to_numeric(df["actual_checkins"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
        self.lgbm.fit(X, y)
        self.ridge.fit(X, y)
        return self

    def set_j4_baseline(self, hist_df):
        j4_rows = hist_df[is_july_fourth(hist_df["date"]) & (hist_df["actual_checkins"] >= 50)]
        if not j4_rows.empty:
            self.j4_pred = int(round(float(j4_rows["actual_checkins"].median())))

    def predict(self, df, feats):
        X = _to_numeric_array(df, feats)
        p_lgbm = self.lgbm.predict(X)
        p_ridge = self.ridge.predict(X)
        blended = self.lgbm_weight * p_lgbm + (1.0 - self.lgbm_weight) * p_ridge
        preds = np.clip(np.round(blended), 0, None)

        if "date" in df.columns:
            j4_mask = is_july_fourth(df["date"]).to_numpy(dtype=bool)
            preds = np.where(j4_mask, self.j4_pred, preds)
        return preds


class StratifiedRateSalesModel:
    """Predicts daily concession net sales from predicted check-ins using stratified spend rates."""

    def __init__(self, fallback_rate=1.15):
        self.fallback_rate = float(fallback_rate)
        self.global_rate = float(fallback_rate)
        self.weekend_rates = {}
        self.cell_rates = {}

    def fit(self, df):
        valid = df.copy()
        valid["actual_checkins"] = pd.to_numeric(valid["actual_checkins"], errors="coerce").fillna(0.0)
        valid["actual_net_sales"] = pd.to_numeric(valid["actual_net_sales"], errors="coerce").fillna(0.0)
        valid = valid[(valid["actual_checkins"] >= 50) & (valid["actual_net_sales"] >= MIN_VALID_SALES)].copy()
        if valid.empty:
            return self

        valid["_rate"] = valid["actual_net_sales"] / valid["actual_checkins"].clip(lower=1.0)
        self.global_rate = float(valid["_rate"].median())

        if "is_weekend" in valid.columns:
            valid["_wk"] = pd.to_numeric(valid["is_weekend"], errors="coerce").fillna(0).astype(int)
            self.weekend_rates = valid.groupby("_wk")["_rate"].median().to_dict()

            if "has_food_truck" in valid.columns:
                valid["_ft"] = pd.to_numeric(valid["has_food_truck"], errors="coerce").fillna(0).astype(int)
                self.cell_rates = valid.groupby(["_wk", "_ft"])["_rate"].median().to_dict()

        return self

    def predict_from_checkins(self, df, pred_checkins):
        ci = np.clip(np.asarray(pred_checkins, dtype=float), 0.0, None)
        wk = (
            pd.to_numeric(df["is_weekend"], errors="coerce").fillna(0).astype(int).to_numpy()
            if "is_weekend" in df.columns
            else np.zeros(len(df), dtype=int)
        )
        ft = (
            pd.to_numeric(df["has_food_truck"], errors="coerce").fillna(0).astype(int).to_numpy()
            if "has_food_truck" in df.columns
            else np.zeros(len(df), dtype=int)
        )

        applied_rates = np.empty(len(df), dtype=float)
        for i in range(len(df)):
            key = (int(wk[i]), int(ft[i]))
            if key in self.cell_rates:
                applied_rates[i] = self.cell_rates[key]
            elif int(wk[i]) in self.weekend_rates:
                applied_rates[i] = self.weekend_rates[int(wk[i])]
            else:
                applied_rates[i] = self.global_rate

        return np.clip(np.round(ci * applied_rates, 2), 0.0, None)


def train():
    hist = load_history()
    seasons = find_seasons(hist)
    full_df = add_weather_features(add_calendar(hist, seasons))
    clean_train = filter_clean_operating_days(full_df)

    checkin_m = CheckinBlendModel().fit(clean_train, FEATURES)
    checkin_m.set_j4_baseline(hist)
    sales_m = StratifiedRateSalesModel().fit(clean_train)

    years = sorted(clean_train["date_dt"].dt.year.unique())
    oof_rows = []
    for y in years:
        tr = clean_train[clean_train["date_dt"].dt.year != y]
        te = clean_train[clean_train["date_dt"].dt.year == y].copy()
        if tr.empty or te.empty:
            continue

        m_ci = CheckinBlendModel().fit(tr, FEATURES)
        m_ci.set_j4_baseline(hist[pd.to_datetime(hist["date"]).dt.year != y])
        p_ci = m_ci.predict(te, FEATURES)

        m_sl = StratifiedRateSalesModel().fit(tr)
        p_sl = m_sl.predict_from_checkins(te, p_ci)

        oof_rows.append(pd.DataFrame({
            "actual_checkins": te["actual_checkins"].to_numpy(),
            "pred_checkins": p_ci,
            "actual_net_sales": pd.to_numeric(te["actual_net_sales"], errors="coerce").fillna(0.0).to_numpy(),
            "pred_sales": p_sl,
        }))

    oof = pd.concat(oof_rows, ignore_index=True)
    checkin_ratio = oof["actual_checkins"] / np.maximum(oof["pred_checkins"], 10)
    lo_mult, hi_mult = float(checkin_ratio.quantile(0.15)), float(checkin_ratio.quantile(0.85))

    valid_sales_oof = oof[oof["actual_net_sales"] >= MIN_VALID_SALES]
    if not valid_sales_oof.empty:
        sales_ratio = valid_sales_oof["actual_net_sales"] / np.maximum(valid_sales_oof["pred_sales"], 50)
        sales_lo_mult, sales_hi_mult = float(sales_ratio.quantile(0.15)), float(sales_ratio.quantile(0.85))
    else:
        sales_lo_mult, sales_hi_mult = 0.65, 1.45

    artifact = {
        "model": checkin_m,
        "sales_model": sales_m,
        "lo": lo_mult,
        "hi": hi_mult,
        "sales_lo": sales_lo_mult,
        "sales_hi": sales_hi_mult,
    }
    joblib.dump(artifact, MODEL_PATH)
    print(
        f"Saved dual models to {MODEL_PATH} "
        f"(OOF check-in mult: {lo_mult:.2f}-{hi_mult:.2f}, "
        f"OOF sales mult: {sales_lo_mult:.2f}-{sales_hi_mult:.2f})"
    )
    return artifact


def wmo(code):
    if code in (0, 1):
        return "Sunny / Clear"
    if code == 2:
        return "Partly Cloudy"
    if code == 3:
        return "Overcast"
    if code in (45, 48):
        return "Fog"
    if code in (51, 53, 55, 56, 57):
        return "Drizzle"
    if code in (61, 63, 65, 66, 67, 80, 81, 82):
        return "Rain / Showers"
    if code in (95, 96, 99):
        return "Thunderstorms"
    return "Cloudy"


def get_staffing_note(pred, guards, is_j4):
    if is_j4:
        return "Holiday Max Staffing (All Chairs + Supervisors)"
    if 380 <= pred <= 460 or 620 <= pred <= 680:
        return f"Schedule {guards} + 1 Standby"
    if guards == 4:
        return "Single Chairs (1 Baby, 1 Upper, 1 Lower + 1 Break)"
    if guards == 6:
        return "Full 5 Chairs (1 Baby, 2 Upper, 2 Lower + 1 Break)"
    return "Peak Rotation (5 Chairs + Extra Relief / Floater)"


def update_backtest_history():
    if not (5 <= pd.Timestamp.today().month <= 9) and not FORCE:
        return

    yesterday = (pd.Timestamp.today() - pd.Timedelta(days=1)).strftime("%Y-%m-%d")

    f_res = sb.table("forecast_next_7_days").select("*").eq("date", yesterday).execute().data
    if not f_res:
        return

    pred_checkins = f_res[0].get("predicted_checkins", 0)
    pred_sales = f_res[0].get("predicted_net_sales") or 0.0

    c_res = sb.table("checkins").select("checkin_id").eq("checkin_date", yesterday).execute().data
    actual_checkins = len(c_res)

    s_res = sb.table("snack_shack_sales").select("net_sales").eq("date", yesterday).execute().data
    actual_sales = sum([(r.get("net_sales") or 0.0) for r in s_res]) if s_res else 0.0

    if actual_checkins == 0:
        return

    checkin_error = actual_checkins - pred_checkins
    sales_error = round(actual_sales - pred_sales, 2)

    sb.table("model_backtest_history").upsert({
        "date": yesterday,
        "actual_checkins": actual_checkins,
        "predicted_checkins": pred_checkins,
        "actual_net_sales": actual_sales,
        "predicted_net_sales": pred_sales,
        "checkins_error": checkin_error,
        "sales_error": sales_error,
    }, on_conflict="date").execute()
    print(f"Logged backtest history for {yesterday}")


def forecast(artifact):
    if not 5 <= pd.Timestamp.today().month <= 9 and not FORCE:
        print("\nOff-season - skipping forecast (set FORCE = True).")
        return

    hist = load_history()
    seasons = find_seasons(hist)
    hist = add_calendar(hist, seasons)
    open_by = hist.groupby(["off_day", "school_out"])["open_hour"].median()
    close_by = hist.groupby("is_weekend")["window_close_hour"].median()

    r = requests.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": LAT,
        "longitude": LON,
        "hourly": "temperature_2m,apparent_temperature,precipitation,relative_humidity_2m,cloud_cover,wind_speed_10m,weather_code",
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "America/New_York",
        "past_days": 3,
        "forecast_days": 7,
    }, timeout=30)
    h = r.json()["hourly"]
    hr = pd.DataFrame({
        "time": pd.to_datetime(h["time"]),
        "temp": h["temperature_2m"],
        "feels": h["apparent_temperature"],
        "precip": h["precipitation"],
        "humidity": h["relative_humidity_2m"],
        "cloud": h["cloud_cover"],
        "wind": h["wind_speed_10m"],
        "code": h["weather_code"],
    })
    hr["date"] = hr["time"].dt.date.astype(str)
    hr["hour"] = hr["time"].dt.hour

    dates_list = sorted(hr["date"].unique())
    days = add_calendar(pd.DataFrame({"date": dates_list}), seasons)
    days["open_hour"] = [open_by.get((o, s), hist["open_hour"].median()) for o, s in zip(days["off_day"], days["school_out"])]
    days["close_hour"] = days["is_weekend"].map(close_by)

    events_res = sb.table("events").select("date, category, description, is_food_truck").in_("date", dates_list).execute().data
    events_df = pd.DataFrame(events_res)
    if not events_df.empty:
        ev_agg = events_df.groupby("date").agg(
            event_count=("category", "count"),
            has_food_truck=("is_food_truck", "any"),
            has_swim_meet=("description", lambda s: s.astype(str).str.lower().str.contains("meet").any()),
            has_party=("description", lambda s: s.astype(str).str.lower().str.contains("party").any()),
        ).reset_index()
        for col in ["has_food_truck", "has_swim_meet", "has_party"]:
            ev_agg[col] = pd.to_numeric(ev_agg[col], errors="coerce").fillna(0).astype(int)
        days = days.merge(ev_agg, on="date", how="left").fillna({
            "event_count": 0, "has_food_truck": 0, "has_swim_meet": 0, "has_party": 0
        })
    else:
        for col in ["event_count", "has_food_truck", "has_swim_meet", "has_party"]:
            days[col] = 0

    m = hr.merge(days[["date", "open_hour", "close_hour"]], on="date")
    m_open = m[(m["hour"] >= m["open_hour"]) & (m["hour"] <= m["close_hour"])]
    agg_open = m_open.groupby("date").agg(
        max_feels_like=("feels", "max"),
        avg_cloud_cover=("cloud", "mean"),
        total_operating_precip=("precip", "sum"),
        max_windspeed=("wind", "max"),
        high_temp=("temp", "max"),
        code=("code", lambda s: s.mode().iloc[0]),
    ).reset_index()

    m_peak = m[(m["hour"] >= 12) & (m["hour"] <= 17)]
    agg_peak = m_peak.groupby("date").agg(
        peak_feels_like=("feels", "max"),
        peak_precip=("precip", "sum"),
        peak_humidity=("humidity", "mean"),
    ).reset_index()

    weather_agg = agg_open.merge(agg_peak, on="date", how="left")
    weather_agg["weather_description"] = weather_agg["code"].apply(wmo)

    f = add_weather_features(days.merge(weather_agg, on="date"))
    f = f[f["date_dt"] >= pd.Timestamp.today().normalize()].copy()

    f["pred"] = artifact["model"].predict(f, FEATURES)
    f["predicted_net_sales"] = artifact["sales_model"].predict_from_checkins(f, f["pred"])

    f["lo"] = np.round(f["pred"] * artifact["lo"]).astype(int)
    f["hi"] = np.round(f["pred"] * artifact["hi"]).astype(int)
    f["guards"] = np.array(TIER_GUARDS)[tier(f["pred"])]

    f["sales_lo"] = np.round(f["predicted_net_sales"] * artifact["sales_lo"], 2)
    f["sales_hi"] = np.round(f["predicted_net_sales"] * artifact["sales_hi"], 2)

    j4_mask = is_july_fourth(f["date_dt"])
    f.loc[j4_mask, "guards"] = 10
    f["staffing_note"] = [get_staffing_note(p, g, j4) for p, g, j4 in zip(f["pred"], f["guards"], j4_mask)]

    sb.table("forecast_next_7_days").delete().neq("date", "1900-01-01").execute()
    sb.table("forecast_next_7_days").upsert([{
        "date": r["date"],
        "high_temp": round(float(r["high_temp"]), 1),
        "weather_description": r["weather_description"],
        "predicted_checkins": int(r["pred"]),
        "predicted_net_sales": round(float(r["predicted_net_sales"]), 2),
        "low_range": int(r["lo"]),
        "high_range": int(r["hi"]),
        "sales_low_range": float(r["sales_lo"]),
        "sales_high_range": float(r["sales_hi"]),
        "recommended_guards": int(r["guards"]),
        "staffing_note": r["staffing_note"],
    } for _, r in f.iterrows()], on_conflict="date").execute()
    print("\nSaved 7-day dual forecast to Supabase.")


def backfill_history():
    print("Backfilling historical predictions (with ranges)...")
    artifact = joblib.load(MODEL_PATH)
    hist = load_history()
    seasons = find_seasons(hist)
    df = add_weather_features(add_calendar(hist, seasons))

    past_df = df[(df["date_dt"] < pd.Timestamp.today().normalize()) & (df["actual_checkins"] > 0)].copy()

    past_df["predicted_checkins"] = artifact["model"].predict(past_df, FEATURES)
    past_df["checkins_low_range"] = np.round(past_df["predicted_checkins"] * artifact["lo"]).astype(int)
    past_df["checkins_high_range"] = np.round(past_df["predicted_checkins"] * artifact["hi"]).astype(int)

    past_df["predicted_net_sales"] = artifact["sales_model"].predict_from_checkins(past_df, past_df["predicted_checkins"])
    past_df["sales_low_range"] = np.round(past_df["predicted_net_sales"] * artifact.get("sales_lo", 0.65), 2)
    past_df["sales_high_range"] = np.round(past_df["predicted_net_sales"] * artifact.get("sales_hi", 1.45), 2)

    past_df["checkins_error"] = past_df["actual_checkins"] - past_df["predicted_checkins"]
    past_df["sales_error"] = np.round(past_df["actual_net_sales"] - past_df["predicted_net_sales"], 2)

    records = []
    for _, r in past_df.iterrows():
        records.append({
            "date": r["date"],
            "actual_checkins": int(r["actual_checkins"]),
            "predicted_checkins": int(r["predicted_checkins"]),
            "checkins_low_range": int(r["checkins_low_range"]),
            "checkins_high_range": int(r["checkins_high_range"]),
            "actual_net_sales": float(r["actual_net_sales"]),
            "predicted_net_sales": float(r["predicted_net_sales"]),
            "sales_low_range": float(r["sales_low_range"]),
            "sales_high_range": float(r["sales_high_range"]),
            "checkins_error": int(r["checkins_error"]),
            "sales_error": float(r["sales_error"]),
        })

    sb.table("model_backtest_history").delete().neq("date", "1900-01-01").execute()
    for i in range(0, len(records), 500):
        sb.table("model_backtest_history").upsert(records[i:i + 500], on_conflict="date").execute()

    print(f"Successfully backfilled {len(records)} days of historical accuracy with ranges!")


def _cv_metrics(actual, pred, floor=1.0):
    actual = pd.Series(np.asarray(actual, dtype=float))
    pred = pd.Series(np.asarray(pred, dtype=float))
    err = actual - pred
    pct = err.abs() / actual.clip(lower=floor)
    ss_tot = ((actual - actual.mean()) ** 2).sum()
    return {
        "n": len(actual),
        "MAE": err.abs().mean(),
        "MAPE %": pct.mean() * 100,
        "bias (pred-actual)": (pred - actual).mean(),
        "within 20 %": (pct <= 0.20).mean() * 100,
        "R2": 1 - (err ** 2).sum() / ss_tot if ss_tot > 0 else np.nan,
    }


def _cv_predictions(hist, seasons, honest=True):
    hist = hist.copy()
    hist_year = pd.to_datetime(hist["date"]).dt.year
    full = add_weather_features(add_calendar(hist, seasons))
    full_year = full["date_dt"].dt.year

    parts = []
    for y in sorted(full_year.unique()):
        train_df = filter_clean_operating_days(full[full_year != y])
        if honest:
            seasons_other = {k: v for k, v in seasons.items() if k != y}
            test_full = add_weather_features(add_calendar(hist[hist_year == y], seasons_other))
        else:
            test_full = full[full_year == y]
        test_df = filter_clean_operating_days(test_full).copy()
        if train_df.empty or test_df.empty:
            continue

        m_ci = CheckinBlendModel().fit(train_df, FEATURES)
        m_ci.set_j4_baseline(hist[hist_year != y])
        test_df["pred"] = m_ci.predict(test_df, FEATURES)

        grp = train_df.groupby(["off_day", "school_out"])["actual_checkins"].mean().rename("baseline").reset_index()
        test_df = test_df.merge(grp, on=["off_day", "school_out"], how="left")
        test_df["baseline"] = test_df["baseline"].fillna(train_df["actual_checkins"].mean())

        m_sl = StratifiedRateSalesModel().fit(train_df)
        test_df["sales_pred"] = m_sl.predict_from_checkins(test_df, test_df["pred"])
        test_df["sales_pred_actual_ci"] = m_sl.predict_from_checkins(test_df, test_df["actual_checkins"])

        test_df["test_year"] = y
        parts.append(test_df)
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def _show(title, rows):
    print(f"\n{title}")
    print(pd.DataFrame(rows).T.round(2).to_string())


def season_cv():
    hist = load_history()
    seasons = find_seasons(hist)
    full_all = add_weather_features(add_calendar(hist, seasons))
    clean_all = filter_clean_operating_days(full_all)
    print(f"Open days in history: {len(full_all)}   scored (clean) days: {len(clean_all)}   "
          f"excluded: {len(full_all) - len(clean_all)}")

    honest = _cv_predictions(hist, seasons, honest=True)
    if honest.empty:
        print("Not enough seasons for cross-validation.")
        return

    _show("CHECK-INS (BLENDED LGBM + RIDGE), LEAVE-ONE-SEASON-OUT", {
        "model (honest)": _cv_metrics(honest["actual_checkins"], honest["pred"]),
        "baseline (avg by off_day + school_out)": _cv_metrics(honest["actual_checkins"], honest["baseline"]),
    })

    ta, tp = tier(honest["actual_checkins"]), tier(honest["pred"])
    tb = tier(honest["baseline"])
    print("\nSTAFFING TIERS (honest)")
    print(f"  right tier:        model {np.mean(ta == tp) * 100:5.1f}%   baseline {np.mean(ta == tb) * 100:5.1f}%")
    print(f"  within one tier:   model {np.mean(np.abs(ta - tp) <= 1) * 100:5.1f}%   baseline {np.mean(abs(ta - tb) <= 1) * 100:5.1f}%")
    print(f"  under-staffed:     model {np.mean(tp < ta) * 100:5.1f}%")
    print(f"  over-staffed:      model {np.mean(tp > ta) * 100:5.1f}%")

    valid_sales = honest[pd.to_numeric(honest["actual_net_sales"], errors="coerce").fillna(0.0) >= MIN_VALID_SALES]
    if not valid_sales.empty:
        _show("SALES (STRATIFIED RATE MODEL, DAYS >= $25 POS), LEAVE-ONE-SEASON-OUT", {
            "end to end (from PREDICTED check-ins)": _cv_metrics(valid_sales["actual_net_sales"], valid_sales["sales_pred"], floor=50),
            "from ACTUAL check-ins (upper bound)": _cv_metrics(valid_sales["actual_net_sales"], valid_sales["sales_pred_actual_ci"], floor=50),
        })


if __name__ == "__main__":
    if "--cv" in sys.argv:
        season_cv()
        sys.exit()

    retrain = RETRAIN or "--train" in sys.argv or not os.path.exists(MODEL_PATH)
    artifact = None if retrain else joblib.load(MODEL_PATH)
    if (
        artifact is None
        or not isinstance(artifact.get("model"), CheckinBlendModel)
        or not isinstance(artifact.get("sales_model"), StratifiedRateSalesModel)
    ):
        artifact = train()
    update_backtest_history()
    forecast(artifact)