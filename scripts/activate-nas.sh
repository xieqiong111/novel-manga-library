#!/usr/bin/env bash
# Historical fnOS upgrade only. Requires the matching legacy builds and mount layout.
set -Eeuo pipefail
umask 077
cd "$(dirname "$0")/.."
live=${STUDIO_LIVE_DIR:?Set the absolute path of the legacy Studio deployment}
dsh=${DSH_DATA_DIR:?Set the absolute path of the DSH data directory}
[[ "$live" == /* && "$dsh" == /* && -d "$live" && -d "$dsh" ]] || exit 2
plugin=$dsh/profiles/web/node_modules/dsh-plugin-lightnovel/dist
studio=lightnovel-studio-web
host=deepseek-harness
backup="$PWD/rollback-20261214"
exec 9>.activate.lock
flock -n 9
check_idle() {
    docker exec -i -w /data/dsh/profiles/web/node_modules/dsh-plugin-lightnovel "$host" node --input-type=module <<'NODE'
import {studioJob} from './server/studio-jobs.mjs'
const tasks = await studioJob('/api/tasks')
const manga = await studioJob('/api/manga/downloads')
console.log('Studio',tasks.length,'manga',manga.history.length,'queued',manga.queue.length)
if(manga.queue.length || tasks.some(t=>!['completed','failed','cancelled','interrupted'].includes(t.status || t.state))) process.exit(3)
NODE
    if [[ -n "$(find "$dsh/sessions" -type f -mmin -2 -print -quit)" ]]; then
        echo "DSH session activity within 2 minutes, deferring restart" >&2
        return 3
    fi
}
wait_studio() {
    for i in {1..45}; do
        if [[ $(docker inspect -f '{{.State.Health.Status}}' "$studio") == healthy ]]; then return 0; fi
        sleep 2
    done
    return 1
}
wait_host() {
    for i in {1..45}; do
        if docker exec "$host" node -e "fetch('http://127.0.0.1:3080/',{redirect:'manual',signal:AbortSignal.timeout(3000)}).then(r=>process.exit(r.status<500?0:1)).catch(()=>process.exit(1))" 2>/dev/null; then return 0; fi
        sleep 2
    done
    return 1
}
replace_file() {
    local scratch
    scratch=$(mktemp "$(dirname "$2")/.worker-change.XXXXXXXX")
    install -m 0644 "$1" "$scratch"
    mv -fT "$scratch" "$2"
}
restore() {
    trap - ERR
    echo "rollback $backup"
    if [[ -f $backup/host-changed ]]; then
        replace_file "$backup/index.js" "$plugin/index.js"
        if cmp -s "$dsh/library-worker.url" "$backup/worker.url"; then
            mv "$dsh/library-worker.url" "$backup/inactive.url"
        fi
        if cmp -s "$plugin/tools/library-worker.js" dist/tools/library-worker.js; then
            mv "$plugin/tools/library-worker.js" "$backup/inactive.js"
        fi
    fi
    replace_file "$backup/bangumi-komga.mjs" "$live/server/bangumi-komga.mjs"
    replace_file "$backup/studio.py" "$live/docker/bangumikomga/studio.py"
    docker restart -t 30 "$studio"
    wait_studio
    if [[ -f $backup/host-changed ]]; then
        docker restart -t 40 "$host"
        wait_host
    fi
}
check_idle
if [[ ${1:-} == rollback ]]; then
    test -f "$backup/active"
    cmp "$live/server/bangumi-komga.mjs" server/bangumi-komga.mjs
    cmp "$live/docker/bangumikomga/studio.py" docker/bangumikomga/studio.py
    cmp "$plugin/index.js" dist/index.js
    restore
    mv "$backup/active" "$backup/reverted"
    exit 0
fi
test "${1:-}" == activate
test ! -e "$backup"
test ! -e "$dsh/library-worker.url"
test ! -e "$plugin/tools/library-worker.js"
test "$(docker inspect -f '{{.State.Health.Status}}' novel-manga-library-library-worker-1)" == healthy
wait_host
sha256sum -c - <<SUM
7d57061d10bddbea35282e56ae3fd9a090be104da0c1141e0532eaecc33a3b4a  $plugin/index.js
ce244ffd4da1174ea32b23afc0aa5d99bf810ce70825fad759e790f094ab53de  $live/server/bangumi-komga.mjs
0329892cc3ff5d2db5f03b94634a4d60e0fe48501e74ea52b7916b9399619f0f  $live/docker/bangumikomga/studio.py
SUM
mkdir "$backup"
cp -p "$plugin/index.js" "$live/server/bangumi-komga.mjs" "$live/docker/bangumikomga/studio.py" "$backup/"
printf '%s\n' http://library-worker:8731 > "$backup/worker.url"
trap 'restore; exit 1' ERR
replace_file server/bangumi-komga.mjs "$live/server/bangumi-komga.mjs"
replace_file docker/bangumikomga/studio.py "$live/docker/bangumikomga/studio.py"
docker restart -t 30 "$studio"
wait_studio
check_idle
touch "$backup/host-changed"
install -m 0644 dist/tools/library-worker.js "$plugin/tools/library-worker.js"
install -m 0600 "$backup/worker.url" "$dsh/library-worker.url"
replace_file dist/index.js "$plugin/index.js"
docker restart -t 40 "$host"
wait_host
docker exec -i -w /usr/local/lib/node_modules/@deepseek-ai/dsh "$host" node --input-type=module < scripts/verify-worker-dsh.mjs
touch "$backup/active"
trap - ERR
echo "verified; backups $backup"
