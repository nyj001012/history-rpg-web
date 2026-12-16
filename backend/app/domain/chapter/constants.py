from .config import ChapterConfig


CHAPTERS = {
    "ch1_revolution": ChapterConfig(
        chapter_id="ch1_revolution",
        opening=(
            "1789년 파리, 바스티유 앞에서 군중이 모여듭니다. "
            "성문을 지키는 병사와 군중 대표가 마주 선 사이로 작은 쪽지가 당신 발밑에 떨어집니다."
        ),
        choices=("쪽지를 살핀다", "군중 대표에게 말을 건다", "한 걸음 물러서서 상황을 지켜본다"),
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
