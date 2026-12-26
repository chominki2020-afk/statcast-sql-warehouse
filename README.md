**언어:** **한국어** | [English](README_EN.md)

# ⚾ Statcast SQL Warehouse: 212만 구 대용량 투구 데이터 웨어하우스 & 쿼리 최적화 벤치마크

> 2024–2026 MLB Statcast 정규시즌 **2,123,954구(7,231경기 · 2,074명)** 투구별 트래킹 데이터를 스타 스키마로 모델링하고, **SQLite(행 지향 B-Tree 인덱스)** 와 **DuckDB + 연도 분할 Parquet(열 지향 OLAP)** 환경에서 실무형 야구 R&D 분석 SQL 6종과 안티패턴 2쌍의 실행 계획·속도를 정량 비교한 프로젝트입니다. *(데이터 구간: 2024-04-01~09-30 2,374경기 · 2025-03-27~09-28 2,428경기 · 2026-03-25~09-27 2,429경기로 3월 조기 해외 개막전 등 일부 개막 이전 경기는 제외됩니다.)*
> 모든 분석 SQL은 단일 ANSI SQL로 작성되어 세 환경(SQLite 무인덱스 · SQLite 인덱스 · DuckDB Parquet)에서 **행 단위·수치 100% 일치**를 자동 검증합니다.

## 핵심 결과 한눈에 보기 (212만 구 · 5회 중앙값)

| 분석 쿼리 | 핵심 SQL 패턴 | SQLite 무인덱스 | SQLite 인덱스 | 인덱스 개선 | DuckDB Parquet | DuckDB vs 무인덱스 | DuckDB vs 인덱스 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Q1** 구종 시퀀스·터널링 (2026) | `LAG()` + 조인 전 사전 집계 | 3,615.4 ms | 2,084.2 ms | **1.73×** | **116.9 ms** | **30.9×** | 17.8× |
| **Q2** 경기 내 투구수·TTO 피로도 (2026) | `ROW_NUMBER()` + 기준선 CTE 조인 | 2,355.1 ms | 1,637.4 ms | **1.44×** | **81.8 ms** | **28.8×** | 20.0× |
| **Q3** 카운트·득점권 승부구 효율 (2026) | 조건부 집계 + 복합 커버링 인덱스 | 1,562.6 ms | 892.7 ms | **1.75×** | **30.2 ms** | **51.7×** | 29.6× |
| **Q4** 포수 경계존 프레이밍 (2024–2026) | 3시즌 섀도존 + 부분 커버링 인덱스 | 1,964.4 ms | 456.2 ms | **4.31×** | **57.5 ms** | **34.2×** | 7.9× |
| **Q5** 타자 배트 스피드·타구질 (2024–2026) | `PERCENT_RANK()` + `LAG()` + 부분 인덱스 | 1,591.0 ms | 269.1 ms | **5.91×** | **35.2 ms** | **45.2×** | 7.7× |
| **Q6** 특정 투수 시즌·경기 조회 (단건) | 다중 조인 + 선택적 포인트 조회 | 501.3 ms | **4.52 ms** | **111.0×** | 18.2 ms | 27.5× | **0.25× (SQLite 4.0× 우세)** |

### SQL 안티패턴 vs 최적화 재작성 (SQLite 인덱스 환경 · 212만 구)

| 실험 | 안티패턴 (Before) | 최적화 (After) | Before | After | 속도 향상 |
| --- | --- | --- | ---: | ---: | ---: |
| **AP1** | `SUBSTR(game_date,1,4)='2026' AND pitcher_id+0=645261` (비-SARGable 전체 인덱스 스캔) | `pitcher_id=645261 AND game_year=2026` (B-Tree 직접 탐색) | 256.5 ms | **1.17 ms** | **219.5×** |
| **AP2** | `WHERE` 절 상관 서브쿼리 (행마다 경기 평균 재계산) | 단일 패스 CTE + `AVG() OVER (PARTITION BY game_pk)` | 14.97 ms | **1.46 ms** | **10.26×** |

### 저장 방식별 용량 및 아키텍처 트레이드오프 (2,123,954구)

