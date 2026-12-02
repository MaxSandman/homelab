#!/bin/sh
# Donne le dossier de données à l'utilisateur « sillon » puis abandonne les droits root.
# (Sur Synology, le dossier monté appartient souvent à un autre UID.)
set -e
if [ "$(id -u)" = "0" ]; then
  mkdir -p /data/covers
  chown -R sillon:sillon /data
  exec setpriv --reuid=sillon --regid=sillon --init-groups "$@"
fi
exec "$@"
