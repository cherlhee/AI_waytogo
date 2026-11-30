


### 기존 기능 유지

- `ai_analysis.alarm_007`에는 정지상태를 의미하는 -1 기록
- `ai_alarm.grade`에는 정지상태일 경우 NULL 기록
- 일반 경고 발생 시 기존 점수 기록 유지
- 동일 호기·동일 항목 알람 재발생 제한시간 유지
- `alarm_send_yn = 'N'` 유지
- 3개 호기 모두 적용

**주의:** `ai_alarm.grade` 칼럼은 NULL을 허용해야 합니다.




main --> 

run --> 
get-sensor-data()
analyze()
	calculate-value()
	SCORE-FUNCTIONS()
	 
save-analysis()



rule.py
  │
  ├── get_sensor_data()
  │
  ├── get_standard()             ← 기존 함수 유지
  │
  ├── get_current_standard()     ← 새로 추가
  │
  ├── get_oiltemp_standard()     ← 새로 추가
  │
  ├── analyze()                  ← 기존 함수 수정
  │
  ├── save_analysis()
  │
  └── main()




ai_data
   │
   ├── io029 (주파수)
   ├── io001 (토출압력)
   ├── io045 (유량계 온도)
   │
   ▼
get_sensor_data()
   │
   ├── current
   │     ├── io029
   │     ├── io001
   │     └── io045
   │
   ▼
analyze()
   │
   ├── get_current_standard()
   │       │
   │       └── sp_get_current_std()
   │
   └── get_oiltemp_standard()
           │
           └── sp_get_oiltemp_std()