# -*- coding: utf-8 -*-
"""
링 (Ring) 음성 비서
- 마이크로 계속 듣다가 "링"이라고 부르면 Claude 앱을 켜고 명령을 전달합니다.
- 사용 예) "링, 오늘 일정 정리해줘"  또는  "링" → (삐) → "이메일 초안 써줘"

모드:
  terminal : 새 터미널 창에서 Claude Code(`claude`)를 열고 맨 앞으로 가져옴 (기본값)
  app  : Claude 데스크톱 앱을 열고 명령을 입력창에 붙여넣어 전송
  code : Claude Code CLI(`claude -p`)로 명령을 실행하고 결과를 읽어줌
"""
import argparse
import json
import os
import platform
import random
import shutil
import subprocess
import sys
import time

import speech_recognition as sr

TRUSTED_DIR = r"C:\Program Files\PowerShell\7"
LANG = "ko-KR"
HERE = os.path.dirname(os.path.abspath(__file__))
PHRASES_PATH = os.path.join(HERE, "phrases.json")          # 기본 호출/종료 문구 (직접 고쳐도 됨)
LEARNED_PATH = os.path.join(HERE, "learned_phrases.json")  # 링이 스스로 배운 문구 (자동 갱신)
PROMOTE_AT = 2        # 인식 못 한 말이 호출/종료 직전에 이만큼 반복되면 그 말도 배움
CANDIDATE_WINDOW = 12  # 호출/종료 몇 초 전까지의 못 알아들은 말을 후보로 볼지
MAX_LEARN_LEN = 10    # 이보다 긴 문장은 배우지 않음 (명령문까지 배우는 것 방지)
SYSTEM = platform.system()  # "Windows", "Darwin"(macOS), "Linux"


# ---------------- 음성 출력 ----------------
LOG_PATH = os.path.join(HERE, "ring.log")


def log(msg: str):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def speak(text: str):
    log(f"[링] {text}")
    try:
        if SYSTEM == "Darwin":
            subprocess.run(["say", "-v", "Yuna", text], check=False)
        else:
            import pyttsx3
            engine = pyttsx3.init()
            for v in engine.getProperty("voices"):  # 한국어 음성(Heami 등) 우선 선택
                if "korean" in v.name.lower() or "heami" in v.name.lower() or "ko" in str(v.languages).lower():
                    engine.setProperty("voice", v.id)
                    break
            engine.say(text)
            engine.runAndWait()
    except Exception:
        pass  # 음성 출력이 안 돼도 동작은 계속


def beep():
    try:
        if SYSTEM == "Windows":
            import winsound
            winsound.Beep(880, 150)
        else:
            print("\a", end="", flush=True)
    except Exception:
        pass


# ---------------- 음성 인식 ----------------
def listen_audio(recognizer, mic, timeout=None, phrase_limit=8):
    """마이크에서 말 한 덩어리를 녹음 (시간 초과면 None)."""
    with mic as source:
        try:
            return recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_limit)
        except sr.WaitTimeoutError:
            return None


UNCLEAR_MAX_SEC = 3.5     # 이보다 짧은 못 알아들은 소리는 묻힌 "링"일 수 있음
UNCLEAR_WINDOW_SEC = 12   # 그 뒤 이 시간 안에 지시가 오면 호출로 봄
FOLLOW_UP_SEC = 8       # "링"만 부른 뒤 이어지는 말을 기다리는 시간
DICTATE_IDLE_SEC = 600  # 받아쓰기 중 이 시간 동안 말이 없으면 자동으로 받아쓰기 끝
BOOST_PEAK = 12000   # 작게 들린 목소리를 이 정도 크기까지 키움
BOOST_MAX = 8.0      # 최대 몇 배까지 키울지 (잡음까지 너무 커지지 않게)
BOOST_MIN_FRAME = 200  # 20ms 구간 하나라도 이보다 크면 '말소리 있음'으로 보고 키움 (조용한 방 잡음은 30 안팎)


def boost(audio):
    """마이크 소리가 작아(멀리서 부름 등) 인식이 안 되는 경우를 위해 음량을 키움.
    2026-12-08 기록: 실제로 부른 "링"이 최대 2000 정도로 작게 녹음돼 구글이 못 알아들었음."""
    if audio is None:
        return None
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            import audioop
        raw, w = audio.get_raw_data(), audio.sample_width
        n = max(w, int(audio.sample_rate * 0.02) * w)
        frames = sorted(audioop.rms(raw[i:i + n], w) for i in range(0, len(raw) - n + 1, n)) or [0]
        loudest = frames[-1]
        peak = audioop.max(raw, w)
        gain = 1.0
        if loudest >= BOOST_MIN_FRAME and peak > 0:
            gain = min(BOOST_MAX, BOOST_PEAK / peak)
        # 매 녹음마다 소리 크기를 남김: 못 알아들었을 때 마이크 문제(피크 한 자릿수 = 음소거)인지
        # 작게 들린 건지(최대 수백~2000) 구분하려고. 조용한 방 바닥 소리는 30 안팎.
        dur = len(raw) / (w * audio.sample_rate)
        verdict = "무음(마이크 꺼짐?)" if peak < 50 else ("작음" if loudest < BOOST_MIN_FRAME else "보통")
        log(f"(소리 크기) {dur:.1f}초 최대 {loudest} / 피크 {peak} / 바닥 {frames[len(frames) // 2]} → {verdict}"
            + (f", {gain:.1f}배 키움" if gain > 1.2 else ""))
        if gain <= 1.2:
            return audio
        return sr.AudioData(audioop.mul(raw, w, gain), audio.sample_rate, w)
    except Exception as e:
        log(f"(음량 키우기 실패) {e!r}")
        return audio


def listen_all(recognizer, mic, timeout=None, phrase_limit=8):
    """들은 말의 인식 후보 목록을 반환 (못 알아들으면 빈 목록)."""
    audio = boost(listen_audio(recognizer, mic, timeout, phrase_limit))
    return recognize(recognizer, audio) if audio else []


