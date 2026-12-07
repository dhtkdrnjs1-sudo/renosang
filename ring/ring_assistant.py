# -*- coding: utf-8 -*-
"""
링 (Ring) 음성 비서
- 마이크로 계속 듣다가 "링"이라고 부르면 Claude 앱을 켜고 명령을 전달합니다.
- 사용 예) "링, 오늘 일정 정리해줘"  또는  "링" → (삐) → "이메일 초안 써줘"

모드:
  app  : Claude 데스크톱 앱을 열고 명령을 입력창에 붙여넣어 전송 (기본값)
  code : Claude Code CLI(`claude -p`)로 명령을 실행하고 결과를 읽어줌
"""
import argparse
import os
import platform
import shutil
import subprocess
import sys
import time

import speech_recognition as sr

WAKE_WORDS = ["링", "ring", "링아", "링야", "링링"]
LANG = "ko-KR"
SYSTEM = platform.system()  # "Windows", "Darwin"(macOS), "Linux"


# ---------------- 음성 출력 ----------------
def speak(text: str):
    print(f"[링] {text}")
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
def listen(recognizer, mic, timeout=None, phrase_limit=8):
    with mic as source:
        try:
            audio = recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_limit)
        except sr.WaitTimeoutError:
            return ""
    try:
        return recognizer.recognize_google(audio, language=LANG).strip()
    except (sr.UnknownValueError, sr.RequestError):
        return ""


def split_wake_word(text: str):
    """문장이 호출어로 시작하면 (True, 나머지 명령) 반환."""
    t = text.strip()
    low = t.lower()
    for w in sorted(WAKE_WORDS, key=len, reverse=True):
        if low.startswith(w):
            rest = t[len(w):].lstrip(" ,.!?~")
            return True, rest
    return False, ""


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


# ---------------- 메인 루프 ----------------
def main():
    p = argparse.ArgumentParser(description="'링' 호출어 음성 비서")
    p.add_argument("--mode", choices=["app", "code"], default="app")
    p.add_argument("--wait", type=float, default=3.0, help="앱 실행 후 대기 시간(초)")
    p.add_argument("--workdir", default=os.path.expanduser("~"), help="code 모드 작업 폴더")
    p.add_argument("--permission-mode", default="acceptEdits",
                   help="code 모드 권한: default / acceptEdits / bypassPermissions")
    args = p.parse_args()

    recognizer = sr.Recognizer()
    recognizer.dynamic_energy_threshold = True
    mic = sr.Microphone()
    with mic as source:
        print("주변 소음 측정 중...")
        recognizer.adjust_for_ambient_noise(source, duration=1)

    speak("링이 준비됐어요. 링이라고 불러주세요.")
    while True:
        try:
            heard = listen(recognizer, mic)
            if not heard:
                continue
            print(f"(들림) {heard}")
            woke, command = split_wake_word(heard)
            if not woke:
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


if __name__ == "__main__":
    sys.exit(main())
