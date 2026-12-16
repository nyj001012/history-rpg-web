# 이슈 #86 페르소나를 반영한 장면 이미지 계약

설계 지문 `54114b5e214c`, 승인 시나리오 지문 `918df27b577b`. 적용 브랜치는 `feature/86-persona-scene-images`다. 기존 게임 시작과 턴 응답을 확장하고, 생성 상태와 엔딩 기록을 별도 읽기 API로 제공한다.

## HTTP 계약

### 공통 타입

| 타입 | 필드와 제약 |
| --- | --- |
| SceneEntryTurn | 장면에 진입한 확정 턴 번호인 1 이상의 JSON 정수 |
| SceneImagePending | `entry_turn: SceneEntryTurn`, `status: "pending"` |
| SceneImageReady | `entry_turn: SceneEntryTurn`, `status: "ready"`, `image_url: string` |
| SceneImageFallback | `entry_turn: SceneEntryTurn`, `status: "fallback"`, `reason: "limit_reached" \| "generation_failed" \| "unavailable"` |
| SceneImageStatus | 위 세 타입의 `status` 판별 유니언. 다른 상태의 전용 필드는 생략 |
| SceneImageState | `session_id: string`, `scene_image: SceneImageStatus` |
| EndingArchiveItem | `session_id: string`, `chapter_id: string`, `ending_code: string`, `ending_title: string`, `real_history_diff: string \| null`, `ended_at: string`(RFC 3339 UTC), `scene_image: SceneImageStatus \| null` |
| EndingArchiveResponse | `items: EndingArchiveItem[]` |
| NotFound | `detail: "Not Found"` |
| ArchiveUnavailable | `detail: "Ending archive unavailable"` |

`image_url`은 서버가 생성한 같은 출처의 경로 `/api/game/sessions/{session_id}/scene-images/{entry_turn}/content`다. 바이트 위치, 생성 입력 해시와 UUID 외에 저장 내부 식별자 및 자격 증명은 성공 응답에 포함하지 않는다.

| 요청 | 성공 | 오류 및 동작 |
| --- | --- | --- |
| `POST /api/game/start` | 기존 응답에 `scene_entry_turn?: SceneEntryTurn \| null`, `scene_image?: SceneImageStatus \| null` 추가 | 기존 요청과 오류 유지. 새 영속 회차는 턴 1과 이미지 상태를 포함한다. |
| `POST /api/game/turn` | 같은 두 필드와 `ending_scene_entry_turn?: SceneEntryTurn \| null` 추가 | 기존 요청과 오류 유지. 새 영속 회차에서 엔딩 확정 때만 엔딩 장면 번호에 값을 넣는다. 다른 게스트가 소유하는 회차는 기존의 회차 없음 오류와 동일하게 처리한다. |
| `GET /api/game/sessions/{session_id}/scene-images/{entry_turn}` | `200 SceneImageState` | 자격 증명 없음, 소유권 불일치, 회차 또는 장면 진입 없음은 동일한 `404 NotFound`. 1 미만 또는 잘못된 경로 타입은 FastAPI의 기본 `422`. |
| `GET /api/game/sessions/{session_id}/scene-images/{entry_turn}/content` | `200` 검증된 이미지 바이트, `Content-Type: image/png \| image/jpeg \| image/webp` | 앞선 읽기 오류 조건에 더해 상태가 준비 완료가 아니거나 이미지가 없으면 `404 NotFound`. |
| `GET /api/game/endings` | `200 EndingArchiveResponse`, 확정 엔딩을 종료 일시 내림차순과 회차 ID 오름차순으로 정렬 | 유효한 게스트 소유권이 없으면 빈 목록. 메모리 모드에서도 빈 목록. 영속 모드 DB 조회 실패는 `503 ArchiveUnavailable`. |

새 읽기 응답은 `Cache-Control: private, no-store`를 적용한다. 계약상 모든 GET은 조회 전용이며 조회 자체는 작업 등록, 예약과 모델 호출을 하지 않는다. `scene_entry_turn`과 `scene_image.entry_turn`은 새 응답에서 일치한다. 새 턴이 같은 `scene_id`라면 값이 유지된다. 레거시 회차는 이미지 필드의 부재나 null을 허용한다. 메모리 모드 또는 이미지 설정이 없을 때 새 장면은 unavailable 대체 상태를 제공하며 엔딩 저장과 플레이는 계속된다.

