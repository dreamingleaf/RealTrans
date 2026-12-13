# RealTrans

디스코드·영상 등 PC에서 나오는 외국어 소리를 실시간으로 인식(faster-whisper)하고 한국어로 번역(DeepL, 대체: Google)해
화면 오버레이로 보여주는 Windows 데스크톱 프로그램. (소프트웨어공학 과제 프로젝트)

## 실행
```
pip install -r realtrans/requirements.txt
pip install -r realtrans/requirements-gpu.txt   # NVIDIA GPU 가속(선택)
python -m realtrans
```
처음 실행 시 설정(⚙)에서 DeepL API 키를 입력합니다. 키는 `%APPDATA%\RealTrans\config.json`에 저장되며 저장소에는 올라가지 않습니다.

## exe 만들기
`build_exe.bat` → `dist\RealTrans\RealTrans.exe` (`--selftest`로 점검)

## 테스트
`python -m pytest realtrans/tests -q` (114개)

## 구조
`realtrans/ss1_capture` 오디오 캡처 · `ss2_stt` 음성 인식 · `ss3_translate` 번역 · `ss4_pipeline` 파이프라인 제어 ·
`ss5_ui` 오버레이 UI · `ss7_history` 이력 · `core` 설정·메시지·런타임

## 문서
`docs/requirements.md` 요구사항, `docs/design/` UI·도메인·아키텍처 그림, `docs/architecture_issue_log.md` 이슈 로그
