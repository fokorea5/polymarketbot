# Polymarket Trading Bot

Polymarket 예측 시장에서 자동으로 트레이딩하는 봇입니다.

시장의 가격 왜곡을 탐지하고, Kelly Criterion 기반의 리스크 관리로 안전하게 수익을 추구합니다.

## 주요 기능

- **자동 시장 스캔** — 활성 마켓 전체를 주기적으로 분석
- **4가지 트레이딩 전략** — 유동성 불균형, 마감 임박 가치, 가격 이탈, 확률 경계 위반
- **Kelly Criterion 베팅** — 수학적으로 최적화된 베팅 사이즈
- **자동 리스크 조절** — 잔고에 따라 공격/보수적 자동 전환
- **Death Switch** — 잔고 최저선 도달 시 즉시 봇 종료
- **실시간 대시보드** — 터미널에서 현황 모니터링
- **전체 거래 기록** — SQLite DB에 모든 거래/포지션 저장

## 리스크 관리 단계

| 상태 | 조건 | 봇 행동 |
|------|------|---------|
| RUNNING | 정상 | 일반 트레이딩 |
| CAUTIOUS | 잔고 30% 하락 | 베팅 사이즈 50% 축소 |
| STOPPED | 잔고 50% 하락 | 신규 베팅 중단 |
| EMERGENCY | 잔고 80% 하락 | 전체 포지션 정리 |
| DEAD | 최저 잔고 도달 | 봇 즉시 종료 |

## 빠른 시작

### 1. 사전 준비

- Python 3.11+
- Polymarket 계정 (KYC 완료)
- Polymarket API 키 (Profile → API Keys)
- Polygon 지갑 + USDC 잔고

### 2. 설치

```bash
git clone <this-repo>
cd polymarketbot
pip install -r requirements.txt
```

### 3. 설정

```bash
cp .env.example .env
```

`.env` 파일을 열고 값을 입력하세요:

```env
POLYMARKET_API_KEY=your_key
POLYMARKET_API_SECRET=your_secret
POLYMARKET_API_PASSPHRASE=your_passphrase
PRIVATE_KEY=0xyour_wallet_private_key
STARTING_BALANCE=100
```

### 4. 실행

```bash
# 직접 실행
python -m src.main

# Docker로 실행 (24시간 운영)
docker compose up -d
```

### 5. 모니터링

```bash
# Docker 로그 확인
docker compose logs -f

# 로그 파일 확인
tail -f logs/bot.log
```

## Docker로 24시간 운영

```bash
# 빌드 및 시작
docker compose up -d --build

# 상태 확인
docker compose ps

# 로그 확인
docker compose logs -f

# 중지
docker compose down

# 재시작
docker compose restart
```

## 프로젝트 구조

```
polymarketbot/
├── config/
│   └── settings.py          # 환경 변수 기반 설정
├── src/
│   ├── main.py              # 메인 봇 루프
│   ├── market_scanner.py    # Polymarket API로 시장 스캔
│   ├── strategy_engine.py   # 4가지 트레이딩 전략
│   ├── risk_manager.py      # Kelly Criterion + 리스크 관리
│   ├── trade_executor.py    # 주문 실행 (CLOB API)
│   ├── portfolio_tracker.py # 포지션/손익 추적
│   ├── dashboard.py         # 터미널 대시보드
│   ├── models.py            # 데이터 모델
│   └── database.py          # SQLite 데이터베이스
├── tests/                   # 44개 테스트
├── data/                    # 데이터베이스 (자동 생성)
├── logs/                    # 로그 파일 (자동 생성)
├── .env.example             # 환경 변수 템플릿
├── Dockerfile               # Docker 이미지
├── docker-compose.yml       # Docker Compose
└── requirements.txt         # Python 의존성
```

## 설정 커스터마이징

`.env` 파일에서 모든 설정을 조정할 수 있습니다:

| 설정 | 기본값 | 설명 |
|------|--------|------|
| `MAX_BET_FRACTION` | 0.05 | 잔고 대비 최대 베팅 비율 (5%) |
| `MAX_POSITIONS` | 10 | 최대 동시 포지션 수 |
| `SCAN_INTERVAL` | 60 | 스캔 주기 (초) |
| `MIN_BALANCE` | 1.0 | Death Switch 기준 ($) |
| `MIN_EDGE` | 0.05 | 최소 엣지 (확률 차이) |
| `MIN_LIQUIDITY` | 500 | 최소 시장 유동성 ($) |

## 테스트 실행

```bash
python -m pytest tests/ -v
```

## 주의사항

- **이것은 실제 돈이 걸린 트레이딩 봇입니다.** 반드시 소액으로 테스트 후 사용하세요.
- `PRIVATE_KEY`는 절대 공유하지 마세요.
- `.env` 파일은 `.gitignore`에 포함되어 있어 git에 올라가지 않습니다.
- 봇은 수익을 보장하지 않습니다. 예측 시장의 특성상 손실이 발생할 수 있습니다.

## 향후 개선 (V2)

- AI/LLM 기반 뉴스 분석으로 확률 추정 정확도 향상
- Telegram/Discord 알림 연동
- 웹 대시보드 (실시간 차트)
- 백테스팅 엔진 (과거 데이터로 전략 검증)
- 다중 전략 포트폴리오 최적화
