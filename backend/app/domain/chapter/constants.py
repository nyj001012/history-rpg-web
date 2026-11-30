from .config import ChapterConfig


CHAPTERS = {
    "ch1_revolution": ChapterConfig(
        chapter_id="ch1_revolution",
        opening=(
            "1789년 파리, 바스티유 앞에서 군중이 모여듭니다. "
            "성문을 지키는 병사와 군중 대표가 마주 선 사이로 작은 쪽지가 당신 발밑에 떨어집니다."
        ),
        choices=("쪽지를 살핀다", "군중 대표에게 말을 건다", "한 걸음 물러서서 상황을 지켜본다"),
    ),
}
