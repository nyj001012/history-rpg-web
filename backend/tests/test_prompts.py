import subprocess
import sys
from pathlib import Path

import pytest


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"
GM_PROMPT_PATH = REPOSITORY_ROOT / "prompts" / "gm" / "system.md"


@pytest.mark.parametrize("cwd", [REPOSITORY_ROOT, BACKEND_ROOT], ids=["root", "backend"])
def test_loads_default_gm_prompt_from_each_working_directory(cwd):
    script = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from app.infrastructure.gemini_prompts import (
    GM_SYSTEM_INSTRUCTION,
    load_gm_system_instruction,
)

expected = Path(sys.argv[2]).read_text(encoding="utf-8").strip()
assert expected
assert load_gm_system_instruction() == expected
assert GM_SYSTEM_INSTRUCTION == expected
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(BACKEND_ROOT), str(GM_PROMPT_PATH)],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_loads_utf8_prompt_and_strips_surrounding_whitespace(tmp_path):
    from app.infrastructure.gemini_prompts import load_gm_system_instruction

    path = tmp_path / "prompt.md"
    content = "게임 마스터 지시\n\n선택지를 생성한다."
    path.write_text(f" \n{content}\n\t ", encoding="utf-8")

    assert load_gm_system_instruction(path) == content


def test_missing_gm_prompt_raises_file_not_found(tmp_path):
    from app.infrastructure.gemini_prompts import load_gm_system_instruction

    with pytest.raises(FileNotFoundError):
        load_gm_system_instruction(tmp_path / "missing.md")


@pytest.mark.parametrize("content", ["", " \n\t "], ids=["empty", "whitespace"])
def test_blank_gm_prompt_raises_value_error(tmp_path, content):
    from app.infrastructure.gemini_prompts import load_gm_system_instruction

    path = tmp_path / "blank.md"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError):
        load_gm_system_instruction(path)


def test_opening_limits_inference_to_player_input():
    from app.infrastructure.gemini_prompts import OPENING_SYSTEM_INSTRUCTION

    prompt = OPENING_SYSTEM_INSTRUCTION
    assert "하루 벌어 하루 먹고 사는 파리의 하층 노동자" in prompt
    assert "당일 식량과 주거비를 걱정해야 하는 극빈층" in prompt
    assert "비밀은 사용자가 명시한 경우에만" in prompt
    assert "숨겨 둔 돈을 꺼내는 선택지를 만들면 안 됩니다" in prompt
    assert "persona_input이 null인 무작위 생성에는 이 근거 검사를 적용하지 마세요" in prompt
