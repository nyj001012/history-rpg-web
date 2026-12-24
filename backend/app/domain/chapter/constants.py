from .config import ChapterConfig
from .story_arc import REVOLUTION_MAX_TURN, REVOLUTION_OPENING_DATE


CHAPTERS = {
    "ch1_revolution": ChapterConfig(
        chapter_id="ch1_revolution",
        max_turn=REVOLUTION_MAX_TURN,
        opening=(
            "1789년 5월 4일 저녁, 파리의 빵집 앞에 아직 줄이 남아 있습니다. "
            "내일 베르사유에서 삼부회가 열린다는 소식이 퍼졌지만, "
            "사람들은 회의에서 누구의 목소리를 들어 줄지 알 수 없습니다. "
            "이웃들이 빵값과 일감을 걱정하며 저마다 들은 소문을 나눕니다."
        ),
        choices=("빵집 앞 사람들의 사정을 듣는다", "삼부회 소식을 확인하러 인쇄소에 들른다",
                 "이웃과 함께 구역 대표에게 전할 요구를 정리한다"),
        opening_date=REVOLUTION_OPENING_DATE,
        image_era="프랑스 혁명기, 1789년",
        image_place="프랑스 파리",
        image_style_id="stained-glass",
        image_rules=(
            "18세기 말 파리의 모직과 리넨 복식, 삼각모와 보닛을 신분에 맞게 사용한다.",
            "바스티유 성벽과 파리의 석조 가옥은 당시 모습으로 묘사한다.",
            "나무 수레, 손으로 인쇄한 전단, 철제 도구 등 시대에 맞는 소품을 사용한다.",
        ),
    ),
}
