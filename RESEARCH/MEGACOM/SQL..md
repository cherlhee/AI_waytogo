





## 정지 상태 데이터만 조회하는 SQL

```
SELECT
    device_id,
    input_time,
    oil_temp_current,
    oil_temp_predicted,
    prediction_horizon_min,
    prediction_model,
    prediction_result
FROM ai_oiltemp
WHERE device_id = 'R00048'
  AND prediction_model = 'CF'
  AND prediction_result LIKE '정지%'
ORDER BY input_time DESC
LIMIT 100;
```




## 2. 마지막 정상 운전 시각 확인

```
SELECT
    input_time,
    io007,
    io008,
    io009,
    io029
FROM ai_data
WHERE deviceId = 'R00048'
  AND io007 > 0
  AND io008 > 0
  AND io009 > 0
  AND io029 >= 25
ORDER BY input_time DESC
LIMIT 1;
```


## R00048 정지 상태의 알람 발생 여부 확인 SQL

`ai_alarm` 테이블에서 정지 알람이 실제로 기록되었는지 확인합니다.

```
SELECT
    deviceId,
    alarm_dt,
    std_item,
    grade,
    alarm_cont,
    remark,
    alarm_send_yn
FROM ai_alarm
WHERE deviceId = 'R00048'
  AND alarm_cont LIKE '%정지%'
ORDER BY alarm_dt DESC
LIMIT 100;
```

## 2. 오늘 발생한 정지 알람 횟수 확인

```
SELECT
    deviceId,
    COUNT(*) AS stop_alarm_count,
    MIN(alarm_dt) AS first_alarm_time,
    MAX(alarm_dt) AS last_alarm_time
FROM ai_alarm
WHERE deviceId = 'R00048'
  AND alarm_cont LIKE '%정지%'
  AND alarm_dt >= CURDATE()
GROUP BY deviceId;
```

## 3. 현재 정지 상태와 마지막 정지 알람 동시 확인

```
SELECT
    d.deviceId,
    d.input_time,
    d.io007 AS current_R,
    d.io008 AS current_S,
    d.io009 AS current_T,
    d.io029 AS frequency,

    CASE
        WHEN d.io007 = 0
          OR d.io008 = 0
          OR d.io009 = 0
          OR d.io029 < 25
        THEN '정지'
        WHEN d.io007 > 0
         AND d.io008 > 0
         AND d.io009 > 0
         AND d.io029 >= 25
        THEN '운전'
        ELSE '판정불가'
    END AS operation_status,

    (
        SELECT MAX(a.alarm_dt)
        FROM ai_alarm a
        WHERE a.deviceId = d.deviceId
          AND a.comcode = d.comcode
          AND a.alarm_cont LIKE '%정지%'
    ) AS last_stop_alarm_time

FROM ai_data d
WHERE d.deviceId = 'R00048'
ORDER BY d.input_time DESC
LIMIT 1;
```

### 정상적인 프로그램 동작 기준

|설비 상태|ai_analysis|ai_alarm 신규 기록|
|---|---|---|
|최초 정지|전체 알람값 7|1건 발생|
|정지 유지|전체 알람값 7|발생 안 함|
|60분 경과 후 정지 유지|전체 알람값 7|발생 안 함|
|재가동|기존 분석 수행|기존 경고 판정|
|재가동 후 다시 정지|전체 알람값 7|1건 발생|

**정지 상태가 계속 유지된다면 정지 알람은 최초 1건만 기록되어야 합니다.**

3번 SQL은 현재 상태와 마지막 정지 알람 시각을 확인하는 용도입니다. 해당 알람이 현재 정지 구간에서 발생했는지는 재가동 이력과 추가로 비교해야 합니다. 실제 DB 조회는 수행하지 않았습니다.


SELECT
    COUNT(*) AS total_count,

    SUM(CASE
        WHEN io007 = 0 OR io008 = 0 OR io009 = 0
          OR io029 < 25
        THEN 1 ELSE 0
    END) AS stop_count,

    SUM(CASE
        WHEN io007 > 0 AND io008 > 0 AND io009 > 0
         AND io029 >= 25
        THEN 1 ELSE 0
    END) AS running_count

FROM ai_data

