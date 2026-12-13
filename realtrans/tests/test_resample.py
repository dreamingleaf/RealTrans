import numpy as np
from realtrans.ss1_capture.resample import StreamResampler, to_mono

def sine(freq, sec, rate):
    t = np.arange(int(sec * rate)) / rate
    return np.sin(2 * np.pi * freq * t).astype(np.float32)

def dominant(x, rate):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.fft.rfftfreq(len(x), 1 / rate)[spec.argmax()]

def feed_all(r, x, chunk):
    return np.concatenate([r.process(x[i:i + chunk]) for i in range(0, len(x), chunk)])

def test_48k_to_16k_length_and_pitch():
    y = feed_all(StreamResampler(48000, 16000), sine(440, 2, 48000), 960)
    assert abs(len(y) - 32000) <= 3 and abs(dominant(y, 16000) - 440) < 5

def test_44k_to_16k_length_and_pitch():
    y = feed_all(StreamResampler(44100, 16000), sine(440, 2, 44100), 882)
    assert abs(len(y) - 32000) <= 4 and abs(dominant(y, 16000) - 440) < 5

def test_chunking_does_not_change_result_length_much():
    x = sine(300, 1.5, 44100)
    a = feed_all(StreamResampler(44100, 16000), x, 441)
    b = feed_all(StreamResampler(44100, 16000), x, 4410)
    assert abs(len(a) - len(b)) <= 3

def test_to_mono_averages_channels():
    st = np.array([0.2, 0.4, -0.2, 0.0], dtype=np.float32)
    assert np.allclose(to_mono(st, 2), [0.3, -0.1])
