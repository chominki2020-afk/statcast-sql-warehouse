# 대용량 투구 데이터 SQL 최적화 & 실행 계획 가이드

2024–2026 MLB Statcast **2,123,954구** 데이터를 SQLite와 DuckDB에 적재하고 직접 측정한 실행 계획(`EXPLAIN QUERY PLAN` / `EXPLAIN`)을 바탕으로, 야구 데이터 분석 실무와 SQL 기술 면접에서 자주 다루는 핵심 최적화 원리 6가지를 정리했습니다.

---

## 1. 스타 스키마 설계와 그레인(Grain) 정의

- **사실표(`fact_pitches`)의 최소 단위(Grain)**: `(game_pk, at_bat_number, pitch_number)` — 1행 = 정확히 1투구. 3시즌 2,123,954행 전체에서 중복 키 0건을 검증했습니다.
- **기준표(`dim_games`, `dim_players`, `dim_pitch_types`) 분리**: 경기 정보(홈·원정팀, 날짜), 선수 신체·역할 정보, 구종 이름·구종군 분류를 별도 테이블로 분리해 중복 문자열 저장을 줄였습니다.
- **의도적 반정규화(Denormalization)**: `game_year`와 `game_date`는 사실표에도 함께 유지했습니다. 분석 쿼리의 대다수가 시즌 단위로 필터링하기 때문에 `dim_games`와 매번 조인하지 않고도 사실표의 복합 인덱스나 Parquet 파티션 프루닝을 바로 탈 수 있습니다.

---

## 2. 복합 커버링 인덱스 설계와 윈도우 정렬 제거 (Q1 · Q2 · Q3 · Q6)

일반 인덱스는 행 위치(rowid)만 찾아 주고 실제 컬럼 값은 본 테이블을 다시 읽어 와야 합니다(Table Lookup). 반면 쿼리가 요구하는 컬럼을 인덱스에 함께 포함한 **커버링 인덱스(Covering Index)** 를 쓰면 본 테이블에 전혀 접근하지 않고 인덱스 B-Tree만으로 결과를 완성합니다.

### 핵심 원칙: `WHERE` 등호 조건 → `PARTITION BY` → `ORDER BY` → 집계 대상 컬럼 순서
- **Q1 (`idx_fact_year_seq`)**: `(game_year, game_pk, at_bat_number, pitch_number, ...)`
  - `WHERE game_year = 2026`으로 1시즌만 좁힌 뒤, B-Tree가 이미 `(game_pk, at_bat_number, pitch_number)` 순으로 정렬되어 있어 `LAG() OVER (PARTITION BY game_pk, at_bat_number ORDER BY pitch_number)`가 **임시 B-Tree 정렬(`USE TEMP B-TREE`) 없이** 스트리밍으로 실행됩니다.
- **Q6 (`idx_fact_pitcher_lookup`)**: `(pitcher_id, game_year, ...)`
  - 무인덱스 SQLite는 212만 행을 전부 훑어 `501.3 ms`가 걸렸지만, 복합 커버링 인덱스로 Sandy Alcantara(`645261`, 2026년 3,293구)만 B-Tree로 직접 탐색해 **`4.52 ms` (111.0× 단축)** 를 달성했습니다.

---

## 3. 부분 커버링 인덱스(Partial Covering Index)로 저장 비용과 조회 시간 동시 절감 (Q4 · Q5)

투구 데이터에는 특정 분석에만 필요한 희소(Sparse) 조건이 많습니다.

- **Q4 포수 프레이밍 (`idx_fact_framing_taken`)**: `WHERE description IN ('called_strike', 'ball')`
  - 스윙·파울·인플레이 타구를 제외한 루킹 투구만 색인해 인덱스 행 수를 약 절반으로 줄였고, 3시즌 전체 조회를 `1,964.4 ms → 456.2 ms`(**4.31×**)로 단축했습니다.
- **Q5 배트 스피드·인플레이 타구질 (`idx_fact_batspeed`)**: `WHERE bat_speed IS NOT NULL`
  - 배트 스피드는 스윙 투구(전체 약 46%)에만 존재하므로 나머지 54%를 색인에서 제외했습니다. 또한 하드히트율(`hard_hit_pct`)과 기대가중출루율(`avg_xwobacon`)이 파울 타구를 제외하고 인플레이 타구(`description = 'hit_into_play'`)만 집계하도록 `description` 컬럼까지 인덱스에 포함해 커버링 상태를 유지하며 `1,591.0 ms → 269.1 ms`(**5.91×**)로 단축했습니다.
- **주의점**: 부분 인덱스는 쿼리의 `WHERE` 절이 인덱스 정의 조건을 논리적으로 포함해야만 옵티마이저가 선택합니다.

---

## 4. 실전 옵티마이저 트러블슈팅 사례 2건

