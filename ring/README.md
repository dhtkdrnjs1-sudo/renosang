# 링 (Ring) 음성 비서 — Windows용

"링"이라고 부르면 Claude 앱이 켜지고, 말한 명령을 Claude에 전달합니다.

## 준비물
1. **Python 3.9~3.13**: https://www.python.org/downloads/
   - 설치 첫 화면에서 **"Add python.exe to PATH" 체크** 필수
2. **Claude 데스크톱 앱**: https://claude.ai/download (로그인까지 해두기)
3. 마이크

## 설치 & 실행 (더블클릭)
| 파일 | 역할 |
|---|---|
| `install.bat` | 필요한 패키지 설치 (처음 한 번) |
| `start_ring.bat` | 링 실행 (창이 보이는 상태, 테스트용) |
| `setup_autostart.bat` | 윈도우 켤 때 링이 **창 없이 자동 실행**되도록 등록 |
| `remove_autostart.bat` | 자동 실행 해제 |

## 사용법 (기본: 터미널 모드)
- **"링"** → (삐, "네, 클로드 열게요") → **새 터미널 창**에 Claude Code가 열리고 맨 앞으로 나옴
- **"링, 오늘 할 일 정리해줘"** → 위와 같이 열리면서 말한 내용이 첫 질문으로 전달됨
- **"수고했어"** → 링이 열었던 Claude 창이 종료됨 (링은 계속 대기하므로 다시 "링"으로 열 수 있음)
- **"링, 종료"** → 링 프로그램 자체를 끝내기
- 동작 기록은 `ring.log`에 남습니다 (들린 말, 호출 여부, 음성 인식 서버 오류, 창 표시 결과)

## 데스크톱 앱 모드
`start_ring.bat --mode app` 으로 실행하면 Claude 데스크톱 앱을 엽니다.
- **"링, 오늘 할 일 정리해줘"** → Claude 앱이 앞으로 나오고 새 대화(Ctrl+N)에 명령이 전송됨
- **"링"** → (삐, "네?") → **"이메일 초안 써줘"**

## Claude Code 모드 (실제 작업 실행)
앱에 질문하는 대신, Claude가 내 PC에서 파일 수정·명령 실행을 직접 하게 하려면:
```
npm install -g @anthropic-ai/claude-code
start_ring.bat --mode code --workdir C:\Users\내이름\Documents
```
- `--permission-mode bypassPermissions`를 주면 확인 없이 모든 작업을 실행하니 주의하세요.

## 문제 해결
- **마이크가 안 잡힘**: 설정 → 개인 정보 및 보안 → 마이크 → "데스크톱 앱이 마이크에 액세스하도록 허용" 켜기
- **앱은 열리는데 입력이 안 됨**: `start_ring.bat --wait 6` 처럼 대기 시간 늘리기
- **음성 안내가 영어 목소리**: 설정 → 시간 및 언어 → 음성 → 한국어 음성 추가
- **"링"을 잘 못 알아들음**: `ring_assistant.py`의 `WAKE_WORDS` 목록에 인식되는 단어(예: "린") 추가
- 음성 인식은 Google 무료 음성 인식을 사용하므로 인터넷 연결이 필요합니다.