def recognize(recognizer, audio):
    """구글 음성 인식 → 후보 목록 (못 알아들으면 빈 목록)."""
    try:
        # 후보 여러 개를 받음 ("링"처럼 짧은 말은 1순위가 엉뚱하게 나오는 경우가 많음)
        result = recognizer.recognize_google(audio, language=LANG, show_all=True)
        alts = [a.get("transcript", "").strip() for a in (result or {}).get("alternative", []) if isinstance(result, dict)]
        alts = [a for a in alts if a]
        if not alts:
            log("(못 알아들음)")
        return alts
    except sr.UnknownValueError:
        log("(못 알아들음)")
        return []
    except sr.RequestError as e:
        log(f"(음성 인식 서버 오류) {e!r}")  # 인터넷 끊김 등 → 링이 아예 못 듣는 원인
        return []


def listen(recognizer, mic, timeout=None, phrase_limit=8):
    alts = listen_all(recognizer, mic, timeout, phrase_limit)
    return alts[0] if alts else ""


# ---------------- "링" 전용 인식기 (오프라인, Vosk) ----------------
# 구글은 "링" 한 글자처럼 짧은 말을 자주 아예 못 알아들음(빈 결과).
# 그럴 때만 컴퓨터 안의 한국어 모델로 다시 들어보고, "링"과 비슷한 소리면 호출로 인정.
VOSK_DIR = os.path.join(HERE, "models")
VOSK_MODEL = "vosk-model-small-ko-0.22"
VOSK_MAX_SEC = 9.0   # 녹음 한 덩어리 최대 길이(8초)까지 전부 검사 — "링 링 링"이 한 덩어리로 묶이기도 함
VOSK_MAX_SYLL = 3    # "링" / "링아" / "링 나와" 정도까지만
VOSK_TOP = 3         # 상위 몇 개 후보까지 볼지
CLIPS_DIR = os.path.join(HERE, "models", "clips")  # 짧은 소리 녹음 (기준 조정용, git 제외)
CLIPS_KEEP = 200


RING_VOWELS = (16, 19, 20)  # ㅟ ㅢ ㅣ (2026-12-12: ㅚ·ㅡ 빼서 '은/는/능' 같은 말소리에 안 켜지게)
INFER_CALL = False  # 2026-12-12 끔: "지저분해" 같은 혼잣말에 켜짐 (못 알아들은 소리 + 지시어 → 호출로 추정하던 기능)
VOSK_LONG_SEC = 4.0  # 이보다 긴 소리(노래·대화)는 "링 링"처럼 여러 번 부른 경우만 인정


def is_ring_syllable(ch: str) -> bool:
    """'링'처럼 들린 글자인지: 초성 ㄹ/ㄴ/ㅇ + 모음 ㅣ·ㅢ·ㅚ·ㅟ·ㅡ (링·림·름·룀·늠·님·읟·읫 …).
    실제 목소리로 부른 "링"이 Vosk에서 읟/읫/뇟/늰/읨/룀/늠 처럼 나와서 정한 기준 (2026-12-08).
    예전엔 ㄹ이면 모음 상관없이 인정했는데, 유튜브 노래의 '룟'·'락'에 반응해서 좁힘."""
    code = ord(ch) - 0xAC00
    if not 0 <= code < 11172:
        return False
    initial, vowel = code // 588, (code % 588) // 28
    return initial in (2, 5) and vowel in RING_VOWELS  # 초성 ㄹ/ㄴ만 (ㅇ 빼서 '읒/잇/읜' 제외)


def looks_like_ring(alternatives, sec: float = 0.0) -> bool:
    """Vosk의 1순위 결과만 봄 (2·3순위까지 보면 노래 소리에도 반응함).
    - 짧은 소리: 3글자 이하이고 첫 글자가 '링'처럼 들림 ("링", "링아", "링 나와")
    - 모든 글자가 '링'처럼 들림 ("링 링 링" 연달아 부른 경우)
    - 4초 넘는 긴 소리는 '링'처럼 들린 글자가 2개 이상 연달아 있을 때만"""
    # 2026-12-12: 부르지 않았는데 켜지는 일이 많아 엄격하게 바꿈 —
    # 1·2순위 후보가 둘 다 '링'처럼 들려야 하고, 한 글자("링") 또는 전부 '링' 같은 글자("링 링")만 인정
    texts = ["".join(a.split()) for a in alternatives][:2]
    if len(texts) < 2:
        return False

    def ok(t: str) -> bool:
        return (len(t) == 1 and is_ring_syllable(t)) or (2 <= len(t) <= 6 and all(is_ring_syllable(c) for c in t))

    return ok(texts[0]) and ok(texts[1])


