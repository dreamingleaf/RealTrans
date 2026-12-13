# RealTrans — 구현 4단계 (번역, SS-3)

## 설치 (이전 폴더에 덮어쓴 뒤)
    pip install -r realtrans/requirements.txt

## DeepL 키 저장 (처음 한 번, 입력해도 화면에 안 보임)
    python -m realtrans.tools.set_key

## 자동 테스트
    python -m pytest realtrans/tests -q

## 통합 확인 (영어 말소리 영상을 재생한 채로)
    python -m realtrans.tools.pipeline_check --seconds 60
    python -m realtrans.tools.pipeline_check --seconds 60 --google-only
    python -m realtrans.tools.pipeline_check --seconds 30 --bad-key       # DeepL 실패 → Google 자동 전환

## 4e 보완 (문맥·STT 시간·turbo·분할)
- DeepL `context`: 앞 문장(직전 발화 + 같은 발화의 앞 문장)을 문맥으로 함께 보냄. 거절되면 자동으로 끄고 계속 진행. `--no-context`로 끄고 비교 가능.
- `--formality prefer_more` : 존댓말 선호(한국어 미지원이면 DeepL이 무시). 비교용.
- `--model large-v3-turbo` 추가 (처음 한 번 모델 내려받기).
- pipeline_check 요약에 "음성 인식 시간(최종)"과 context 사용 여부 출력.
- 15초 강제 분할: 끝 3초 안에 -30dBFS보다 조용한 지점이 있으면 거기서 자름.

비교 실행 예:
  python -m realtrans.tools.pipeline_check --seconds 90 --model large-v3-turbo
  python -m realtrans.tools.pipeline_check --seconds 90 --model small --no-context
  python -m realtrans.tools.pipeline_check --seconds 90 --model small