WHERE deviceId = 'R00048'
  AND input_time >= NOW() - INTERVAL 24 HOUR;



`ai_data` 테이블에서 **R00048 호기의 2026년 11월 27일, 28일 전체 데이터**를 조회하는 SQL입니다.

```
SELECT *
FROM ai_data
WHERE deviceId = 'R00048'
  AND input_time >= '2026-11-27 00:00:00'
  AND input_time <  '2026-11-29 00:00:00'
ORDER BY input_time ASC;
```



`ai_data` 테이블에서 **R00048 장비의 데이터만 조회**하는 SQL입니다.

```
SELECT *
FROM ai_data
WHERE deviceId = 'R00048'
ORDER BY input_time DESC;
```




`ai_data` 테이블에서 **R00048 장비의 전류값이 언제부터 지속적으로 0이 되었는지** 확인하는 SQL입니다.

### 1. 마지막 정상 전류 측정시간 확인

```
SELECT
    deviceId,
    MAX(input_time) AS last_normal_time
FROM ai_data
WHERE deviceId = 'R00048'
  AND io007 > 0
  AND io008 > 0
  AND io009 > 0
GROUP BY deviceId;
```


## 1. 전류값 0 여부 확인

NULL이 아니더라도 전류값이 0이면 CF 전처리 과정에서 제외될 수 있습니다.

```
SELECT
    deviceId,
    COUNT(*) AS total_count,
    SUM(io007 = 0) AS zero_current1,
    SUM(io008 = 0) AS zero_current2,
    SUM(io009 = 0) AS zero_current3,
    SUM(
        io007 = 0 OR
        io008 = 0 OR
        io009 = 0
    ) AS zero_current_any,
    SUM(
        io007 > 0 AND
        io008 > 0 AND
        io009 > 0
    ) AS valid_current_count
FROM ai_data
WHERE deviceId = 'R00048'
  AND input_time > '2026-11-26 08:34:51'
GROUP BY deviceId;
```



## 1. R00048 센서 데이터 결측값 확인

다음 SQL을 실행하십시오.

```
SELECT
    deviceId,
    COUNT(*) AS total_count,

    SUM(io003 IS NULL) AS null_oiltemp,
    SUM(io028 IS NULL) AS null_load,
    SUM(io010 IS NULL) AS null_power,
    SUM(io044 IS NULL) AS null_pressure,
    SUM(io045 IS NULL) AS null_flowtemp,
    SUM(io046 IS NULL) AS null_flow,
    SUM(io048 IS NULL) AS null_humidity,

    SUM(io007 IS NULL) AS null_current1,
    SUM(io008 IS NULL) AS null_current2,
    SUM(io009 IS NULL) AS null_current3,

    SUM(io004 IS NULL) AS null_voltage1,
    SUM(io005 IS NULL) AS null_voltage2,

    SUM(io007 = 0) AS zero_current1,
    SUM(io008 = 0) AS zero_current2,
    SUM(io009 = 0) AS zero_current3

FROM ai_data
WHERE deviceId = 'R00048'
  AND input_time > '2026-11-26 08:34:51'
GROUP BY deviceId;
```


## 1. 세 장비의 마지막 예측시간 비교

```
SELECT
    device_id,
    COUNT(*) AS total_count,
    MAX(input_time) AS last_time
FROM ai_oiltemp
GROUP BY device_id
ORDER BY device_id;
```

R00012, R00047은 계속 저장되고 R00048만 중단되었는지 확인합니다.




## 1. R00048의 마지막 예측 데이터 확인

```
SELECT
    device_id,
    COUNT(*) AS total_count,
    MIN(input_time) AS first_time,
    MAX(input_time) AS last_time
FROM ai_oiltemp
WHERE device_id = 'R00048'
GROUP BY device_id;
```

언제부터 예측 데이터가 저장되지 않았는지 확인합니다.



SELECT
    deviceId,
    COUNT(*) AS total_count,
    MIN(input_time) AS first_time,
    MAX(input_time) AS last_time
FROM ai_data
WHERE input_time >= '2026-11-27 00:00:00'
  AND input_time <  '2026-12-01 00:00:00'
GROUP BY deviceId
ORDER BY deviceId;