def save_clip(raw: bytes, label: str):
    """짧은 소리를 wav로 저장 (오래된 것부터 지움)."""
    try:
        import wave
        os.makedirs(CLIPS_DIR, exist_ok=True)
        name = time.strftime("%Y%m%d-%H%M%S") + f"_{label}.wav"
        with wave.open(os.path.join(CLIPS_DIR, name), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(raw)
        files = sorted(os.listdir(CLIPS_DIR))
        for f in files[:-CLIPS_KEEP]:
            os.remove(os.path.join(CLIPS_DIR, f))
    except Exception as e:
        log(f"(녹음 저장 실패) {e!r}")


class RingSpotter:
    def __init__(self):
        self.rec = None
        try:
            import vosk
            vosk.SetLogLevel(-1)
            path = os.path.join(VOSK_DIR, VOSK_MODEL)
            if not os.path.isdir(path):
                log(f"(링 전용 인식기 없음) {path} — install.bat 로 받으세요")
                return
            # Vosk(Kaldi)는 한글이 든 절대 경로를 못 열어서, 폴더로 이동해 상대 경로로 불러옴
            cwd = os.getcwd()
            os.chdir(VOSK_DIR)
            try:
                model = vosk.Model(VOSK_MODEL)
            finally:
                os.chdir(cwd)
            # 단어를 '한글 한 글자' 전부로 제한 → 짧은 소리를 글자 단위로 비교하기 좋음
            grammar = [chr(c) for c in range(0xAC00, 0xD7A4)]
            self.rec = vosk.KaldiRecognizer(model, 16000, json.dumps(grammar, ensure_ascii=False))
            self.rec.SetMaxAlternatives(5)
            log("(링 전용 인식기 준비됨)")
        except Exception as e:
            log(f"(링 전용 인식기 사용 불가) {e!r}")
            self.rec = None

    def heard_ring(self, audio) -> bool:
        if not self.rec or audio is None:
            return False
        try:
            raw = audio.get_raw_data(convert_rate=16000, convert_width=2)
            sec = len(raw) / 32000
            if sec > VOSK_MAX_SEC:
                log(f"(링 전용 인식기) {sec:.1f}초 → 길어서 건너뜀")
                return False
            self.rec.Reset()
            self.rec.AcceptWaveform(raw)
            res = json.loads(self.rec.FinalResult())
            alts = [a.get("text", "") for a in res.get("alternatives", [])]
            hit = looks_like_ring(alts, sec)
            log(f"(링 전용 인식기) {sec:.1f}초 {alts[:VOSK_TOP]} → {'호출' if hit else '아님'}")
            save_clip(raw, "hit" if hit else "miss")
            return hit
        except Exception as e:
            log(f"(링 전용 인식기 오류) {e!r}")
            return False


# ---------------- 스피커 소리 감지 (유튜브 등) ----------------
# 2026-12-08 21:02: 유튜브 소리 '늦'을 링 전용 인식기가 "링"으로 착각해 클로드를 엶.
# 컴퓨터 스피커로 소리가 나오는 중에 녹음된 소리는 링 전용 인식기·추정 호출로 판단하지 않음
# (구글이 "링"이라고 또렷하게 알아들은 경우만 호출).
SPEAKER_PEAK = 0.01      # 스피커 출력이 이보다 크면 '소리 나는 중' (0~1)
SPEAKER_BUSY_RATIO = 0.2  # 녹음 시간 중 이 비율 이상 소리가 났으면 스피커 소리로 봄
# 스피커 소리가 나는 중에도 사용자가 그보다 크게 부르면 응답 (2026-12-08 사용자 요청).
# 마이크로 들어온 스피커 소리(배경)의 크기를 기억해 두고, 이번 소리의 가장 큰 부분이 배경보다
# 이만큼 크면 사람 목소리로 봄 (음량 키우기 전 원래 크기로 비교).
LOUDER_RATIO = 3.0   # 21:09 실측: 유튜브 소리 300~900, 사용자가 부른 "링" 6214
BG_WINDOW_SEC = 60   # 최근 이 시간 동안의 배경 크기만 씀
BG_MIN_COUNT = 3     # 배경 기록이 이보다 적으면 이번 소리 안에서 비교
SELF_RATIO = 25.0    # 배경 기록이 없을 때: 가장 큰 부분이 이번 소리 중간 크기의 이 배 이상 (실측: 음악 11~18배, 부른 링 72배)


def frame_levels(audio):
    """20ms 구간별 소리 크기 목록 (정렬됨)."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        import audioop
    raw, w = audio.get_raw_data(), audio.sample_width
    n = max(w, int(audio.sample_rate * 0.02) * w)
    return sorted(audioop.rms(raw[i:i + n], w) for i in range(0, len(raw) - n + 1, n)) or [0]


class MediaBackground:
    """스피커 소리가 날 때 마이크에 들어온 소리 크기 기록 → '배경보다 크게 불렀는지' 판단."""

    def __init__(self):
        import collections
        self.hist = collections.deque(maxlen=60)  # (시각, 그 소리의 가장 큰 부분)

    def louder(self, levels) -> tuple:
        now = time.time()
        recent = sorted(v for t, v in self.hist if now - t <= BG_WINDOW_SEC)
        loud = levels[-2] if len(levels) > 1 else levels[-1]  # 튀는 잡음 한 구간은 빼고
        if len(recent) >= BG_MIN_COUNT:
            bg = recent[len(recent) // 2]
            ok = loud >= LOUDER_RATIO * bg
            why = f"크기 {loud} / 배경 {bg} = {loud / max(bg, 1):.1f}배"
        else:
            mid = levels[len(levels) // 2]
            ok = loud >= SELF_RATIO * max(mid, 1)
            why = f"크기 {loud} / 이번 소리 중간 {mid} = {loud / max(mid, 1):.1f}배 (배경 기록 부족)"
        return ok, why

    def add(self, levels):
        self.hist.append((time.time(), levels[-2] if len(levels) > 1 else levels[-1]))


class SpeakerMeter:
    """기본 스피커로 나가는 소리 크기를 0.05초마다 기록 (Windows Core Audio)."""

    def __init__(self):
        import collections
        import threading
        self.samples = collections.deque(maxlen=800)  # 약 40초
        self.ok = platform.system() == "Windows"
        if self.ok:
            threading.Thread(target=self._run, daemon=True).start()

    @staticmethod
    def _open():
        import ctypes
        from ctypes import POINTER, HRESULT, c_float
        from ctypes.wintypes import DWORD
        import comtypes
        from comtypes import GUID, COMMETHOD, IUnknown, CLSCTX_ALL

        class IAudioMeterInformation(IUnknown):
            _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
            _methods_ = [COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(c_float), "pfPeak"))]

        class IMMDevice(IUnknown):
            _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
            _methods_ = [COMMETHOD([], HRESULT, "Activate",
                                   (["in"], POINTER(GUID), "iid"), (["in"], DWORD, "dwClsCtx"),
                                   (["in"], ctypes.c_void_p, "pActivationParams"),
                                   (["out"], POINTER(POINTER(IUnknown)), "ppInterface"))]

        class IMMDeviceEnumerator(IUnknown):
            _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
            _methods_ = [
                COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], DWORD), (["in"], DWORD),
                          (["out"], POINTER(ctypes.c_void_p))),
                COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], DWORD, "flow"), (["in"], DWORD, "role"),
                          (["out"], POINTER(POINTER(IMMDevice)), "ppDevice")),
            ]

        en = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"),
                                       IMMDeviceEnumerator, CLSCTX_ALL)
        dev = en.GetDefaultAudioEndpoint(0, 1)  # 출력(스피커), 멀티미디어
        unk = dev.Activate(ctypes.byref(IAudioMeterInformation._iid_), CLSCTX_ALL, None)
        return unk.QueryInterface(IAudioMeterInformation)

    def _run(self):
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception as e:
            log(f"(스피커 감지 사용 불가) {e!r}")
            self.ok = False
            return
        meter, opened_at, failed = None, 0.0, False
        while True:
            try:
                if meter is None or time.time() - opened_at > 30:  # 스피커/이어폰 바뀌어도 따라가게
                    meter, opened_at = self._open(), time.time()
                    if failed:
                        log("(스피커 감지 다시 됨)")
                    failed = False
                self.samples.append((time.time(), meter.GetPeakValue()))
            except Exception as e:
                if not failed:
                    log(f"(스피커 감지 오류) {e!r}")
                meter, failed = None, True
                time.sleep(2)
            time.sleep(0.05)

    def busy_ratio(self, start: float, end: float) -> float:
        vals = [v for t, v in list(self.samples) if start <= t <= end]
        if not vals:
            return 0.0
        return sum(v > SPEAKER_PEAK for v in vals) / len(vals)

    def playing(self, start: float, end: float) -> bool:
        return self.ok and self.busy_ratio(start, end) >= SPEAKER_BUSY_RATIO


# ---------------- 호출/종료 문구 기억 ----------------
def norm(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch not in " ,.!?~'\"")


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception as e:
        log(f"({os.path.basename(path)} 읽기 실패) {e!r}")
        return default


class Phrases:
    """phrases.json(기본) + learned_phrases.json(배운 말)을 관리.
    파일이 바뀌면 다시 읽으므로 링 실행 중에 고쳐도 바로 반영됨."""

    def __init__(self):
        self._mtime = None
        self.base = {}
        self.learned = _load_json(LEARNED_PATH, {})
        for k in ("call", "goodbye"):
            self.learned.setdefault(k, {})
            self.learned.setdefault("candidates", {}).setdefault(k, {})
        self.recent_misses = []  # [(시각, [후보들])] 호출어가 아니었던 최근 말
        self.reload()

    def reload(self):
        try:
            m = os.path.getmtime(PHRASES_PATH)
        except OSError:
            m = None
        if m == self._mtime:
            return
        self._mtime = m
        self.base = _load_json(PHRASES_PATH, {})
        if m is not None:
            log("(문구 불러옴) phrases.json")

    def _list(self, key):
        return [norm(w) for w in self.base.get(key, []) if norm(w)]

    def reply(self, kind):
        default = {"call": "네, 클로드 열게요.", "goodbye": "네, 수고하셨어요.",
                   "dictate": "네, 말씀하세요. 다 쳐 넣을게요."}
        options = self.base.get(f"{kind}_replies") or [default.get(kind, "네.")]
        return random.choice(options)

    def is_dictate_stop(self, text: str) -> bool:
        n = norm(text)
        woke, rest = self.split_wake_word(text)
        if woke:
            n = norm(rest)
        return bool(n) and n in self._list("dictate_stop")

    def is_command(self, text: str) -> bool:
        """'○○ 틀어 줘', '○○ 해' 처럼 지시로 끝나는 말인지."""
        n = norm(text)
        return len(n) >= 3 and any(n.endswith(e) for e in self._list("command_endings"))

    def strip_wake_word(self, text: str) -> str:
        """받아쓸 때 앞에 붙은 "링"은 빼고 넣음."""
        woke, rest = self.split_wake_word(text)
        return rest if woke else text.strip()

    def split_wake_word(self, text: str):
        """문장이 호출어로 시작하면 (True, 나머지 명령) 반환."""
        t = text.strip()
        low = t.lower()
        for w in sorted(self.base.get("wake_words", ["링"]), key=len, reverse=True):
            w = w.lower()
            if w and low.startswith(w):
                return True, t[len(w):].lstrip(" ,.!?~")
        return False, ""

    def classify(self, text: str):
        """('goodbye', '') / ('call', 명령) / (None, '')"""
        n = norm(text)
        if not n:
            return None, ""
        if any(w in n for w in self._list("goodbye")) or n in self.learned["goodbye"]:
            return "goodbye", ""
        starts = self._list("dictate_start")
        if n in starts:
            return "dictate", ""  # "받아써"만 들린 경우
        woke, command = self.split_wake_word(text)
        if woke and norm(command) in starts:
            return "dictate", ""  # "링, 받아써"
        if n in self._list("call") or n in self.learned["call"]:
            return "call", ""  # "링"이 묻혀서 "나와"만 들린 경우 등
        woke, command = self.split_wake_word(text)
        if woke:
            if norm(command) in self._list("call") or norm(command) in self.learned["call"]:
                command = ""  # "링, 나와" → 그냥 클로드만 열기
            return "call", command
        # "롤링 나와"처럼 호출어 앞에 잡음이 붙은 경우: 호출어 뒤가 호출 문구면 호출로 인정
        calls = set(self._list("call")) | set(self.learned["call"])
        for w in self.base.get("wake_words", ["링"]):
            w = norm(w)
            i = n.find(w) if w else -1
            if i > 0 and n[i + len(w):] in calls:
                return "call", ""
        return None, ""

    def classify_alts(self, alts):
        """인식 후보 중 처음으로 호출/종료로 판단되는 것을 채택."""
        for a in alts:
            kind, command = self.classify(a)
            if kind:
                if a != alts[0]:
                    log(f"(후보에서 발견: {kind}) {alts}")
                return kind, command, a
        return None, "", alts[0] if alts else ""

    # ---- 학습 ----
    def _save(self):
        self.learned["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            tmp = LEARNED_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.learned, f, ensure_ascii=False, indent=2)
            os.replace(tmp, LEARNED_PATH)
        except Exception as e:
            log(f"(배운 문구 저장 실패) {e!r}")

    def remember_miss(self, alts):
        now = time.time()
        self.recent_misses = [(t, a) for t, a in self.recent_misses if now - t < CANDIDATE_WINDOW]
        self.recent_misses.append((now, alts))

    def learn(self, kind, alts, command=""):
        """호출/종료가 성공했을 때: 이번에 들린 말 + 바로 직전에 못 알아들은 말을 기억."""
        if command:  # 명령이 붙은 문장은 문구로 배우지 않음
            self.recent_misses = []
            return
        changed = False
        bucket = self.learned[kind]
        for a in alts:
            n = norm(a)
            if 2 <= len(n) <= MAX_LEARN_LEN:  # "아" 같은 한 글자는 오작동 위험이라 제외
                if n not in bucket:
                    log(f"(새 {kind} 문구 기억) {a}")
                bucket[n] = bucket.get(n, 0) + 1
                changed = True
        # 직전에 못 알아들은 말 → 후보. 여러 번 반복되면 정식으로 배움
        now = time.time()
        cands = self.learned["candidates"][kind]
        for t, miss_alts in self.recent_misses:
            if now - t >= CANDIDATE_WINDOW:
                continue
            for a in miss_alts[:1]:
                n = norm(a)
                if not 2 <= len(n) <= MAX_LEARN_LEN:
                    continue
                cands[n] = cands.get(n, 0) + 1
                changed = True
                if cands[n] >= PROMOTE_AT:
                    other = "goodbye" if kind == "call" else "call"
                    if n not in self.learned[other]:
                        bucket[n] = cands.pop(n)
                        log(f"(반복돼서 {kind} 문구로 배움) {a}")
        self.recent_misses = []
        if changed:
            self._save()


# ---------------- Claude 데스크톱 앱 ----------------
def open_claude_app():
    if SYSTEM == "Darwin":
        subprocess.run(["open", "-a", "Claude"], check=False)
    elif SYSTEM == "Windows":
        candidates = [
            os.path.expandvars(r"%LOCALAPPDATA%\AnthropicClaude\claude.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Claude\Claude.exe"),
        ]
        for c in candidates:
            if os.path.exists(c):
                subprocess.Popen([c])
                return
        os.startfile("claude://")  # 앱이 등록한 URL 스킴으로 실행
    else:
        # 리눅스에는 공식 데스크톱 앱이 없으므로 웹 버전을 엽니다
        import webbrowser
        webbrowser.open("https://claude.ai/new")


def focus_claude_window(timeout: float) -> bool:
    """Windows: 'Claude' 창을 찾아 맨 앞으로 가져옴."""
    if SYSTEM != "Windows":
        time.sleep(timeout)
        return True
    import pygetwindow as gw
    end = time.time() + timeout
    while time.time() < end:
        wins = [w for w in gw.getWindowsWithTitle("Claude") if w.title.strip() == "Claude"]
        if wins:
            w = wins[0]
            try:
                if w.isMinimized:
                    w.restore()
                w.activate()
            except Exception:
                import pyautogui
                pyautogui.press("alt")  # 포커스 제한 우회 후 재시도
                try:
                    w.activate()
                except Exception:
                    pass
            time.sleep(0.8)
            return True
        time.sleep(0.5)
    return False


def send_to_claude_app(command: str, wait: float):
    import pyautogui
    import pyperclip

    open_claude_app()
    if not focus_claude_window(wait + 7):
        speak("클로드 창을 찾지 못했어요.")
        return
    mod = "command" if SYSTEM == "Darwin" else "ctrl"
    pyautogui.hotkey(mod, "n")        # 새 대화
    time.sleep(1.0)
    pyperclip.copy(command)           # 한글은 타이핑 대신 클립보드로 붙여넣기
    pyautogui.hotkey(mod, "v")
    time.sleep(0.3)
    pyautogui.press("enter")


# ---------------- 터미널 + Claude Code ----------------
TERMINAL_TITLE = "Claude (링)"


def _unlock_foreground():
    """백그라운드 프로세스도 새 창을 맨 앞으로 올릴 수 있게 Alt 키를 한 번 눌렀다 뗌.
    (Windows는 사용자 입력이 없던 프로세스가 창을 앞으로 가져오는 것을 막음)"""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        VK_MENU, KEYEVENTF_KEYUP = 0x12, 0x0002
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
    except Exception as e:
        log(f"(포커스 준비 실패) {e!r}")


def _bring_to_front(title: str, timeout: float = 8.0) -> bool:
    """제목이 title인 창이 뜰 때까지 기다렸다가 맨 앞으로 가져옴."""
    try:
        import ctypes
        import pygetwindow as gw
        user32 = ctypes.windll.user32
    except Exception as e:
        log(f"(창 찾기 불가) {e!r}")
        return False
    end = time.time() + timeout
    while time.time() < end:
        wins = [w for w in gw.getWindowsWithTitle(title) if w.title.strip() == title]
        if wins:
            w = wins[-1]
            try:
                if w.isMinimized:
                    w.restore()
                _unlock_foreground()
                user32.ShowWindow(w._hWnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(w._hWnd)
            except Exception as e:
                log(f"(창 앞으로 가져오기 실패) {e!r}")
            return True
        time.sleep(0.3)
    return False


SESSION_MARK = "RingClaudeSession"  # 링이 연 창의 셸 명령줄에 들어가는 표식 (닫을 때 찾는 용도)


def open_terminal(command: str = ""):
    """항상 '새 창'으로 Windows Terminal(없으면 콘솔)을 열어 claude 실행하고 맨 앞으로 가져옴.
    명령이 있으면 첫 프롬프트로 전달. claude가 끝나면 창도 같이 닫힘."""
    exe = shutil.which("claude") or os.path.expanduser(r"~\.local\bin\claude.exe")
    shell = shutil.which("pwsh") or "powershell"
    claude_cmd = f"& '{exe}'"
    if command:
        claude_cmd += " '" + command.replace("'", "''") + "'"
    # 표식 변수 + claude 종료 후 exit 0 → 터미널 창이 정상 종료로 닫힘
    claude_cmd = f"${SESSION_MARK}=1; {claude_cmd}; exit 0"
    # 이미 "이 폴더 신뢰함"이 저장된 폴더에서 열어 신뢰 확인 창이 안 뜨게 함
    # (홈 폴더는 Claude Code가 신뢰를 저장하지 않아서 매번 물어봄)
    home = TRUSTED_DIR if os.path.isdir(TRUSTED_DIR) else os.path.expanduser("~")
    wt = shutil.which("wt")
    _unlock_foreground()
    if wt:
        # -w new: 기존 터미널 창에 탭으로 붙지 않고 항상 새 창으로 열기
        # --title + --suppressApplicationTitle: 창 제목을 고정해서 찾아 앞으로 가져올 수 있게 함
        subprocess.Popen([wt, "-w", "new", "new-tab", "-d", home,
                          "--title", TERMINAL_TITLE, "--suppressApplicationTitle",
                          shell, "-Command", claude_cmd.replace(";", "\\;")])  # wt는 ;를 명령 구분자로 씀
    else:
        subprocess.Popen([shell, "-Command",
                          f"$Host.UI.RawUI.WindowTitle='{TERMINAL_TITLE}'; {claude_cmd}"],
                         cwd=home, creationflags=subprocess.CREATE_NEW_CONSOLE)
    _last_open[0] = time.time()
    log(f"(터미널 실행) {claude_cmd}")
    if _bring_to_front(TERMINAL_TITLE):
        log("(창 표시) 새 창을 맨 앞으로 가져왔어요")
    else:
        log("(창 표시 실패) 새 창을 찾지 못했어요")


def interactive_claude_pids(table: dict) -> list:
    """대화형으로 떠 있는 claude 프로세스 (카톡 연결용 `claude -p` 같은 1회성 실행은 제외)."""
    out = []
    for pid, (_, name, cmd) in table.items():
        if name.lower() != "claude.exe":
            continue
        args = cmd.split()
        if "-p" in args or "--print" in args:
            continue
        out.append(pid)
    return out


def _find_claude_window(table: dict, claude_pids: list):
    """이미 열린 클로드 창 찾기: 링이 연 창 제목 → claude 조상 프로세스의 창 → 제목에 claude."""
    import ctypes
    import pygetwindow as gw
    user32 = ctypes.windll.user32
    wins = [w for w in gw.getAllWindows() if w.title.strip() and user32.IsWindowVisible(w._hWnd)]
    for w in wins:
        if w.title.strip() == TERMINAL_TITLE:
            return w
    ancestors = set()
    for pid in claude_pids:
        p = pid
        while p in table and p not in ancestors:
            ancestors.add(p)
            p = table[p][0]
    for w in wins:
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(w._hWnd, ctypes.byref(owner))
        if owner.value in ancestors and table.get(owner.value, (0, ""))[1].lower() != "explorer.exe":
            return w
    for w in wins:
        t = w.title.lower()
        if "claude" in t and "edge" not in t and "chrome" not in t:
            return w
    return None


def _type_into_foreground(hwnd, text: str) -> bool:
    """창이 정말 맨 앞일 때만 명령을 붙여넣고 엔터 (엉뚱한 창에 입력하지 않게)."""
    import ctypes
    if ctypes.windll.user32.GetForegroundWindow() != hwnd:
        return False
    import pyautogui
    import pyperclip
    old = pyperclip.paste()
    pyperclip.copy(text)
    time.sleep(0.2)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.3)
    pyautogui.press("enter")
    time.sleep(0.3)
    pyperclip.copy(old)
    return True


def focus_existing_claude(command: str = "") -> bool:
    """클로드(Claude Code)가 이미 떠 있으면 새 창 대신 그 창을 맨 앞으로. 성공하면 True."""
    try:
        table = _process_table()
        pids = interactive_claude_pids(table)
        if not pids:
            return False
        w = _find_claude_window(table, pids)
        if w is None:
            log(f"(기존 창 못 찾음) claude {len(pids)}개 실행 중 → 새 창으로 열기")
            return False
        import ctypes
        user32 = ctypes.windll.user32
        if w.isMinimized:
            w.restore()
        _unlock_foreground()
        user32.ShowWindow(w._hWnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(w._hWnd)
        time.sleep(0.3)
        log(f"(기존 창 사용) {w.title!r} 을 맨 앞으로 가져왔어요")
        if command:
            if _type_into_foreground(w._hWnd, command):
                log(f"(기존 창에 입력) {command}")
            else:
                log("(기존 창 입력 실패) 창이 맨 앞으로 오지 않아 명령은 입력 안 함")
        return True
    except Exception as e:
        log(f"(기존 창 확인 실패) {e!r}")
        return False


_last_open = [0.0]  # 링이 마지막으로 새 클로드 창을 연 시각
CLAUDE_BOOT_SEC = 5.0  # 새 창의 claude가 입력을 받을 준비가 될 때까지 기다릴 시간


def type_to_claude(text: str):
    """말한 내용을 클로드 창에 쳐 넣고 엔터. 창이 없으면 새로 열면서 첫 질문으로 전달."""
    text = text.strip()
    if not text:
        return
    wait = CLAUDE_BOOT_SEC - (time.time() - _last_open[0])
    if wait > 0:  # 방금 연 창이면 claude가 뜰 때까지 잠깐 기다림
        time.sleep(wait)
    if not focus_existing_claude(text):
        open_terminal(text)


def _process_table() -> dict:
    """{pid: (부모 pid, 이름, 명령줄)} — Windows 전체 프로세스 목록."""
    ps = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
          "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,CommandLine "
          "| ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                         capture_output=True, text=True, encoding="utf-8", timeout=30,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    rows = json.loads(out.stdout or "[]")
    if isinstance(rows, dict):
        rows = [rows]
    return {r["ProcessId"]: (r["ParentProcessId"], r["Name"] or "", r["CommandLine"] or "")
            for r in rows}


def _ring_lineage(table: dict) -> set:
    """링 자신과 링을 지키는 실행기(wscript) — 절대 죽이면 안 되는 목록.

    그 위 조상(claude 등)은 죽여도 된다: Windows는 부모가 죽어도 자식이 같이 죽지 않고,
    여기서는 /T(트리 종료)를 쓰지 않으므로 링은 살아남는다.
    """
    keep, pid = set(), os.getpid()
    while pid in table and pid not in keep:
        keep.add(pid)
        pid = table[pid][0]
        if pid not in table or not table[pid][1].lower().startswith(("python", "wscript", "cscript")):
            break
    return keep


def plan_close(table: dict, keep: set, mark: str = "RingClaudeSession") -> list:
    """링이 연 셸마다 그 claude와 자손 pid 목록(자손 먼저)을 돌려줌. keep 은 절대 포함 안 함."""
    children = {}
    for pid, (ppid, _, _) in table.items():
        children.setdefault(ppid, []).append(pid)
    groups = []
    for shell, (_, name, cmd) in table.items():
        if shell in keep or name.lower() not in ("pwsh.exe", "powershell.exe") or mark not in cmd:
            continue
        for top in children.get(shell, []):  # 셸의 직계 자식 = claude
            stack, doomed = [top], []
            while stack:
                p = stack.pop()
                if p in keep or p in doomed:
                    continue
                doomed.append(p)
                stack.extend(children.get(p, []))
            if doomed:
                groups.append(list(reversed(doomed)))
    return groups


def close_terminals() -> int:
    """링이 연 창의 claude를 종료 → 셸이 exit 0으로 끝나며 창도 닫힘. 닫은 개수 반환.

    링이 그 클로드 창 안에서 (재)실행된 경우 링도 claude의 자손이 되므로,
    taskkill /T 로 트리째 죽이면 링까지 죽는다. 그래서 자손을 직접 모아
    링 자신과 그 조상은 빼고 하나씩 종료한다.
    """
    try:
        table = _process_table()
        groups = plan_close(table, _ring_lineage(table))
        for doomed in groups:
            for p in doomed:
                subprocess.run(["taskkill", "/PID", str(p), "/F"], capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        n = len(groups)
    except Exception as e:
        log(f"(창 닫기 실패) {e!r}")
        return 0
    log(f"(창 닫기) 클로드 {n}개 종료")
    return n


# ---------------- Claude Code CLI ----------------
def run_claude_code(command: str, workdir: str, permission_mode: str):
    exe = shutil.which("claude")
    if not exe:
        speak("클로드 코드가 설치되어 있지 않아요.")
        return
    speak("작업을 시작할게요.")
    result = subprocess.run(
        [exe, "-p", command, "--permission-mode", permission_mode],
        cwd=workdir, capture_output=True, text=True, encoding="utf-8",
    )
    answer = (result.stdout or result.stderr).strip()
    print(answer)
    speak(answer[:300] if answer else "완료했어요.")


# ---------------- 상시 대기 지원 ----------------
_MUTEX = None


def already_running() -> bool:
    """Windows 뮤텍스로 링이 이미 떠 있는지 확인 (감시 작업이 중복 실행해도 하나만 남김)."""
    global _MUTEX
    if SYSTEM != "Windows":
        return False
    import ctypes
    kernel32 = ctypes.windll.kernel32
    _MUTEX = kernel32.CreateMutexW(None, False, "Local\\RingVoiceAssistant")
    return kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


def open_microphone(recognizer):
    """마이크가 준비될 때까지(부팅 직후, 절전 복귀 등) 재시도."""
    delay = 2
    while True:
        try:
            mic = sr.Microphone()
            with mic as source:
                recognizer.adjust_for_ambient_noise(source, duration=1)
            return mic
        except Exception as e:
            log(f"(마이크 준비 실패, {delay}초 뒤 재시도) {e!r}")
            time.sleep(delay)
            delay = min(delay * 2, 60)


# ---------------- 메인 루프 ----------------
def main():
    p = argparse.ArgumentParser(description="'링' 호출어 음성 비서")
    p.add_argument("--mode", choices=["terminal", "app", "code"], default="terminal")
    p.add_argument("--wait", type=float, default=3.0, help="앱 실행 후 대기 시간(초)")
    p.add_argument("--workdir", default=os.path.expanduser("~"), help="code 모드 작업 폴더")
    p.add_argument("--permission-mode", default="acceptEdits",
                   help="code 모드 권한: default / acceptEdits / bypassPermissions")
    args = p.parse_args()

    if already_running():
        print("링이 이미 실행 중이에요.")
        return 0

    log(f"시작 (mode={args.mode})")
    recognizer = sr.Recognizer()
    recognizer.dynamic_energy_threshold = True
    print("주변 소음 측정 중...")
    mic = open_microphone(recognizer)

    phrases = Phrases()
    spotter = RingSpotter()
    speaker = SpeakerMeter()
    media_bg = MediaBackground()
    speak("링이 준비됐어요. 링이라고 불러주세요.")
    errors = 0
    dictating, last_dictation = False, 0.0
    unclear_at, pending = 0.0, []  # 못 알아들은 짧은 소리(아마 "링") 시각, 그 뒤에 들린 말들
    while True:
        try:
            raw_audio = listen_audio(recognizer, mic)
            audio = boost(raw_audio)
            errors = 0
            if audio is None:
                continue
            heard_end = time.time()
            clip_sec = len(audio.frame_data) / (audio.sample_rate * audio.sample_width)
            media = speaker.playing(heard_end - clip_sec - 0.5, heard_end)  # 녹음 중 스피커에서 소리가 났는지
            levels = frame_levels(raw_audio) if media else None
            if dictating and time.time() - last_dictation > DICTATE_IDLE_SEC:
                dictating = False
                log(f"(받아쓰기 자동 종료) {DICTATE_IDLE_SEC // 60}분 동안 말이 없었음")
            alts = recognize(recognizer, audio)
            if dictating:  # 받아쓰기 중: 들린 말을 전부 클로드 창에 입력
                if not alts:
                    continue
                phrases.reload()
                text = alts[0]
                log(f"(받아쓰기 들림) {text}")
                if phrases.is_dictate_stop(text):
                    dictating = False
                    beep()
                    speak("받아쓰기 끝낼게요.")
                    continue
                if phrases.classify_alts(alts[:1])[0] != "goodbye":
                    type_to_claude(phrases.strip_wake_word(text))
                    last_dictation = time.time()
                    continue
                dictating = False  # "수고했어" → 받아쓰기도 끝내고 아래에서 창 닫기
            if not alts:
                if media:  # 유튜브 등 스피커 소리 중 → 그 소리보다 크게 부른 경우만 판단
                    loud, why = media_bg.louder(levels)
                    if not loud:
                        media_bg.add(levels)
                        log(f"(스피커 소리 재생 중) {clip_sec:.1f}초 배경 소리로 보고 무시 ({why})")
                        continue
                    log(f"(스피커 소리보다 큼) {why} → 링인지 들어봄")
                if not spotter.heard_ring(audio):  # 구글이 못 알아들은 짧은 "링"
                    if media:  # 링이 아니었던 스피커 소리 → 배경 크기로 기억
                        media_bg.add(levels)
                    if clip_sec <= UNCLEAR_MAX_SEC:
                        unclear_at, pending = time.time(), []  # 묻힌 "링"일 수도 있음
                    continue
                kind, command, heard = "call", "", "(링 전용 인식기)"
            else:
                phrases.reload()  # phrases.json을 고쳤으면 바로 반영
                kind, command, heard = phrases.classify_alts(alts)
            log(f"(들림) {heard}")
            if kind == "goodbye":
                if args.mode != "terminal":
                    continue
                beep()  # "수고했어" → 링이 연 클로드 창 닫기
                if close_terminals():
                    speak(phrases.reply("goodbye"))
                    phrases.learn("goodbye", alts)
                else:
                    speak("닫을 클로드 창이 없어요.")
                continue
            if kind == "dictate" and args.mode == "terminal":
                beep()
                log("(받아쓰기 시작)")
                if not focus_existing_claude():
                    open_terminal()
                speak(phrases.reply("dictate"))
                dictating, last_dictation = True, time.time()
                continue
            if INFER_CALL and kind is None and args.mode == "terminal" and time.time() - unclear_at <= UNCLEAR_WINDOW_SEC:
                # 바로 전에 못 알아들은 짧은 소리 + 지시로 끝나는 말 → "링"이 묻힌 것으로 봄
                pending.append(heard)
                if phrases.is_command(heard):
                    kind, command = "call", " ".join(pending)
                    unclear_at, pending = 0.0, []
                    log(f"(추정 호출) 앞의 못 알아들은 소리를 '링'으로 봄 → {command!r}")
            if kind != "call":
                log("(호출어 아님) 무시")
                phrases.remember_miss(alts)
                if media:  # 유튜브 말소리 등 → 배경 크기로 기억
                    media_bg.add(levels)
                continue
            log(f"(호출됨) 명령={command!r}")

            if args.mode == "terminal":  # "링" → 바로 새 터미널 창 열기
                beep()
                if command.replace(" ", "") in ("종료", "꺼져"):
                    speak("링을 종료할게요.")
                    break
                new_window = any(w in command.replace(" ", "") for w in ("새창", "새로열어", "하나더"))
                if not new_window and focus_existing_claude(command):  # 이미 열려 있으면 그 창으로
                    speak("네." if not command else "네, 넣었어요.")
                else:
                    speak(phrases.reply("call"))
                    open_terminal("" if new_window else command)
                phrases.learn("call", alts, command)
                if not command:  # "링"만 불렀으면 → 이어서 하는 말을 그 창에 쳐 넣음
                    follow = listen_all(recognizer, mic, timeout=FOLLOW_UP_SEC, phrase_limit=15)
                    if follow:
                        phrases.reload()
                        fkind, fcmd, ftext = phrases.classify_alts(follow)
                        log(f"(이어서 들림) {ftext}")
                        if fkind == "dictate":
                            log("(받아쓰기 시작)")
                            speak(phrases.reply("dictate"))
                            dictating, last_dictation = True, time.time()
                        elif fkind == "goodbye":
                            if close_terminals():
                                speak(phrases.reply("goodbye"))
                        elif fkind == "call" and not fcmd:
                            pass  # "링 링"처럼 또 부른 것
                        else:
                            type_to_claude(fcmd if fkind == "call" else follow[0])
                continue

            if not command:  # "링"만 부른 경우 → 명령을 이어서 받음
                beep()
                speak("네?")
                command = listen(recognizer, mic, timeout=6, phrase_limit=15)
                if not command:
                    speak("잘 못 들었어요.")
                    continue

            print(f"(명령) {command}")
            if command.replace(" ", "") in ("종료", "그만", "꺼져", "끝"):
                speak("링을 종료할게요.")
                break

            if args.mode == "app":
                speak("클로드를 열게요.")
                send_to_claude_app(command, args.wait)
            else:
                run_claude_code(command, args.workdir, args.permission_mode)
        except KeyboardInterrupt:
            break
        except Exception as e:
            log(f"(오류) {e!r}")
            errors += 1
            if errors >= 3:  # 마이크 연결이 끊긴 경우(절전 복귀, 장치 변경) → 다시 연결
                log("(마이크 재연결)")
                mic = open_microphone(recognizer)
                errors = 0
            time.sleep(1)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # 창 없이(pythonw) 실행되면 오류가 화면에 안 보이므로 로그에 남김
        import traceback
        log("(치명적 오류)\n" + traceback.format_exc())
        raise
