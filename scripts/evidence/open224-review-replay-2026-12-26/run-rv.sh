#!/bin/zsh
# OPEN-224: replay only the reviewer on copies of the five ponytail-on A/B projects.
# usage: RUDRA_REPO=<rudra checkout> AB=<dir holding ponytail-<p>/> run-rv.sh <tag>
# Copies each project to $AB/rv-<tag>-<p> (the originals are never touched) and
# logs start/end per project to ./rv-<tag>.log, the replay's console to
# ./rv-<tag>-<p>.out. Run it against the same Vaayu endpoint the A/B used.
tag=$1
R=${RUDRA_REPO:?set RUDRA_REPO to the Rudra checkout}
AB=${AB:-$HOME/rudra-ab}
here=${0:A:h}
for p in ultra-r0-run0 ultra-r1-run0 ultra-r2-run0 ia-ultra ia-full; do
  src=$AB/ponytail-$p; dst=$AB/rv-$tag-$p
  rm -rf "$dst"; cp -a "$src" "$dst"
  echo "$(date -u +%FT%TZ) start $tag $p" >> "rv-$tag.log"
  (cd "$dst" && "$R/.venv/bin/python" -I "$here/replay_review.py" "$dst") > "rv-$tag-$p.out" 2>&1
  echo "$(date -u +%FT%TZ) end $tag $p rc=$?" >> "rv-$tag.log"
done
echo "$(date -u +%FT%TZ) ALL DONE $tag" >> "rv-$tag.log"