SELECT
    device_id,
    COUNT(*) AS total_count
FROM ai_oiltemp
WHERE input_time >= '2026-11-27 00:00:00'
  AND input_time <  '2026-11-30 00:00:00'
GROUP BY device_id
ORDER BY device_id;




SELECT COUNT(*) AS total_count
FROM ai_oiltemp
WHERE input_time >= '2026-11-27 00:00:00'
  AND input_time <  '2026-11-30 00:00:00';

```
SELECT *
FROM ai_analysis
WHERE input_time >= '2026-11-26 00:00:00'
  AND input_time <  '2026-11-27 00:00:00'
ORDER BY input_time DESC;
```





WITH alarm_check AS (
    SELECT *,
        LAG(alarm_dt) OVER (
            PARTITION BY comcode, deviceId, std_item
            ORDER BY alarm_dt
        ) AS prev_alarm_dt
    FROM ai_alarm
    WHERE comcode = 'C00088'
)
SELECT *,
    TIMESTAMPDIFF(
        SECOND, prev_alarm_dt, alarm_dt
    ) AS diff_seconds,
    ROUND(
        TIMESTAMPDIFF(
            SECOND, prev_alarm_dt, alarm_dt
        ) / 60.0, 2
    ) AS diff_minutes
FROM alarm_check
WHERE TIMESTAMPDIFF(
    SECOND, prev_alarm_dt, alarm_dt
) < 3600
ORDER BY alarm_dt DESC
LIMIT 1000;



SELECT *
FROM ai_analysis
WHERE input_time >= '2026-11-07 00:00:00'
  AND input_time <  '2026-11-08 00:00:00'
ORDER BY input_time ASC;




SELECT
    comcode,
    deviceId,
    COUNT(*) AS total_count,
    MIN(input_time) AS first_time,
    MAX(input_time) AS last_time
FROM ai_data
WHERE input_time >= '2026-11-01 00:00:00'
  AND input_time <  '2026-11-07 00:00:00'
GROUP BY comcode, deviceId;




SELECT *
FROM ai_analysis
ORDER BY input_time DESC
LIMIT 100;


```
SELECT COUNT(*) AS total_count
FROM ai_analysis
WHERE input_time >= '2026-11-09 00:00:00'
  AND input_time <  '2026-11-15 00:00:00';
```




SELECT
    prediction_horizon_min,
    COUNT(*) AS sample_count,

    -- MAE (℃)
    ROUND(
        AVG(ABS(oil_temp_predicted - oil_temp_actual)),
        4
    ) AS MAE,

    -- RMSE (℃)
    ROUND(
        SQRT(AVG(POW(
            oil_temp_predicted - oil_temp_actual, 2
        ))),
        4
    ) AS RMSE,

    -- 허용오차 1% 이내 예측률
    ROUND(
        AVG(
            CASE
                WHEN ABS(oil_temp_predicted - oil_temp_actual)
                     / ABS(oil_temp_actual) <= 0.01
                THEN 1 ELSE 0
            END
        ) * 100, 2
    ) AS accuracy_1pct,

    -- 허용오차 2% 이내 예측률
    ROUND(
        AVG(
            CASE
                WHEN ABS(oil_temp_predicted - oil_temp_actual)
                     / ABS(oil_temp_actual) <= 0.02
                THEN 1 ELSE 0
            END
        ) * 100, 2
    ) AS accuracy_2pct,

    -- 허용오차 3% 이내 예측률
    ROUND(
        AVG(
            CASE
                WHEN ABS(oil_temp_predicted - oil_temp_actual)
                     / ABS(oil_temp_actual) <= 0.03
                THEN 1 ELSE 0
            END
        ) * 100, 2
    ) AS accuracy_3pct

FROM ai_oiltemp

WHERE input_time >= '2026-11-10 00:00:00'
  AND input_time <  '2026-11-14 00:00:00'

  AND prediction_horizon_min IN (10, 30, 60, 120)

  AND oil_temp_predicted IS NOT NULL
  AND oil_temp_actual IS NOT NULL
  AND oil_temp_actual <> 0

GROUP BY prediction_horizon_min

ORDER BY prediction_horizon_min;