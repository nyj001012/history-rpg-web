FROM liquibase/liquibase:5.0.3

WORKDIR /liquibase

RUN lpm update && lpm add liquibase-mongodb@5.0.3 --global

# The LPM mongodb package does not provide the driver's required 5.7.0 release.
ADD --chmod=644 https://repo.maven.apache.org/maven2/org/mongodb/mongodb-driver-sync/5.7.0/mongodb-driver-sync-5.7.0.jar /liquibase/lib/
ADD --chmod=644 https://repo.maven.apache.org/maven2/org/mongodb/mongodb-driver-core/5.7.0/mongodb-driver-core-5.7.0.jar /liquibase/lib/
ADD --chmod=644 https://repo.maven.apache.org/maven2/org/mongodb/bson/5.7.0/bson-5.7.0.jar /liquibase/lib/

COPY changelog/ /liquibase/changelog/
ENV LIQUIBASE_SEARCH_PATH=/liquibase
ENV LIQUIBASE_COMMAND_CHANGELOG_FILE=changelog/db.changelog.xml
