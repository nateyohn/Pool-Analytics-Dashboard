-- Question: Which weather variable best predicts daily check-ins?
-- Weather is averaged to one row per day, then joined to days with check-ins.
WITH daily_weather AS (
    SELECT date,
           AVG(temperature)   AS temperature,
           AVG(precipitation) AS precipitation,
           AVG(windspeed)     AS windspeed,
           AVG(humidity)      AS humidity,
           AVG(cloud_cover)   AS cloud_cover,
           AVG(feels_like)    AS feels_like
    FROM weather
    GROUP BY date
),
daily_checkins AS (
    SELECT checkin_date AS date, COUNT(*) AS daily_checkins
    FROM checkins
    GROUP BY checkin_date
)
SELECT CORR(w.temperature,   c.daily_checkins) AS temp_vs_checkins,
       CORR(w.precipitation, c.daily_checkins) AS precip_vs_checkins,
       CORR(w.windspeed,     c.daily_checkins) AS wind_vs_checkins,
       CORR(w.humidity,      c.daily_checkins) AS humidity_vs_checkins,
       CORR(w.cloud_cover,   c.daily_checkins) AS cloud_vs_checkins,
       CORR(w.feels_like,    c.daily_checkins) AS feels_like_vs_checkins
FROM daily_weather w
JOIN daily_checkins c ON w.date = c.date;