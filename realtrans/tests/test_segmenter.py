import numpy as np
from realtrans.core.messages import Kind, SAMPLE_RATE as SR
from realtrans.ss1_capture.segmenter import UtteranceSegmenter, SegmenterConfig

def tone(sec, amp=0.1):
    t = np.arange(int(sec * SR)) / SR
    return (amp * np.sin(2 * np.pi * 440 * t)).astype(np.float32)

def silence(sec):
    return np.zeros(int(sec * SR), dtype=np.float32)

def run(parts, chunk=1600, cfg=None):
    seg = UtteranceSegmenter(cfg)
    audio = np.concatenate(parts)
    out = []
    for i in range(0, len(audio), chunk):
        out += seg.feed(audio[i:i + chunk])
    out += seg.flush()
    return out

def finals(out): return [s for s in out if s.kind == Kind.FINAL]
def interims(out): return [s for s in out if s.kind == Kind.INTERIM]

def test_pure_silence_forwards_nothing():            # FR-1.5
    assert run([silence(5)]) == []

def test_below_threshold_noise_is_dropped():          # FR-1.5
    assert run([tone(3, amp=0.001)]) == []            # 약 -60 dBFS

def test_single_utterance_one_final():                # FR-1.3, 1.8
    out = run([silence(1), tone(2.5), silence(2)])
    f = finals(out)
    assert len(f) == 1
    assert 2.4 < f[0].duration < 3.4                  # 소리 + 앞뒤 여유
    assert 0.75 < f[0].start_time < 0.85          # 소리 시작(1.0초) - preroll 0.2초

def test_interim_every_second_same_id():              # FR-1.7, 1.8
    out = run([tone(3.5), silence(1.5)])
    i, f = interims(out), finals(out)
    assert len(f) == 1
    assert len(i) == 3                                # 1s, 2s, 3s
    assert {s.utt_id for s in out} == {f[0].utt_id}
    assert [round(s.duration) for s in i] == [1, 2, 3]
    assert i[-1].duration < f[0].duration             # 누적되며 길어짐

def test_two_utterances_split_by_silence():           # FR-1.3
    out = run([tone(1.5), silence(1.2), tone(1.5), silence(1.2)])
    f = finals(out)
    assert len(f) == 2 and f[0].utt_id != f[1].utt_id
    assert f[0].start_time < f[1].start_time

def test_short_pause_does_not_split():                # 끝 무음(0.7초) 미만
    out = run([tone(1.0), silence(0.4), tone(1.0), silence(1.2)])
    assert len(finals(out)) == 1

def test_force_split_at_max_with_overlap():           # FR-1.4
    out = run([tone(20), silence(1.5)])
    f = finals(out)
    assert len(f) == 2
    assert abs(f[0].duration - 15.0) < 0.05
    first_end = f[0].start_time + f[0].duration
    assert abs(first_end - f[1].start_time - 1.0) < 0.05   # 1초 겹침
    assert f[1].utt_id != f[0].utt_id

def test_short_blip_dropped_but_not_after_interim():
    assert run([tone(0.15), silence(2)]) == []
    out = run([tone(1.05), silence(2)])               # 중간까지 나갔으면 최종도 나감
    assert len(finals(out)) == 1

def test_flush_finalizes_ongoing_utterance():
    seg = UtteranceSegmenter()
    out = seg.feed(tone(2.0))
    out += seg.flush()
    assert len(finals(out)) == 1

def test_chunk_size_independent():
    parts = [silence(0.5), tone(2.2), silence(1.0), tone(1.4), silence(1.0)]
    a = run(parts, chunk=1600)
    b = run(parts, chunk=777)                         # 프레임 경계와 어긋난 크기
    assert [(s.kind, s.utt_id, len(s.pcm)) for s in a] == [(s.kind, s.utt_id, len(s.pcm)) for s in b]

def test_pcm_is_float32_mono_16k():
    s = finals(run([tone(1.5), silence(1.2)]))[0]
    assert s.pcm.dtype == np.float32 and s.pcm.ndim == 1 and s.sample_rate == 16000

def test_force_split_prefers_quiet_dip_over_mid_word():
    dip = tone(0.2, amp=0.0003)            # 말 사이 아주 짧은 쉼(0.7초 미만이라 발화는 이어짐)
    out = run([tone(12.5), dip, tone(5), silence(1.5)])
    f = finals(out)
    assert len(f) == 2
    assert 12.3 < f[0].duration < 12.9      # 15초가 아니라 쉼 지점에서 잘림
