# RealTrans — 구현 1~2단계 (코어 + 오디오 캡처)

## 설치 (Windows, 이 폴더의 상위 폴더에서)
    pip install -r realtrans/requirements.txt

## 자동 테스트 (장치 없이)
    python -m pytest realtrans/tests -q

## 오디오 캡처 확인 (Windows, 영상/음악을 재생한 상태로)
    python -m realtrans.tools.capture_check --list
    python -m realtrans.tools.capture_check --seconds 40 --save-dir out_wav
