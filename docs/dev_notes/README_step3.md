# RealTrans — 구현 3단계 (음성 인식, SS-2)

## 새로 설치 (faster-whisper는 이미 설치했다면 생략)
    pip install -r realtrans/requirements.txt
    pip install -r realtrans/requirements-gpu.txt      # RTX GPU 가속용 (실패해도 CPU로 동작)

## 자동 테스트
    python -m pytest realtrans/tests -q

## 확인 1: 저장해 둔 wav 인식 (처음 실행 때 모델을 내려받음 — small 약 500MB, 몇 분)
    python -m realtrans.tools.stt_check --wav out_wav\utt001.wav --model small

## 확인 2: 실시간 (영상 재생 후)
    python -m realtrans.tools.stt_check --live --seconds 60 --model small
    python -m realtrans.tools.stt_check --live --seconds 60 --model small --cpu   # 속도 비교
