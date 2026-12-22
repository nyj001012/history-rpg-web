# MongoDB 변경 관리

Liquibase Community CLI 5.0.3, MongoDB 확장 5.0.3, MongoDB Java Driver 5.7.0을 사용한다. CLI와 MongoDB 확장 5.0.3의 라이선스는 FSL-1.1-ALv2이며 Java Driver는 Apache-2.0이다. CLI와 확장은 [Liquibase](https://github.com/liquibase/liquibase/tree/v5.0.3)와 [MongoDB 확장](https://github.com/liquibase/liquibase-mongodb/tree/v5.0.3)의 해당 릴리스에서 라이선스 원문을 확인할 수 있다.

`changelog/db.changelog.xml`은 적용 순서를 관리하는 루트다. 신규 컬렉션, 인덱스, validator, backfill은 각 changeset으로 추가한다. 적용 이력과 잠금은 대상 DB의 `DATABASECHANGELOG`, `DATABASECHANGELOGLOCK`에 보관한다. 이번 도입에는 게임 데이터 changeset이 없다. 기존 인덱스는 FastAPI의 `ensure_indexes()`가 계속 관리하며 #96 처리 이력은 다시 적용하지 않는다.

## Docker Compose

`LIQUIBASE_COMMAND_URL`을 로컬 환경에 설정한다. Compose 안에서 MongoDB 호스트는 `mongodb:27017`이다. URI에 대상 DB와 인증 DB를 지정하고 비밀번호의 URI 특수문자는 인코딩한다. 운영 자격 증명은 로컬 파일이나 이미지에 넣지 않는다.

```sh
docker compose up -d mongodb redis
docker compose run --rm liquibase validate
docker compose run --rm liquibase status --verbose
docker compose run --rm liquibase update
```

`liquibase`는 `migration` 프로필의 일회성 서비스다. Compose가 MongoDB의 healthcheck 통과를 기다린다. FastAPI는 Compose 외부에서 실행하므로, 적용이 필요한 릴리스에서는 `update` 완료 후 FastAPI를 시작하거나 갱신한다. CI는 별도 MongoDB 8 standalone과 `tests/db.changelog-smoke.xml`로 최초 및 반복 적용, 이력, 롤백, 재적용을 검사한다. 테스트 changelog는 운영 이미지에 포함되지 않는다.

MongoDB 8.0.12 standalone에서 CLI를, MongoDB 8.3.18 standalone에서 Windows Docker Compose와 인증 연결을 검증했다. 두 환경에서 최초 적용, 중복 적용 방지, 롤백과 재적용이 통과했다.

## K3s

현재 저장소의 배포 단계는 placeholder다. 운영 GitOps에 연동할 때는 changelog를 담은 migration 이미지를 digest로 고정하고 릴리스당 Kubernetes Job 하나에서 `update`를 실행한다. Job에 DB 접속용 Secret을 `LIQUIBASE_COMMAND_URL`로 주입한다. MongoDB와 Secret이 앱보다 먼저 준비돼 있다면 Argo CD `PreSync`에서 기본 배포를 차단할 수 있다. 같은 Application에서 MongoDB와 Secret을 처음 생성한다면 Sync wave를 사용해 MongoDB 및 Secret, migration Job, FastAPI 순으로 적용한다. GitOps에서 실제 리소스의 관리 위치와 준비 상태를 확인한 뒤 연결한다.

Job에는 `restartPolicy: Never`, 제한된 실행 시간과 재시도 횟수, `automountServiceAccountToken: false`를 설정한다. Job 실패 시 새 앱 롤아웃을 중지하고 기존 앱과 DB 상태를 확인한다. 실행 중인 이전 앱과 호환되는 changeset부터 적용한다. migration 계정 권한은 대상 DB와 해당 changeset에 필요한 MongoDB 명령으로 제한한다.

## 실패와 복구

MongoDB standalone에서 여러 변경의 일괄 원자성을 가정하지 않는다. 실행이 실패하면 실제 변경 상태와 `DATABASECHANGELOG`를 확인한 뒤 부분 적용을 정리하거나 안전한 changeset을 재실행한다. 잠금이 남으면 실행 중인 프로세스가 없는지 확인한 다음에만 `release-locks`를 실행한다.

가역 변경은 명시적인 rollback과 격리 검증을 함께 추가한다. 비가역 backfill은 복원 계획을 별도로 준비한다. 앱 롤백과 DB 롤백은 각각 검토한다. 기본 복구는 검증된 후속 changeset의 전진 적용이다.

- [MongoDB 확장과 변경 종류](https://github.com/liquibase/liquibase-mongodb)
- [Docker Compose 프로필](https://docs.docker.com/compose/how-tos/profiles/)
- [Argo CD 단계와 Sync wave](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-waves/)