서버는 필요한 경우 게임 시작 성공 응답에서 서버 난수로 발행한 `history_rpg_guest` 쿠키를 설정한다. 속성은 `Path=/`, `HttpOnly`, `SameSite=Lax`, `Max-Age=31536000`, HTTPS 운영 환경에서 `Secure`다. 브라우저 요청은 같은 출처 자격 증명을 사용하며 사용자 ID를 보내지 않는다. 쿠키는 검증된 형식의 난수 원문으로 관리하고 SHA-256 해시만 `users.guest_hash`에 보관한다. 기존 익명 회차는 종전 접근 규칙으로 플레이할 수 있으며 현재 접속자의 게스트로 변경하거나 소유자별 이미지와 엔딩 조회에 포함하지 않는다.

## 프런트엔드 계약

- `SceneImageCardProps`는 `sessionId: string`, `entryTurn: number | null`, `initialImage: SceneImageStatus | null`을 받는다. 표시 상태는 pending, ready와 fallback이며 초기 이미지가 없으면 대체 카드를 표시한다. 생성 상태는 접근성 상태 텍스트로 안내하고 `img`에 장면 이미지 대체 텍스트를 제공한다. 이미지 로드 오류는 같은 자리의 대체 카드로 처리한다.
- 채팅은 서버가 확정한 상태에서 `{sessionId, entryTurn}`을 얻는다. 새 키가 적용되면 직전 상태를 폐기하며 각 GET 결과의 두 식별자를 모두 대조한다. AbortController와 현재 키 비교를 함께 사용해 이전 요청의 늦은 성공 및 실패를 무시한다. 현재 키의 pending 동안만 직렬로 약 2초 간격으로 조회한다. 응답 완료 후 다음 타이머를 시작하며 겹치는 요청을 만들지 않는다. 일시 조회 실패 시 다음 조회는 간격을 적용하며, 404는 대체 카드로 전환한다. 다른 키의 응답은 폐기하며 현재 키의 폴링을 이어간다. 준비 완료, 대체, 키 변경 및 언마운트 시 폴링을 중단한다. 생성 상태와 무관하게 서사와 선택지, 행동 입력을 렌더링한다.
- `EndingArchive`는 서버의 `EndingArchiveResponse`를 빈 상태, 조회 실패와 함께 구분해 렌더링한다. 각 기록의 `session_id`와 `scene_image.entry_turn`으로 위 계약을 사용한다. 종료 직후에도 읽을 수 있고, 준비된 기록은 초기 상태 그대로 표시한다. 대기 기록만 이미지 상태를 조회한다. 이전 기록의 응답으로 다른 기록을 변경하지 않는다.

## 백엔드 도메인과 저장 계약

### 값과 집합체

- `SceneEntryKey(session_id: str, entry_turn: int)`는 값 객체다. 회차 ID는 기존 ID 형식이며 진입 턴은 정수다.
- `PersonaAttribute(key: str, value: str)`, `AppearanceSnapshot(attributes: tuple[PersonaAttribute, ...])`는 불변이다. 사용자에게서 확정된 페르소나의 동적 속성 구조를 보존하며 시각적 해석을 고정한다. 별도로 외형 모델을 호출하지 않는다.
- `SceneImageInput(chapter_id: str, era: str, place: str, scene_id: int, narrative: str, persona: tuple[PersonaAttribute, ...], appearance: AppearanceSnapshot)`은 장면 진입 시 확정된 값 객체다. 장면 번호는 기존 1~10 범위를 유지한다. 장면 지시와 사용자 유래 값은 분리하고 시대에 맞는 복식, 건축, 소품 및 현재 상황을 전달한다.
- `Playthrough`는 이미지 작업을 소유하는 집합체 루트다. 내부 엔터티 `SceneImageJob(key, input, status, claim, image_id, failure)`의 상태는 `queued | claimed | ready | fallback`이다. `queued`와 `claimed`는 HTTP pending이다. `claim`은 토큰, 만료 일시, 생성 모델, 프롬프트 버전, 입력 해시 및 선택적 참조 이미지 ID를 보존한다. `ready`는 owner 범위의 image ID, fallback은 공개 실패 사유를 가진다.
- `StoredSceneImage(id: str, owner_id: str, input_hash: str, content_hash: str, media_type: ImageMediaType, data: bytes)`는 준비된 이미지 집합체다. `EndingRecord`는 기존 `clear_endings`의 기록으로 `session_id`, 기존 엔딩 정보와 선택적 `user_id` 및 `ending_scene_entry_turn`을 유지한다. 신규 게스트 기록의 `user_id`는 소유한 회차에서 서버가 설정하며, 기존 `cleared_at`을 HTTP의 `ended_at`으로 변환한다. 엔딩 상태 조인은 해당 회차와 진입 키로만 한다.
- 회차의 이미지 필드는 `playthroughs.scene_images`에 둔다. `appearance`, `current_entry_turn`, `first_ready_image_id`, `reserved_requests`, `next_work_at`, `jobs`를 가진다. `jobs`는 문자열로 직렬화한 양의 진입 턴을 문서 키로 삼고 작업을 값으로 보관한다. 턴 확정과 작업 등록은 동일한 회차 갱신에 포함한다. 작업 실행기와 턴 확정자는 각자 소유한 필드를 조건부 갱신하고 작업 상태를 포함한 회차 문서 전체를 치환하지 않는다.
- `scene_images` 별도 컬렉션은 StoredSceneImage를 담는다. `(owner_id, input_hash)`에 유일 인덱스를 둔다. `playthroughs.scene_images.next_work_at`에 날짜 필드만 포함하는 부분 인덱스를 두고 대기 작업 또는 선점 만료를 조회한다. `clear_endings`는 `(user_id, cleared_at DESC, playthrough_id ASC)`의 부분 인덱스로 소유자별 정렬을 지원한다. 기존 문서 없는 선택 필드는 기본값으로 읽고 일괄 보강하지 않는다.