| 저장 포맷 | 총 용량 | 원본 CSV 대비 | 강점과 한계 |
| --- | ---: | ---: | --- |
| 원본 Statcast CSV 3시즌 (119컬럼) | 1,318.5 MB | 1.00× | 원시 텍스트, 매 조회마다 전체 파싱 필요 |
| SQLite 무인덱스 (스타 스키마 52컬럼, PK만) | 564.1 MB | 0.43× | 행 지향 저장, 비-PK 조건 조회 시 212만 행 풀스캔 |
| SQLite 복합·부분 인덱스 7종 적용 | 1,160.6 MB | 0.88× | 디스크 2.06× 증가 대가로 단건 포인트 조회 **4.52 ms** (DuckDB 대비 4.0× 빠름) |
| **DuckDB 연도 분할 Parquet (Hive 파티션)** | **100.9 MB** | **0.08× (13.1× 압축)** | 파티션 프루닝(`Scanning Files: 1/3`)·컬럼 프루닝·8스레드 병렬 집계로 리그 전체 스캔 8–30× 우세 |

## 시스템 구조

```mermaid
flowchart TD
    RAW["2024–2026 Statcast CSV + player_bio.csv<br/>2,123,954 pitches · 119 cols · 1.32 GB"] --> ETL["scripts/01_build_warehouse.py<br/>DuckDB Star-Schema ETL"]
    ETL --> RAWDB["SQLite Raw (PK Only)<br/>warehouse_raw.sqlite · 564 MB"]
    ETL --> IDXDB["SQLite Indexed (7 Indexes + ANALYZE)<br/>warehouse_indexed.sqlite · 1,161 MB"]
    ETL --> PQ["Hive-Partitioned Parquet<br/>game_year=2024/2025/2026 · 101 MB"]
    RAWDB --> BENCH["scripts/02_run_benchmarks.py<br/>6 Queries + 2 Anti-Patterns · Parity Check"]
    IDXDB --> BENCH
    PQ --> BENCH
    BENCH --> RES["results/benchmark_summary.csv<br/>results/query_plans.md · q1~q6.csv"]
    BENCH --> TEST["tests/test_sql_warehouse.py<br/>125 Full / 116 Sample Automated Checks"]
```

## 개발 중 직접 진단·해결한 옵티마이저 사례

상세한 `EXPLAIN QUERY PLAN` 분석과 면접 대비 해설은 [SQL 최적화 & 실행 계획 가이드](docs/SQL_OPTIMIZATION_GUIDE.md)에 정리되어 있습니다.

1. **인덱스 + `ANALYZE` 환경에서 조인 순서 역전으로 Q1이 4배 느려진 문제 해결 (13,504 ms → 2,084 ms, 6.5× 복구)**:
   - 초기 Q1은 71.6만 행의 `LAG()` 결과(`sequenced`)를 18행짜리 `dim_pitch_types`와 바로 조인했습니다. 인덱스 + `ANALYZE` 적용 후 SQLite 옵티마이저는 18행 테이블을 바깥 루프에 두고 71.6만 행 코루틴에 임시 자동 인덱스(`AUTOMATIC PARTIAL COVERING INDEX`)를 매번 생성해, 무인덱스 SQLite(3.39초) 대비 13.50초로 4배 역행했습니다.
   - 조인 전에 `(prev_pitch_type, pitch_type)` 단위로 먼저 사전 집계(약 250행으로 축소)한 뒤 구종 기준표를 조인하도록 재작성해 결과는 100% 동일하게 유지하면서 **2.08초**까지 단축(무인덱스 대비 1.73× 개선)했습니다.
2. **Q2 중첩 윈도우 정렬 제거 (기준선 CTE + Bloom Filter 조인)**:
   - 경기 내 누적 투구수(`ROW_NUMBER`) 위에 다시 전체 파티션 윈도우(`AVG OVER`)를 얹으면 SQLite가 71.6만 행을 임시 B-Tree로 재정렬했습니다. 1~15구 기준선만 필터링해 `GROUP BY`하는 CTE로 분리하자 중첩 윈도우 정렬이 사라지고 실행 시간이 약 25% 단축됐습니다.
3. **부분 커버링 인덱스(Partial Covering Index)로 Q4·Q5 인덱스 크기 절반 절감**:
   - Q4(포수 프레이밍)는 `WHERE description IN ('called_strike', 'ball')`, Q5(배트 스피드·인플레이 타구질)는 `WHERE bat_speed IS NOT NULL` 조건부 커버링 인덱스(`description` 포함)를 적용해 필요한 행만 색인하여 각각 **4.31×**, **5.91×** 속도 향상을 달성했습니다.

## 주요 야구 분석 결과 (2024–2026 MLB Statcast)

