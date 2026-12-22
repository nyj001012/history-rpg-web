FROM liquibase/liquibase:5.0.3@sha256:dfe136c26d39088d87d1bd27f833d6ac5b738a180d7c960b065c7be525725d01

WORKDIR /liquibase

ADD --chmod=644 --checksum=sha256:a5b11ee083c09d127096d21aaeaf9477f3d28dbf307e86f62f877da4a759ea75 https://repo.maven.apache.org/maven2/org/liquibase/ext/liquibase-mongodb/5.0.3/liquibase-mongodb-5.0.3.jar /liquibase/lib/
ADD --chmod=644 --checksum=sha256:30f694ccc185256620f5f55e567aaeb28d33c6ab5065ec5cae5e4865fc64ebb2 https://repo.maven.apache.org/maven2/org/mongodb/mongodb-driver-sync/5.7.0/mongodb-driver-sync-5.7.0.jar /liquibase/lib/
ADD --chmod=644 --checksum=sha256:35697a1ab3b2b35bc53c4af61f71a933bb1bc41cffc53197234f9d79899fc542 https://repo.maven.apache.org/maven2/org/mongodb/mongodb-driver-core/5.7.0/mongodb-driver-core-5.7.0.jar /liquibase/lib/
ADD --chmod=644 --checksum=sha256:93f4fb5223221d9d1d92e65dc50bcc6301a5f681947d413d3b30aa51f603d615 https://repo.maven.apache.org/maven2/org/mongodb/bson/5.7.0/bson-5.7.0.jar /liquibase/lib/

COPY changelog/ /liquibase/changelog/
ENV LIQUIBASE_SEARCH_PATH=/liquibase
ENV LIQUIBASE_COMMAND_CHANGELOG_FILE=changelog/db.changelog.xml