### 사례 A — 인덱스 + `ANALYZE` 환경에서 Q1이 4배 느려진 원인: 조인 순서 역전 & 임시 자동 인덱스
초기 Q1은 71.6만 행 `LAG()` CTE(`sequenced`)를 18행 `dim_pitch_types`와 바로 조인했습니다. 인덱스 + `ANALYZE` 적용 후 SQLite 실행 계획은 다음과 같이 바뀌었습니다.

```text
-- 수정 전 (13,504 ms: 무인덱스 3,392 ms 대비 4배 역행!)
|--SEARCH ct USING INDEX sqlite_autoindex_dim_pitch_types_1 (pitch_type>?)
|--SEARCH s USING AUTOMATIC PARTIAL COVERING INDEX (pitch_type=?)
```

18행짜리 기준표(`ct`)가 바깥 루프로 올라가면서, SQLite가 71.6만 행 코루틴 `s` 위에 매 실행마다 **임시 자동 인덱스**를 새로 구축한 것이 병목이었습니다.

- **해결 (조인 전 사전 집계, Pre-Aggregation Before Join)**: `sequenced`를 먼저 `(prev_pitch_type, pitch_type)` 쌍으로 집계해 71.6만 행을 약 250행으로 줄인 뒤 `dim_pitch_types`를 조인했습니다.
- **결과**: 자동 임시 인덱스가 완전히 사라지며 **`13,504 ms → 2,084 ms` (6.5× 복구)**, 무인덱스 대비 1.73× 단축, 3개 엔진 수치 100% 일치를 달성했습니다.

### 사례 B — Q2 중첩 윈도우 정렬 제거
초기 Q2는 `ROW_NUMBER()` CTE 위에 다시 전체 파티션 `AVG(...) OVER (PARTITION BY game_pk, pitcher_id)`를 얹어 71.6만 행에 대해 임시 B-Tree 정렬이 한 번 더 발생했습니다.

- **해결**: `game_pitch_num <= 15`인 패스트볼만 필터링해 `GROUP BY game_pk, pitcher_id`로 기준선을 구하는 작은 CTE(`baseline`)로 분리하고 `LEFT JOIN`했습니다.
- **결과**: 중첩 윈도우 정렬이 제거되고 SQLite가 Bloom Filter 조인을 활용해 실행 시간이 약 25% 단축됐습니다.

---

## 5. 클래식 SQL 안티패턴 2종 검증 (AP1 · AP2)

1. **비-SARGable 조건절 (AP1 — 219.5× 차이)**:
   - `WHERE SUBSTR(game_date, 1, 4) = '2026' AND pitcher_id + 0 = 645261`처럼 인덱스 컬럼을 함수나 연산으로 감싸면 B-Tree 탐색(`SEARCH`)을 못 쓰고 전체 인덱스 스캔(`SCAN`, `256.5 ms`)으로 떨어집니다.
   - 컬럼 원형 그대로 `WHERE pitcher_id = 645261 AND game_year = 2026`으로 작성하면 `SEARCH ... USING COVERING INDEX`를 타며 **`1.17 ms`** 로 줄어듭니다.
2. **상관 서브쿼리 vs 윈도우 함수 (AP2 — 10.26× 차이)**:
   - `SELECT`와 `WHERE` 절에 상관 서브쿼리를 넣으면 후보 투구 행마다 같은 경기 평균을 반복 계산합니다(`14.97 ms`).
   - `AVG(release_speed) OVER (PARTITION BY game_pk)` 단일 패스 CTE로 바꾸면 1회 스캔으로 끝나 **`1.46 ms`** 로 단축됩니다.

---

## 6. 언제 행 지향(SQLite/PostgreSQL)을 쓰고, 언제 열 지향(DuckDB/Parquet)을 쓰는가?

| 비교 기준 | 행 지향 + B-Tree (SQLite Indexed) | 열 지향 + 파티션 (DuckDB Parquet) |
| --- | --- | --- |
| 저장 용량 (212만 구) | 1,161 MB (인덱스 7종 포함) | **101 MB** (11.5× 작음) |
| 리그 전체 집계 (Q1–Q5) | 269 ~ 2,084 ms | **30 ~ 117 ms** (8× ~ 30× 빠름) |
| 특정 투수 1명 단건 조회 (Q6) | **4.52 ms** (4.0× 빠름) | 18.24 ms |
| 핵심 가속 원리 | B-Tree 포인트 탐색, 커버링/부분 인덱스 | 파티션 프루닝(`1/3` 파일만 스캔), 필요한 컬럼만 읽기, 멀티스레드 벡터 연산 |

- **결론**: 선수 1명·1경기 스카우팅 카드처럼 소수 행을 즉시 조회하는 서비스(OLTP)에는 **행 지향 DB + 복합 커버링 인덱스**가 유리합니다. 반면 시즌·리그 전체 70만~200만 구를 집계·모델링하는 R&D 분석(OLAP)에는 **열 지향 Parquet + DuckDB**가 저장 용량과 속도 모두에서 압도적입니다.
