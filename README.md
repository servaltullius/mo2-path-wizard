# mo2-path-wizard

MO2(Mod Organizer 2) 모드팩(특히 Stock Game 구성)에서 **깨진 경로/실행 파일(Executables) 설정을 자동/반자동으로 복구**하는 Windows 전용 패처입니다.

## 하는 일

- `ModOrganizer.ini`의 경로를 새 위치에 맞게 갱신
  - `base_directory`, `gamePath`, `[customExecutables]`의 `binary/workingDirectory/arguments`
  - `[Settings]`의 `download_directory`, `mod_directory`, `cache_directory`, `profiles_directory`, `overwrite_directory`(`%BASE_DIR%` 값은 그대로 둠)
  - `[recentDirectories]`, `[Plugins]`에 저장된 경로
- **옛 위치 자동 추론**: INI·설정 파일에 남은 옛 경로의 뒷부분(예: `mods\SKSE\...`, `Stock Game\Data`)이 새 모드팩 아래에 실제로 있는지 보고, 모드팩이 어디서 어디로 옮겨졌는지 알아냅니다. `base_directory`가 없는 포터블 모드팩도 처리합니다.
  - 옛 폴더와 그 안의 파일이 아직 있으면(모드팩 밖의 툴 폴더 등) 일부러 쓰는 경로일 수 있어 바꾸지 않습니다.
  - 디스크에 따로 있는 다른 모드팩의 경로는 바꾸지 않고 알려 줍니다. 이 모드팩을 복사하거나 옮기기 전의 폴더인지 구분할 수 없으면 GUI가 `이 모드팩이 원래 있던 폴더인가요?`라고 묻습니다. 맞으면 `여기서 옮겼습니다`를 누르고, 아니면 그대로 두세요(CLI: `--original "원래 폴더"`).
  - 이름이 비슷한 다른 폴더(`D:\Pack`와 `D:\Pack - Outputs`)는 구분합니다.
- **툴 설정 파일 갱신**(기본 켜짐): DynDOLOD 프리셋, BodySlide `Config.xml`, Synthesis, BethINI, PGPatcher, SSE-AT, zEdit, CAO, Pandora, ESLifier 설정에 남은 옛 경로를 고칩니다.
  - 쓸 수 없는 파일(읽기 전용, 다른 프로그램이 사용 중)이 있으면 아무것도 바꾸지 않고 알려 줍니다.
  - 각 파일 옆에 `.bak` 백업을 만들고, 툴이 실행할 때마다 다시 만드는 출력물(DynDOLOD Export, xLODGen 지형 스크립트, 로그)은 건드리지 않습니다.
  - 다른 모드팩을 가리키는 경로(예: zEdit의 다른 프로필)는 바꾸지 않습니다. SSE-AT처럼 API 키가 든 파일은 내용을 출력하지 않습니다.
  - 끄려면 `--no-external-configs`(GUI: `설정`의 `툴 설정 파일도 고치기`를 끔)
- **MO2 실행 중 감지**: 같은 모드팩의 MO2가 켜져 있으면 적용하지 않습니다(MO2가 종료할 때 INI를 덮어쓰기 때문). 강제로 적용하려면 `--force`(GUI: `켜 둔 채 고치기`).
- 적용 후에도 실행 파일이 없는 실행 항목을 알려 줍니다.
- (옵션) xEdit/DynDOLOD/xLODGen/Pandora 등 일부 툴의 **권장 arguments 템플릿**을 적용
  - 실행 파일 이름(`SSEEdit.exe`, `xEdit64.exe`, `DynDOLODx64.exe` 등)으로 대상을 판정하며, 게임 실행 파일과 zEdit에는 적용하지 않습니다.
  - 기본은 arguments가 비어 있는 항목에만 적용합니다. 이미 있는 arguments까지 바꾸려면 `--overwrite-args`(GUI: `설정`의 `권장 실행 인자`를 `모두 권장값으로 바꾸기`로)를 켭니다.
- 적용 전 `.bak` 백업 + `--dry-run` 미리보기(diff) 지원
- GUI의 `기록`에서 현재 감지된 경로와 `[customExecutables]` 실행 파일 목록 확인
- Pandora/Nemesis 실행 항목은 현재 INI 상태를 보고 자동 판단

## 사용법(개발/실행)

Python 3.10+ 환경에서:

```bash
# (추천) 모드팩 루트만 지정하면 자동 감지
python -m mo2_path_wizard --root "D:\\Modlist" --dry-run
python -m mo2_path_wizard --root "D:\\Modlist"
python -m mo2_path_wizard.gui
```

GUI를 켜면 이 PC의 모드팩을 찾아 고칠 곳이 있는지 함께 보여 줍니다. 여기까지는 어떤 파일도 바뀌지 않습니다.

