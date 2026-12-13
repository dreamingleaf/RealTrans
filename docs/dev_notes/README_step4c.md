# 4단계 수정판 (번역 지연 개선)
덮어쓰기 후 확인:
    python -m pytest realtrans/tests -q
    python -m realtrans.tools.pipeline_check --seconds 90
    python -m realtrans.tools.pipeline_check --seconds 90 --model large-v3     # 인식 정확도/지연 비교
