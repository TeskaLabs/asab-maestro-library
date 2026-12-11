#!/bin/sh

set -e

ZOO_CONFIG=${ZOO_CONFIG:-/conf/zoo.cfg}
ZOO_CONF_DIR=${ZOO_CONF_DIR:-/conf}
ZOO_DATA_DIR=${ZOO_DATA_DIR:-/data}
CLASSPATH="/opt/zookeeper/lib/*:/opt/zookeeper/conf"

# Copy the configuration from the read-only site directory to the /conf
# This has to be done b/c Zookeeper cannot operate from read-only /conf
# Zookeeper add own files into /conf during runtime so `/conf` cannot be mounted directly (rsync will erase Zookeeper data etc.)
# WARNING: The file will be copied only once, in the beginning b/c Zookeeper manages the content of that file
# If any modification will be needed, the custom "patching" functionality must me added here.
if [ ! -f "$ZOO_CONF_DIR/zoo.cfg" ]; then
    cp /confro/zoo.cfg "$ZOO_CONF_DIR/zoo.cfg"
fi

if [ ! -f "$ZOO_CONF_DIR/zoo.cfg.dynamic" ] && [ -f "/confro/zoo.cfg.dynamic" ]; then
    cp /confro/zoo.cfg.dynamic "$ZOO_CONF_DIR/zoo.cfg.dynamic"
elif [ ! -f "/confro/zoo.cfg.dynamic" ]; then
    echo "Warning: zoo.cfg.dynamic not found in /confro, skipping copy"
fi

# Create a "myid" file in the data directory
if [ ! -f "$ZOO_DATA_DIR/myid" ]; then
    echo "${ZOO_MY_ID:-1}" > "$ZOO_DATA_DIR/myid"
fi

# JVM arguments: JVMFLAGS from the descriptor environment when set,
# otherwise the minimal-image heap default (ZOO_HEAP_OPTS).
JVM_ARGS="${JVMFLAGS:-${ZOO_HEAP_OPTS:--Xmx1G -Xms256M}}"

# Launch — stock entrypoint structure. $JVM_ARGS must be word-split.
exec /usr/bin/java \
  $JVM_ARGS \
  -Dzookeeper.log.dir=/logs \
  -Dzookeeper.root.logger=INFO,CONSOLE \
  -cp "$CLASSPATH" \
  org.apache.zookeeper.server.quorum.QuorumPeerMain "$ZOO_CONFIG" "$@"