1. 목록에서 모드팩을 누릅니다. 무엇이 옛 위치를 가리키는지, 어떤 경로로 바뀌는지 나옵니다. 줄을 누르면 항목마다 전과 후의 경로를 볼 수 있습니다.
2. `N곳 고치기`를 누릅니다. 화면에 나온 내용만 고칩니다.
3. `MO2 켜기`로 확인합니다. 마음에 들지 않으면 `되돌리기`를 누릅니다.

목록에 없으면 모드팩 폴더를 창에 끌어다 놓거나 `폴더 고르기`로 고르세요. 네트워크 드라이브와 이동식 드라이브, 깊은 폴더 안은 자동으로 찾지 않습니다. `mods`처럼 모드팩 안쪽의 폴더나 모드팩을 담은 윗폴더를 골라도 되고, 복사한 폴더 경로를 Ctrl+V로 붙여 넣어도 됩니다. 모드팩 폴더 안에 exe를 두고 켜면 바로 검사합니다.

`되돌리기`는 창을 닫기 전까지 쓸 수 있습니다. 창을 닫은 뒤에는 `.bak` 파일로 복원하세요.
경로를 직접 정하거나 고칠 범위를 바꾸려면 `설정`을 여세요. `기록`에는 `ModOrganizer.ini`와 툴 설정 파일에서 바뀌는 줄이 모두 나옵니다. SSE-AT처럼 API 키가 든 파일은 바뀌는 줄 수만 나옵니다.

| 키 | 하는 일 |
|---|---|
| F5 | 다시 검사 |
| Esc | 뒤로 |
| Ctrl+O | 폴더 고르기 |
| Ctrl+V | 복사한 경로의 모드팩 열기 |

### 누락된 Executables 자동 추가

`[customExecutables]`에 없으면 아래 툴들을 **찾아서 자동으로 추가**합니다(경로는 `--tool-root`/모드팩 `mods/`에서 탐지).

- xEdit(SSEEdit/SSEEdit64/xEdit), Quick Auto Clean, DynDOLOD(TexGen/DynDOLOD), xLODGen, Synthesis
- Nemesis, Pandora, PGPatcher(옛 이름 ParallaxGen 포함)
- BodySlide / Outfit Studio, LOOT, BethINI, zEdit, SSE-AT, Dynamic Interface Patcher, Cathedral Assets Optimizer
- Explore Virtual Folder(모드팩 루트의 `explorer++`)

```bash
python -m mo2_path_wizard --root "D:\\Modlist" --auto-add-missing --dry-run
```

Pandora/Nemesis는 기본적으로 현재 INI 상태를 보고 자동 판단합니다.

- Pandora가 이미 등록되어 있으면 Nemesis 자동 추가를 제외합니다.
- Pandora가 이미 등록되어 있으면 권장 arguments 적용(GUI: `권장 실행 인자`를 `비어 있을 때만 넣기`로)이 켜져 있어도 Pandora arguments를 다시 만들지 않습니다.
- Nemesis가 이미 등록되어 있으면 Pandora 자동 추가를 제외합니다.

특수한 구성에서 자동 판단을 끄려면:

```bash
python -m mo2_path_wizard --root "D:\\Modlist" --auto-add-missing --no-behavior-engine-auto-detect --dry-run
```

Pandora를 수동으로 강제 제외하려면:

```bash
python -m mo2_path_wizard --root "D:\\Modlist" --auto-add-missing --skip-pandora --dry-run
```

Nemesis를 수동으로 강제 제외하려면:

```bash
python -m mo2_path_wizard --root "D:\\Modlist" --auto-add-missing --skip-nemesis --dry-run
```

### arguments 오버라이드(JSON)

`title -> arguments 템플릿`을 JSON으로 지정할 수 있습니다(키는 Executables의 `title`). GUI에서는 `설정`의 `실행 인자 파일`에서 고르며, 지금 보고 있는 모드팩에만 씁니다. 여기에 적은 항목은 `권장 실행 인자`를 `바꾸지 않기`로 두어도 바뀝니다.

```json
{
  "Edit": "-D:\"{data}\" -l:korean",
  "TexGen": "-d:\"{data}\" -sse",
  "DynDOLOD": "-d:\"{data}\" -sse",
  "Pandora Behaviour Engine+": "--tesv:\"{game}\" -o:\"{mods}\\\\Pandora Output\""
}
```

```bash
python -m mo2_path_wizard --root "D:\\Modlist" --args-json ".\\args.json" --dry-run
```

## Windows 단일 exe 빌드(PyInstaller)

Windows PowerShell에서(권장: venv):

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -U pip
pip install -e . pyinstaller
.\build_windows.ps1
```

생성물: `dist\mo2-path-wizard-gui.exe` (또는 `dist\mo2-path-wizard.exe`)

## 주의

- MO2는 종료한 상태에서 실행하는 것을 권장합니다(실행 중이면 종료 시 설정이 다시 저장될 수 있음).
