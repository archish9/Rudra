#!/bin/zsh
# OPEN-224: rebuild the five A/B projects that run-rv.sh replays, from fixtures/.
# usage: AB=<dir> restore-fixtures.sh        (AB defaults to ~/rudra-ab)
# Writes $AB/ponytail-<p> for each fixture. A project that already exists is
# left alone, so the originals are never overwritten. Each fixture holds the
# project's own files plus rudra-state/, which goes back to where Rudra keeps it:
# .rudra/config.toml, .rudra/facts.json, .rudra/AGENTS.md, .rudra/run/ledger.json.
# Not restored: the .venv. The originals had a python3.9 .venv, and its listing
# is what OPEN-230's glob returned. To replay that case faithfully, recreate it
# by hand: python3.9 -m venv .venv && .venv/bin/pip install pytest
AB=${AB:-$HOME/rudra-ab}
here=${0:A:h}
mkdir -p "$AB"
for src in "$here"/fixtures/*(/); do
  p=${src:t}; dst=$AB/ponytail-$p
  if [[ -e $dst ]]; then echo "kept    $dst (already there)"; continue; fi
  cp -R "$src" "$dst"
  mkdir -p "$dst/.rudra/run"
  mv "$dst/rudra-state/ledger.json" "$dst/.rudra/run/ledger.json"
  mv "$dst/rudra-state/"* "$dst/.rudra/"
  rmdir "$dst/rudra-state"
  echo "restored $dst"
done