### 도메인 및 애플리케이션 인터페이스

| 소유 | 함수 시그니처와 결과 |
| --- | --- |
| Playthrough | `confirm_scene(turn: int, scene_id: int, image_input: SceneImageInput) -> SceneEntryKey`. 처음 또는 번호가 바뀔 때 새 진입을 만들며 같은 장면은 기존 키를 반환한다. 엔딩은 확정 시점의 키를 가리킨다. |
| Playthrough | `claim_scene(key: SceneEntryKey, claim: SceneImageClaim, limit: int) -> ClaimOutcome`. 앞선 작업, 토큰, 참조와 한도 조건을 확인하고 claimed 예약 또는 terminal fallback으로 전이한다. |
| Playthrough | `link_ready_image(key: SceneEntryKey, image_id: str, claim_token: str \| None) -> bool`, `mark_scene_fallback(key: SceneEntryKey, reason: FallbackReason, claim_token: str \| None) -> bool`. 준비 완료 연결 시 첫 참조를 한 번만 고정한다. claim 없는 ready 연결은 queued 캐시 재사용에만 허용한다. |
| PlaythroughRepository | `next_scene_work(now: datetime) -> SceneWork \| None`, `claim_scene(work: SceneWork, claim: SceneImageClaim, limit: int) -> ClaimOutcome`, `complete_scene(work: SceneWork, result: SceneCompletion) -> bool`. 조건부 쓰기로 읽은 회차, 작업 상태와 토큰을 확인한다. 화면용 `get_scene_image(owner_id: str, key: SceneEntryKey) -> SceneImageJob \| None`은 메타데이터만 반환한다. |
| SceneImageRepository | `find_ready(owner_id: str, input_hash: str) -> StoredImageRef \| None`, `load_image(owner_id: str, image_id: str) -> StoredSceneImage \| None`, `save_image(image: StoredSceneImage) -> StoredImageRef`. 완료된 이미지 참조는 바이트를 포함하지 않는다. 유일 키 경쟁에서는 저장된 유효 이미지를 참조한다. |
| SceneImageGenerator | `generate(request: SceneImageGenerationRequest) -> GeneratedImage`. 입력은 확정 장면, 모델 및 프롬프트 버전, 선택적 참조 바이트와 MIME 타입이며 출력은 바이트와 MIME 타입이다. 실패는 어댑터 예외로 분류하고 공개 응답에 전송 오류를 전달하지 않는다. |
| GuestRepository | `find_guest(guest_hash: str) -> GuestOwner \| None`, `create_guest(guest_hash: str) -> GuestOwner`. GuestOwner는 영속 소유자 ID만 노출한다. |
| EndingRepository | `list_committed(owner_id: str) -> tuple[EndingRecord, ...]`. 소유자와 회차 확정 엔딩을 함께 확인해 보상 삭제 전 레코드를 반환하지 않는다. |
| 애플리케이션 | `process_next_scene(now: datetime) -> bool`, `read_scene_status(owner_id: str, key: SceneEntryKey) -> SceneImageState \| None`, `read_scene_content(owner_id: str, key: SceneEntryKey) -> StoredSceneImage \| None`, `list_endings(owner_id: str) -> EndingArchiveResponse`. 각 저장소, 도메인 전이 및 생성 어댑터를 조율한다. |

