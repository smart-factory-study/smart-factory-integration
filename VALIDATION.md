# 검증 기록

`make e2e`를 통과해 `COMPOSITION.json`에 기록한 검증 조합의 요약이다. 최신이 위에 있고, 판정 값 전체는 `validation/` 폴더의 결과 파일에 있다.

## 20261201T060425Z — pass

- 검증 조합: `COMPOSITION.json`(이 절과 같은 commit). Shared `f338175`, factory-simulator `9357f75`, predictive-maintenance `6d11b6f`, vision-inspection `817e204`, factory-operations `e71b62f`
- 결과 파일: `validation/20261201T060425Z.json`
- 환경: AMD64, Docker 29.5.2 / Compose v5.1.3, Docker VM 16 CPU·7.5 GiB. Infra: `eclipse-mosquitto:2.1.2-alpine@sha256:75d6662dee52c947dc9dd9c29f1d8d7ffef78ddaf38001caa09755681e8bbc98`, `timescale/timescaledb:2.30.1-pg17@sha256:c79fa5891443d1cdf6de5258d4c2bdb8cde29052c45df2062b13d351e0202005`
- 실행 명령: `make e2e` (2026-12-01T06:04:25.892Z ~ 2026-12-01T06:12:15.157Z, 로그 `.work/runs/20261201T060425Z/`는 commit하지 않음)
- 결과: 계약 K 13/13, E2E-1·2·3 통과, P-1 최댓값 24.79 ms(872개), P-2 F1 1.0, P-3 최댓값 3.544초(r_max 0.141초)
- P-4 참고(판정 없음, p50/p95/max ms): PdM 통합 지연 15.0/16.0/47.0, Vision 지연 140.0/203.0/250.0, Interlock 지연 CRITICAL→STOP 0.0/0.0/0.0·STOP→STOPPED 62.0/62.0/62.0(`06-verification.md` 3.4절)
- 제외 범위: Vision FPS·mAP@0.5(Vision 별도 평가, docs/MODEL.md), fake renderer 회색 이미지라 실제 렌더링 품질과 판정 정확도는 검증 대상 아님
- 연관 Shared Issue: ISSUE-41b0b91f-5d53-4eb2-987b-a97a2c42a1d6 (Vision 모델 판정 YOLOv8·Grad-CAM 복귀, 계약 f338175)
- 릴리스 판단: 사용 가능. 위 조합에서 Shared 2절 성능 기준(P-1~P-4)과 7절 흐름을 확인했다
- 실패 시 복구: 직전 검증 조합 integration `166cf7b`, run `20260926T224823Z`(dltndn-personal-project 조합, 계약 cb6dc3c, Vision pass-through)

## 20260926T224823Z — pass

- 검증 조합: `COMPOSITION.json`(이 절과 같은 commit). Shared `cb6dc3c`, factory-simulator `ee5654d`, predictive-maintenance `6d11b6f`, vision-inspection `371f348`, factory-operations `e05b308`
- 결과 파일: `validation/20260926T224823Z.json`
- 환경: Apple M1, 8589934592 bytes, Docker 28.3.0 / Compose v2.38.1-desktop.1, Docker VM 8 CPU·3.8 GiB. Infra: `eclipse-mosquitto:2.1.2-alpine@sha256:38c0da4f2ef84284d47b3b3eeea1cb3bdeabe81ee10caf0cd5c5ff61ee3ea408`, `timescale/timescaledb:2.30.1-pg17@sha256:c79fa5891443d1cdf6de5258d4c2bdb8cde29052c45df2062b13d351e0202005`
- 실행 명령: `make e2e` (2026-09-26T22:48:23.864Z ~ 2026-09-26T22:55:14.724Z, 로그 `.work/runs/20260926T224823Z/`는 commit하지 않음)
- 결과: 계약 K 13/13, E2E-1·2·3 통과, P-1 최댓값 50.494 ms(789개), P-2 F1 1.0, P-3 최댓값 3.935초(r_max 0.368초)
- P-4 참고(판정 없음, p50/p95/max ms): PdM 통합 지연 8.3/14.3/35.8, Vision 지연 2.3/9.1/24.1, Interlock 지연 CRITICAL→STOP 2.5/2.5/2.5·STOP→STOPPED 43.4/43.4/43.4(`06-verification.md` 3.4절)
- 제외 범위: Vision FPS·mAP@0.5(Shared 4.3 현재 범위), fake renderer 회색 이미지라 실제 렌더링 품질은 검증 대상 아님
- 연관 Shared Issue: 없음
- 릴리스 판단: 사용 가능. 위 조합에서 Shared 2절 성능 기준(현재 범위)과 7절 흐름을 확인했다
- 실패 시 복구: 없음(첫 검증 조합)