- **Q1 구종 시퀀스 (2026)**: 패스트볼 직후 브레이킹볼(`n = 82,885`, 평균 구속 차 `-10.2 mph`)은 헛스윙률 `29.7%`, 브레이킹볼 연속 구사(`n = 59,776`)는 `34.0%`, 오프스피드 직후 패스트볼(`n = 37,975`, `+7.7 mph`)은 헛스윙률 `17.9%`로 구종 조합별 반응 차이가 뚜렷합니다.
- **Q2 투구수·타순 회전 피로도 (2026)**: 투수 개인 1~15구 기준선 대비 3회전 76~100구 구간(`n = 28,823`)에서 패스트볼 구속 `-0.62 mph`, 수직 무브먼트 `-0.61 in`, 팔각도 `-0.20°`가 동반 하락하며, 해당 구간의 절대 투수 득점가치는 `-0.10 RV/100`(1회전 1~25구는 `+0.13 RV/100`)입니다. 반면 101구 이상(`n = 985`)에서 구속 저하가 `-0.04 mph`로 줄어드는 현상은 구위가 유지되는 투수만 100구 넘게 마운드에 남는 생존 편향을 반영합니다.
- **Q4 포수 프레이밍 (2024–2026)**: 2026년 섀도존 최상위 다출장 포수(`669224` · 2,770구, `672386` · 1,734구)는 리그 평균 대비 `+2.89%p ~ +2.95%p` 높은 콜드스트라이크율을 기록했습니다.
- **Q5 배트 스피드·인플레이 타구질 (2024–2026)**: 파울을 제외한 인플레이 타구(`description = 'hit_into_play'`) 기준 하드히트율과 인플레이 기대가중출루율(`avg_xwobacon`)을 함께 산출해, 2026년 배트 스피드 1위 타자(`691406`, `77.8 mph`, 전년 대비 `+1.07 mph`)가 `48.8%` 하드히트율·`.409` xwOBACON을 기록함을 확인했습니다.
- **Q6 단건 투수 리포트 (Sandy Alcantara · 2026)**: 36경기 240개 경기×구종 집계 행을 인덱스 적용 SQLite가 **4.52 ms** 만에 반환합니다.

## 빠른 실행 (Quick Start)

저장소에 포함된 **26,845구 실제 경기 경량 샘플**(`data/sample_pitches.csv`)만으로 대용량 원본 CSV 없이 전체 파이프라인과 116개 자동 테스트를 즉시 재현할 수 있습니다.

```bash
pip install -r requirements.txt

# 1) 경량 샘플(26,845구)로 SQLite(무인덱스·인덱스) + DuckDB Parquet 구축 및 116개 테스트 실행
python scripts/01_build_warehouse.py --mode sample
python tests/test_sql_warehouse.py --mode sample

# 2) 원본 3시즌 Statcast CSV(212만 구) 보유 시 전체 웨어하우스 구축·벤치마크·125개 테스트 실행
python scripts/01_build_warehouse.py --mode full --raw-dir /path/to/statcast_csvs
python scripts/02_run_benchmarks.py --mode full --runs 5 --warmup 1
python tests/test_sql_warehouse.py --mode full --check-results
```

## 프로젝트 구조

- `sql/schema.sql`, `sql/indexes.sql` — 4개 테이블 스타 스키마(`dim_games`, `dim_players`, `dim_pitch_types`, `fact_pitches`) 및 목적별 복합·부분 인덱스 7종 + `ANALYZE`
- `sql/queries/q1_*.sql` ~ `q6_*.sql` — SQLite·DuckDB 공통 실행 가능 ANSI SQL 분석 쿼리 6종
- `sql/antipatterns/ap1_*.sql`, `ap2_*.sql` — 비-SARGable 조건절·상관 서브쿼리 비교 쌍
- `scripts/01_build_warehouse.py` — DuckDB 기반 스타 스키마 변환, Hive 분할 Parquet 출력, SQLite 벌크 적재·인덱스 빌드 및 샘플 추출
- `scripts/02_run_benchmarks.py` — 3개 엔진 + 안티패턴 2쌍 워밍업/반복 측정, 교차 엔진 수치 일치 검증, 실행 계획 문서 자동 생성
- `tests/test_sql_warehouse.py` — 스키마·PK/FK·도메인 범위·엔진 간 일치·`EXPLAIN QUERY PLAN` 인덱스 사용 및 윈도우 정렬 제거 자동 검증
- `results/` — 212만 구 벤치마크 요약표(`benchmark_summary.csv`, `antipattern_summary.csv`), 전체 실행 계획(`query_plans.md`), Q1–Q6 결과 CSV
- `docs/SQL_OPTIMIZATION_GUIDE.md` — 인덱스 설계, 옵티마이저 함정 해결, Row-Store vs Column-Store 선택 기준 가이드