`SceneWork`는 소유자, 작업 키, 작업 입력, 현재 참조 및 선점 메타데이터를 포함한다. `ClaimOutcome`은 claimed, limit_reached, conflict 판별 값이다. `SceneCompletion`은 ready(image_id) 또는 fallback(reason)의 판별 값이다. `StoredImageRef`는 image ID, 콘텐츠 해시, MIME 타입을 포함한다. 도메인 식별자는 기존 회차, 사용자 저장소 타입으로 변환하되 JSON 소유자 ID는 전송하지 않는다.

### 처리, 한도 및 캐시

1. 등록은 확정 턴 쓰기의 일부다. 실행기는 미확정 로그와 엔딩을 소비하지 않는다. 가장 오래된 미완료 장면부터 회차당 한 건을 선점하며 이미지 호출 중 게임 잠금은 보유하지 않는다.
2. 캐시 입력은 챕터 ID, 시대와 장소, 장면 번호, 확정 서사, 실제 프롬프트에 들어간 페르소나와 고정 외형, 참조 콘텐츠 해시 또는 null, 모델 및 프롬프트 버전이다. JSON은 UTF-8, 객체 키 정렬, 압축 구분자로 직렬화해 SHA-256 값을 얻는다. 사용자 의미와 나열 순서를 바꾸는 정규화는 하지 않는다. 회차 ID, 턴 번호와 무관한 스탯은 제외한다.
3. 소유자와 조건에 맞는 완성 이미지를 먼저 확인한다. 캐시 적중은 한도를 사용하지 않고 같은 회차 첫 참조가 아직 없다면 해당 결과를 첫 참조로 설정한다. 이후 장면은 같은 스냅샷과 사용 가능한 첫 이미지 바이트를 전달한다.
4. 캐시 미스만 현재 참조가 바뀌지 않았고 선점 가능할 때 한도를 원자 예약한다. `SCENE_IMAGE_REQUEST_LIMIT` 기본값은 3, `SCENE_IMAGE_MODEL` 기본 후보는 `gemini-3.1-flash-image`, `SCENE_IMAGE_TIMEOUT_SECONDS` 초기값은 60이고 `GEMINI_API_KEY`를 사용한다. 모델 호출은 예약당 최대 1회다. 선점 만료 시간은 예약 시점에서 모델 시간 제한과 저장 여유 30초를 합산한다. 예약을 롤백하거나 모델 호출을 자동 재시도하지 않는다.
5. 허용 포맷과 실제 컨테이너 및 최대 4 MiB 조건을 충족하는 이미지 바이트만 저장한다. 메타데이터와 엔딩 목록에는 바이너리를 조회하지 않는다. 만료된 선점은 저장된 동일 조건의 유효 이미지가 있으면 공급자 재호출 없이 연결하고, 없으면 생성 실패로 종료한다. 원래 선점자의 늦은 결과는 만료 토큰으로 화면 상태를 변경할 수 없다. 만료 직후 준비 완료 결과가 저장되더라도 해당 작업의 종결 상태 및 현재 장면 포인터는 변경하지 않는다.

## QA 검증 인계

- HTTP 명세는 구현 후 FastAPI OpenAPI JSON의 상태 코드, 미디어 타입, 기본 오류, 판별 유니언과 기존 성공 필드 보존을 확인한다. TestClient의 게스트 A/B 및 쿠키 미포함 조회로 소유권과 읽기 전용 전이를 검증한다.
- 가짜 이미지 생성기로 챕터 시작 및 장면 전환 프롬프트, 동일 장면의 변화된 서사 무시, 이전 장면 재진입, 첫 이미지 참조, 실패와 한도, 유사 비동기 호출 순서를 검증한다.
- 실제 MongoDB에서 동시 선점, 회차 예약 한도, 프로세스 종료 및 재개, 결과 저장 후 완료 기록 전 장애, 소유자 분리와 완료 이미지 재사용, 엔딩 조회의 작업 상태 연결을 확인한다.
- 브라우저에서는 생성 대기 중 다음 행동, 이전 응답 차단, 회차별 대체와 이미지 로드 실패, 종료 후 지연 완료 및 다시 열기, 레거시 응답을 검증한다.
